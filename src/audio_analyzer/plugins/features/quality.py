"""音质与噪声维度：信噪比、噪声底、削波与静音比例。

所有测量基于解码后的原始样本，避免峰值归一化掩盖削波或改变噪声底。SNR
使用短时 RMS 的 10% 分位数作为噪声底估计，并明确标注为启发式方法；削波
按样本绝对值达到阈值统计；静音按 50 ms 帧 RMS 低于阈值统计。长音频按块
处理，峰值内存与音频长度无关。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ...contracts import CONTRACT_VERSION, AnalysisContext, FeatureResult, JsonValue, PluginMeta
from ._shared import amplitude_to_db, frame_rms, original_matrix
from .basic import DEFAULT_HOP_LENGTH, DEFAULT_N_FFT, _iter_frame_magnitudes

_PLUGIN_VERSION = "1.0.0"
_EPS = 1e-12
DEFAULT_FRAME_MS = 50.0
DEFAULT_SILENCE_THRESHOLD_DBFS = -60.0
DEFAULT_CLIPPING_THRESHOLD = 0.999
# 帧 RMS 动态范围过小时，10% 分位数无法代表噪声底，SNR 返回 None。
_MIN_SNR_SPREAD_DB = 3.0
_FRAME_CHUNK_FRAMES = 128


@dataclass(frozen=True, slots=True)
class _QualityStatistics:
    frame_rms: np.ndarray
    sum_squares: float
    sample_count: int
    peak: float
    clipped_samples: int
    total_samples: int


class QualityExtractor:
    """噪声、削波与静音结构。"""

    def __init__(
        self,
        *,
        frame_ms: float = DEFAULT_FRAME_MS,
        silence_threshold_dbfs: float = DEFAULT_SILENCE_THRESHOLD_DBFS,
        clipping_threshold: float = DEFAULT_CLIPPING_THRESHOLD,
    ) -> None:
        if not math.isfinite(frame_ms) or frame_ms <= 0.0:
            raise ValueError("frame_ms must be a positive finite number")
        if not math.isfinite(silence_threshold_dbfs) or not -120.0 <= silence_threshold_dbfs < 0.0:
            raise ValueError("silence_threshold_dbfs must be in [-120, 0)")
        if not math.isfinite(clipping_threshold) or not 0.0 < clipping_threshold <= 1.0:
            raise ValueError("clipping_threshold must be in (0, 1]")
        self._frame_ms = frame_ms
        self._silence_threshold_dbfs = silence_threshold_dbfs
        self._clipping_threshold = clipping_threshold

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="quality",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"quality.noise"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        matrix = original_matrix(ctx.segment)
        sample_rate = ctx.segment.sample_rate
        frame_size = max(1, round(self._frame_ms / 1000.0 * sample_rate))
        statistics = _quality_statistics(matrix, frame_size, self._clipping_threshold)
        rms_frames = statistics.frame_rms
        frame_dbfs = np.asarray(
            [amplitude_to_db(float(value)) for value in rms_frames],
            dtype=np.float64,
        )

        total_rms = math.sqrt(statistics.sum_squares / statistics.sample_count) if statistics.sample_count > 0 else 0.0
        noise_rms = float(np.percentile(rms_frames, 10)) if rms_frames.size else 0.0
        dynamic_spread_db = (
            float(np.percentile(frame_dbfs, 95) - np.percentile(frame_dbfs, 5)) if frame_dbfs.size else 0.0
        )
        snr_db: float | None = None
        if total_rms > _EPS and noise_rms <= _EPS:
            # 数字静音段没有噪声能量，SNR 以 120 dB 上限表示。
            snr_db = 120.0
        elif (
            total_rms > _EPS and noise_rms > _EPS and total_rms > noise_rms and dynamic_spread_db >= _MIN_SNR_SPREAD_DB
        ):
            snr_db = min(120.0, amplitude_to_db(total_rms / noise_rms))
            if snr_db <= 0.0:
                snr_db = None
        clipping_ratio = statistics.clipped_samples / statistics.total_samples if statistics.total_samples else 0.0
        silence_ratio = float(np.mean(frame_dbfs < self._silence_threshold_dbfs)) if frame_dbfs.size else 1.0
        spectral_snr = _spectral_snr(ctx.preprocessed)
        if total_rms <= _EPS:
            noise_floor_dbfs: float | None = amplitude_to_db(0.0)
        elif dynamic_spread_db >= _MIN_SNR_SPREAD_DB:
            noise_floor_dbfs = amplitude_to_db(noise_rms)
        else:
            # 连续信号没有可分离的安静帧，10% 分位数不是噪声底。
            noise_floor_dbfs = None

        value: dict[str, JsonValue] = {
            "snr_db": snr_db,
            "spectral_snr_db": spectral_snr,
            "noise_floor_dbfs": noise_floor_dbfs,
            "peak_dbfs": amplitude_to_db(statistics.peak),
            "rms_dbfs": amplitude_to_db(total_rms),
            "clipping_ratio": clipping_ratio,
            "clipped_samples": statistics.clipped_samples,
            "silence_ratio": silence_ratio,
        }
        confidence = 0.0 if total_rms <= _EPS else 1.0
        diagnostics = {
            "algorithm": "frame_rms_percentile",
            "sample_rate": str(sample_rate),
            "channels": str(matrix.shape[1]),
            "frame_ms": f"{self._frame_ms:g}",
            "frame_count": str(rms_frames.size),
            "silence_threshold_dbfs": f"{self._silence_threshold_dbfs:g}",
            "clipping_threshold": f"{self._clipping_threshold:g}",
            "snr_method": "10th_percentile_frame_rms",
            "snr_spread_db": f"{dynamic_spread_db:.3f}",
            "spectral_snr_method": "spectral_flatness",
        }
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="mixed",
            confidence=confidence,
            diagnostics=diagnostics,
        )


def _quality_statistics(
    matrix: np.ndarray,
    frame_size: int,
    clipping_threshold: float,
) -> _QualityStatistics:
    """分块累计帧 RMS、全局能量、峰值与削波计数。"""

    chunk = max(frame_size * _FRAME_CHUNK_FRAMES, frame_size)
    rms_frames: list[np.ndarray] = []
    sum_squares = 0.0
    sample_count = 0
    peak = 0.0
    clipped = 0
    total = matrix.shape[0]
    for start in range(0, total, chunk):
        end = min(start + chunk, total)
        if end < total:
            end = start + ((end - start) // frame_size) * frame_size
        if end <= start:
            break
        block = matrix[start:end]
        mono = np.mean(block, axis=1)
        rms_frames.append(frame_rms(mono, frame_size))
        sum_squares += float(np.dot(mono, mono))
        sample_count += mono.size
        peak = max(peak, float(np.max(np.abs(block))))
        clipped += int(np.count_nonzero(np.abs(block) >= clipping_threshold))
    frames = np.concatenate(rms_frames) if rms_frames else np.zeros(0, dtype=np.float64)
    return _QualityStatistics(
        frame_rms=frames,
        sum_squares=sum_squares,
        sample_count=sample_count,
        peak=peak,
        clipped_samples=clipped,
        total_samples=int(matrix.size),
    )


def _spectral_snr(samples: Sequence[float]) -> float | None:
    """用聚合幅度谱的谱平坦度估计 SNR。

    纯音 / 音乐的能量集中，平坦度低，SNR 高；白噪声平坦度高，SNR 接近 0。
    结果上限 120 dB，静音返回 ``None``。
    """

    data = np.asarray(samples, dtype=np.float64).reshape(-1)
    if data.size < DEFAULT_N_FFT:
        return None
    frame_count = 1 + (data.size - DEFAULT_N_FFT) // DEFAULT_HOP_LENGTH
    window = np.hanning(DEFAULT_N_FFT)
    aggregate = np.zeros(DEFAULT_N_FFT // 2 + 1, dtype=np.float64)
    for block in _iter_frame_magnitudes(data, window, DEFAULT_N_FFT, DEFAULT_HOP_LENGTH, frame_count):
        aggregate += block.sum(axis=0)
    total = float(np.sum(aggregate))
    if total <= _EPS:
        return None
    power = np.square(aggregate)
    shifted = power + 1e-12 * float(np.max(power))
    flatness = float(np.exp(np.mean(np.log(shifted))) / np.mean(shifted))
    flatness = min(max(flatness, _EPS), 1.0 - _EPS)
    snr = 10.0 * math.log10((1.0 - flatness) / flatness)
    return max(0.0, min(120.0, snr))


__all__ = [
    "DEFAULT_CLIPPING_THRESHOLD",
    "DEFAULT_FRAME_MS",
    "DEFAULT_SILENCE_THRESHOLD_DBFS",
    "QualityExtractor",
]
