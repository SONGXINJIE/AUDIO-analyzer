"""立体声与空间维度：宽度、相位相关、Mid/Side 与声道平衡。

分析使用解码后的原始多声道样本；单声道输入返回不可用指标与 0 置信度，
而不是伪造数值。多声道输入分析前两个声道，并在诊断中记录实际声道数。

长音频按块流式累计全局能量与帧级统计，避免为每个声道创建完整副本。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ...contracts import CONTRACT_VERSION, AnalysisContext, FeatureResult, JsonValue, PluginMeta
from ._shared import amplitude_to_db, frame_sums, original_matrix

_PLUGIN_VERSION = "1.0.0"
_EPS = 1e-12
DEFAULT_FRAME_MS = 50.0
DEFAULT_PHASE_THRESHOLD = -0.2
# 侧信号功率低于中信号 -40 dB 的帧不参与反相统计，避免近单声道噪声误报。
_MIN_SIDE_TO_MID_POWER = 1e-4
# 每次处理约 128 个分析帧，峰值内存与音频长度无关。
_FRAME_CHUNK_FRAMES = 128


@dataclass(frozen=True, slots=True)
class _StereoStatistics:
    sum_left: float
    sum_right: float
    sum_cross: float
    sample_count: int
    negative_ratio: float | None


class StereoExtractor:
    """立体声宽度、相位与声道平衡。"""

    def __init__(
        self,
        *,
        frame_ms: float = DEFAULT_FRAME_MS,
        phase_threshold: float = DEFAULT_PHASE_THRESHOLD,
    ) -> None:
        if not math.isfinite(frame_ms) or frame_ms <= 0.0:
            raise ValueError("frame_ms must be a positive finite number")
        if not math.isfinite(phase_threshold) or not -1.0 <= phase_threshold <= 1.0:
            raise ValueError("phase_threshold must be in [-1, 1]")
        self._frame_ms = frame_ms
        self._phase_threshold = phase_threshold

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="stereo",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"spatial.stereo"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        matrix = original_matrix(ctx.segment)
        channels = matrix.shape[1]
        sample_rate = ctx.segment.sample_rate
        diagnostics = {
            "algorithm": "mid_side_correlation",
            "sample_rate": str(sample_rate),
            "channels": str(channels),
            "frame_ms": f"{self._frame_ms:g}",
            "phase_threshold": f"{self._phase_threshold:g}",
        }
        if channels < 2:
            diagnostics["mono"] = "true"
            value: dict[str, JsonValue] = {
                "channels": channels,
                "stereo_width": 0.0,
                "phase_correlation": None,
                "negative_correlation_ratio": None,
                "mid_side_ratio_db": None,
                "channel_balance_db": None,
                "mid_rms_dbfs": None,
                "side_rms_dbfs": None,
            }
            return self._result(value=value, confidence=0.0, diagnostics=diagnostics)

        frame_size = max(1, round(self._frame_ms / 1000.0 * sample_rate))
        statistics = _stereo_statistics(
            matrix[:, 0],
            matrix[:, 1],
            frame_size,
            self._phase_threshold,
        )
        count = statistics.sample_count
        if count <= 0:
            return self._result(value=_mono_like_value(channels), confidence=0.0, diagnostics=diagnostics)

        sum_left = statistics.sum_left
        sum_right = statistics.sum_right
        sum_cross = statistics.sum_cross
        rms_left = math.sqrt(max(sum_left / count, 0.0))
        rms_right = math.sqrt(max(sum_right / count, 0.0))
        mid_energy = max(0.0, 0.25 * (sum_left + 2.0 * sum_cross + sum_right) / count)
        side_energy = max(0.0, 0.25 * (sum_left - 2.0 * sum_cross + sum_right) / count)
        rms_mid = math.sqrt(mid_energy)
        rms_side = math.sqrt(side_energy)
        energy = rms_mid + rms_side
        stereo_width = rms_side / energy if energy > _EPS else 0.0

        denominator = math.sqrt(max(sum_left * sum_right, 0.0))
        correlation: float | None = None
        if denominator > _EPS:
            correlation = max(-1.0, min(1.0, sum_cross / denominator))
        mid_side_ratio = amplitude_to_db(rms_mid / rms_side) if rms_side > _EPS and rms_mid > _EPS else None
        balance = amplitude_to_db(rms_left / rms_right) if rms_left > _EPS and rms_right > _EPS else None

        value = {
            "channels": channels,
            "stereo_width": float(stereo_width),
            "phase_correlation": correlation,
            "negative_correlation_ratio": statistics.negative_ratio,
            "mid_side_ratio_db": mid_side_ratio,
            "channel_balance_db": balance,
            "mid_rms_dbfs": amplitude_to_db(rms_mid),
            "side_rms_dbfs": amplitude_to_db(rms_side),
        }
        confidence = 1.0 if max(rms_left, rms_right) > _EPS else 0.0
        return self._result(value=value, confidence=confidence, diagnostics=diagnostics)

    def _result(
        self,
        *,
        value: dict[str, JsonValue],
        confidence: float,
        diagnostics: dict[str, str],
    ) -> FeatureResult:
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="mixed",
            confidence=confidence,
            diagnostics=diagnostics,
        )


def _mono_like_value(channels: int) -> dict[str, JsonValue]:
    return {
        "channels": channels,
        "stereo_width": 0.0,
        "phase_correlation": None,
        "negative_correlation_ratio": None,
        "mid_side_ratio_db": None,
        "channel_balance_db": None,
        "mid_rms_dbfs": None,
        "side_rms_dbfs": None,
    }


def _stereo_statistics(
    left: np.ndarray,
    right: np.ndarray,
    frame_size: int,
    phase_threshold: float,
) -> _StereoStatistics:
    """分块累计全局能量与帧级相关性，避免创建完整声道副本。"""

    chunk = max(frame_size * _FRAME_CHUNK_FRAMES, frame_size)
    sum_left = 0.0
    sum_right = 0.0
    sum_cross = 0.0
    products: list[np.ndarray] = []
    left_energies: list[np.ndarray] = []
    right_energies: list[np.ndarray] = []
    mid_energies: list[np.ndarray] = []
    side_energies: list[np.ndarray] = []
    total = left.size
    for start in range(0, total, chunk):
        end = min(start + chunk, total)
        if end < total:
            end = start + ((end - start) // frame_size) * frame_size
        if end <= start:
            break
        block_left = left[start:end]
        block_right = right[start:end]
        sum_left += float(np.dot(block_left, block_left))
        sum_right += float(np.dot(block_right, block_right))
        sum_cross += float(np.dot(block_left, block_right))
        mid = (block_left + block_right) * 0.5
        side = (block_left - block_right) * 0.5
        products.append(frame_sums(block_left * block_right, frame_size))
        left_energies.append(frame_sums(block_left * block_left, frame_size))
        right_energies.append(frame_sums(block_right * block_right, frame_size))
        mid_energies.append(frame_sums(mid * mid, frame_size))
        side_energies.append(frame_sums(side * side, frame_size))

    negative_ratio: float | None = None
    if products:
        product_frames = np.concatenate(products)
        left_frames = np.concatenate(left_energies)
        right_frames = np.concatenate(right_energies)
        mid_frames = np.concatenate(mid_energies)
        side_frames = np.concatenate(side_energies)
        denominator = np.sqrt(np.maximum(left_frames * right_frames, 0.0))
        valid = (denominator > _EPS) & (side_frames >= _MIN_SIDE_TO_MID_POWER * mid_frames)
        if bool(np.any(valid)):
            correlations = product_frames[valid] / denominator[valid]
            negative_ratio = float(np.mean(correlations < phase_threshold))
    return _StereoStatistics(
        sum_left=sum_left,
        sum_right=sum_right,
        sum_cross=sum_cross,
        sample_count=total,
        negative_ratio=negative_ratio,
    )


__all__ = [
    "DEFAULT_FRAME_MS",
    "DEFAULT_PHASE_THRESHOLD",
    "StereoExtractor",
]
