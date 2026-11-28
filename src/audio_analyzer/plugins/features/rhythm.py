"""节奏与节拍维度：谱通量、起音率与自相关节拍估计。

节奏分析只使用预处理后的单声道样本，因此重采样后的时间轴与实际帧率一致。
算法不依赖 librosa：先用共享的分块 rFFT 计算正向谱通量（onset strength），
再通过去除均值后的自相关在 40–240 BPM 范围内估计主节拍，并给出脉冲清晰度
与相邻起音间隔的变异系数。
"""

from __future__ import annotations

import math

import numpy as np
from scipy.fft import irfft, rfft
from scipy.signal import find_peaks

from ...contracts import CONTRACT_VERSION, AnalysisContext, FeatureResult, JsonValue, PluginMeta
from ._shared import processed_samples
from .basic import DEFAULT_HOP_LENGTH, DEFAULT_N_FFT, _iter_frame_magnitudes

_PLUGIN_VERSION = "1.0.0"
_EPS = 1e-12
DEFAULT_MIN_BPM = 40.0
DEFAULT_MAX_BPM = 240.0
_MIN_PULSE_CLARITY = 0.05
# 相对谱通量低于该阈值视为稳态信号，不估计速度 / 起音。
_MIN_ONSET_STRENGTH = 0.02


class RhythmExtractor:
    """速度、节拍密度与起音结构。"""

    def __init__(
        self,
        *,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
        min_bpm: float = DEFAULT_MIN_BPM,
        max_bpm: float = DEFAULT_MAX_BPM,
    ) -> None:
        if isinstance(n_fft, bool) or n_fft <= 0:
            raise ValueError("n_fft must be a positive integer")
        if isinstance(hop_length, bool) or hop_length <= 0:
            raise ValueError("hop_length must be a positive integer")
        if not math.isfinite(min_bpm) or not math.isfinite(max_bpm) or not 0.0 < min_bpm < max_bpm:
            raise ValueError("min_bpm and max_bpm must satisfy 0 < min_bpm < max_bpm")
        self._n_fft = n_fft
        self._hop_length = hop_length
        self._min_bpm = min_bpm
        self._max_bpm = max_bpm

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="rhythm",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"rhythm.tempo"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = processed_samples(ctx)
        sample_rate = ctx.sample_rate
        duration_s = samples.size / sample_rate
        frame_count = _frame_count(samples.size, self._n_fft, self._hop_length)
        window = np.hanning(self._n_fft)
        flux = _onset_strength(samples, window, self._n_fft, self._hop_length, frame_count)

        frame_rate = sample_rate / self._hop_length
        tempo_bpm: float | None = None
        pulse_clarity = 0.0
        beat_count = 0
        onset_count = 0
        onset_rate = 0.0
        onset_interval_median: float | None = None
        onset_interval_cv: float | None = None
        tempo_stability: float | None = None

        if flux.size >= 4 and float(np.max(flux)) > _MIN_ONSET_STRENGTH:
            normalized = flux / float(np.max(flux))
            normalized -= float(np.mean(normalized))
            tempo_bpm, pulse_clarity = _estimate_tempo(normalized, frame_rate, self._min_bpm, self._max_bpm)
            onset_values = _normalize_onset(flux)
            peaks = _detect_onsets(onset_values, frame_rate)
            onset_count = int(peaks.size)
            onset_rate = float(peaks.size / duration_s) if duration_s > 0.0 else 0.0
            if tempo_bpm is not None:
                beat_count = round(duration_s * tempo_bpm / 60.0)
            if peaks.size >= 2:
                intervals = np.diff(peaks) / frame_rate
                intervals = intervals[intervals > 0.0]
                if intervals.size:
                    onset_interval_median = float(np.median(intervals))
                    mean_interval = float(np.mean(intervals))
                    if mean_interval > _EPS and intervals.size >= 2:
                        onset_interval_cv = float(np.std(intervals) / mean_interval)
                        tempo_stability = max(0.0, 1.0 - min(1.0, onset_interval_cv))

        value: dict[str, JsonValue] = {
            "tempo_bpm": tempo_bpm,
            "beat_count": beat_count,
            "onset_count": onset_count,
            "onset_rate_per_s": onset_rate,
            "onset_interval_median_s": onset_interval_median,
            "onset_interval_cv": onset_interval_cv,
            "tempo_stability": tempo_stability,
            "pulse_clarity": pulse_clarity,
        }
        confidence = 0.0 if tempo_bpm is None else min(1.0, 0.5 + 0.5 * pulse_clarity)
        diagnostics = {
            "algorithm": "spectral_flux_autocorrelation",
            "n_fft": str(self._n_fft),
            "hop_length": str(self._hop_length),
            "frame_count": str(frame_count),
            "duration_s": f"{duration_s:.6f}",
            "min_bpm": f"{self._min_bpm:g}",
            "max_bpm": f"{self._max_bpm:g}",
        }
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="mixed",
            confidence=confidence,
            diagnostics=diagnostics,
        )


def _frame_count(sample_count: int, n_fft: int, hop_length: int) -> int:
    if sample_count < n_fft:
        return 1
    return 1 + (sample_count - n_fft) // hop_length


def _onset_strength(
    samples: np.ndarray,
    window: np.ndarray,
    n_fft: int,
    hop_length: int,
    frame_count: int,
) -> np.ndarray:
    """逐帧相对正向谱通量，值域 ``[0, 1]``。

    除以帧幅度和让稳态正弦与真实起音区分开；不做归一化时数值噪声会被
    放大成虚假的节拍。首帧与静音帧通量为 0。
    """

    parts: list[np.ndarray] = []
    previous: np.ndarray | None = None
    previous_sum = 0.0
    for block in _iter_frame_magnitudes(samples, window, n_fft, hop_length, frame_count):
        magnitude_sums = block.sum(axis=1)
        values = np.zeros(block.shape[0], dtype=np.float64)
        if block.shape[0] >= 2:
            differences = np.maximum(np.diff(block, axis=0), 0.0).sum(axis=1)
            denominators = np.maximum(magnitude_sums[:-1], _EPS)
            values[1:] = np.minimum(differences / denominators, 1.0)
        if previous is not None:
            values[0] = min(1.0, max(0.0, float(magnitude_sums[0] - previous_sum)) / max(previous_sum, _EPS))
        elif block.shape[0] >= 2 and float(magnitude_sums[0]) > 4.0 * float(magnitude_sums[1]):
            # 文件开头就是强起音（例如从第 0 帧开始的节拍）时也计为一个 onset。
            values[0] = 1.0
        parts.append(values)
        previous = block[-1].copy()
        previous_sum = float(magnitude_sums[-1])
    if not parts:
        return np.zeros(0, dtype=np.float64)
    return np.concatenate(parts)


def _normalize_onset(flux: np.ndarray) -> np.ndarray:
    peak = float(np.max(flux))
    if peak <= _EPS:
        return np.zeros_like(flux)
    return flux / peak


def _detect_onsets(onset: np.ndarray, frame_rate: float) -> np.ndarray:
    if onset.size < 3:
        return np.zeros(0, dtype=np.float64)
    threshold = float(np.mean(onset) + 0.5 * np.std(onset))
    threshold = max(threshold, 0.05)
    distance = max(1, round(0.05 * frame_rate))
    peaks, _ = find_peaks(onset, height=threshold, distance=distance)
    positions = np.asarray(peaks, dtype=np.float64)
    # 抛物线插值把 onset 峰定位到帧间，降低节拍间隔的量化误差。
    for index, peak in enumerate(peaks):
        if 0 < peak < onset.size - 1:
            left, center, right = onset[peak - 1], onset[peak], onset[peak + 1]
            denominator = left - 2.0 * center + right
            if abs(denominator) > _EPS:
                positions[index] = peak + 0.5 * (left - right) / denominator
    # find_peaks 不会把首帧视为局部极大值；文件从强起音开始时单独补上。
    if onset[0] >= threshold and onset[0] > onset[1]:
        positions = np.concatenate((np.asarray([0.0], dtype=np.float64), positions))
    return positions


def _estimate_tempo(
    centered_onset: np.ndarray,
    frame_rate: float,
    min_bpm: float,
    max_bpm: float,
) -> tuple[float | None, float]:
    sample_count = centered_onset.size
    spectrum = rfft(centered_onset, n=2 * sample_count)
    autocorrelation = irfft(np.abs(spectrum) ** 2, n=2 * sample_count)[:sample_count]
    if autocorrelation[0] <= _EPS:
        return None, 0.0
    autocorrelation = autocorrelation / autocorrelation[0]
    lag_min = max(1, round(60.0 * frame_rate / max_bpm))
    lag_max = min(sample_count - 1, round(60.0 * frame_rate / min_bpm))
    if lag_max <= lag_min:
        return None, 0.0
    region = autocorrelation[lag_min : lag_max + 1]
    relative_index = int(np.argmax(region))
    lag = lag_min + relative_index
    # 自相关在整数倍周期处同样会出现峰；若半周期已有接近的峰，优先较快的
    # 基本节拍，避免把 120 BPM 误判为 60 BPM。
    half_lag = round(lag / 2.0)
    if half_lag >= lag_min and autocorrelation[half_lag] >= 0.85 * autocorrelation[lag]:
        lag = half_lag
    clarity = float(np.clip(autocorrelation[lag], 0.0, 1.0))
    if clarity < _MIN_PULSE_CLARITY:
        return None, clarity
    refined_lag = float(lag)
    if 0 < lag < sample_count - 1:
        left, center, right = autocorrelation[lag - 1], autocorrelation[lag], autocorrelation[lag + 1]
        denominator = left - 2.0 * center + right
        if abs(denominator) > _EPS:
            refined_lag = lag + 0.5 * (left - right) / denominator
    if refined_lag <= 0.0:
        return None, clarity
    tempo = 60.0 * frame_rate / refined_lag
    if not math.isfinite(tempo) or not min_bpm <= tempo <= max_bpm:
        return None, clarity
    return float(tempo), clarity


__all__ = [
    "DEFAULT_MAX_BPM",
    "DEFAULT_MIN_BPM",
    "RhythmExtractor",
]
