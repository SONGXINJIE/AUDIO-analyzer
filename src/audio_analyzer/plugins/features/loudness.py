"""响度与动态维度：ITU-R BS.1770-4 / EBU R128。

输出一个结构化特征 ``loudness``，同时给出节目响度、响度范围、真峰值、
采样峰值、峰值因数与直流偏移。所有测量基于**解码后的原始多声道样本**：
峰值、真峰值与绝对响度不应受到预处理归一化的影响。

K-weighting 系数按实际采样率由模拟原型双线性变换得到，因此不需要把音频
重采样到 48 kHz；积分响度按 400 ms 块 / 100 ms 步长计算，并使用 -70 LUFS
绝对门限与 -10 LU 相对门限；LRA 使用 3 s 块 / 1 s 步长与 -20 LU 相对门限。
"""

from __future__ import annotations

import math

import numpy as np
from scipy.signal import lfilter, resample_poly

from ...contracts import CONTRACT_VERSION, AnalysisContext, FeatureResult, JsonValue, PluginMeta
from ._shared import amplitude_to_db, frame_sums, original_matrix, power_to_db

_PLUGIN_VERSION = "1.0.0"
_LOUDNESS_OFFSET = -0.691
_ABSOLUTE_GATE_LUFS = -70.0
_RELATIVE_GATE_LU = -10.0
_LRA_RELATIVE_GATE_LU = -20.0
_EPS = 1e-12

DEFAULT_BLOCK_MS = 400.0
DEFAULT_HOP_MS = 100.0
DEFAULT_SHORT_TERM_S = 3.0
DEFAULT_SHORT_TERM_HOP_S = 1.0
DEFAULT_TRUE_PEAK_OVERSAMPLE = 4

# 真峰值分块处理，限制 4× 过采样带来的峰值内存。
_TRUE_PEAK_BLOCK_SAMPLES = 1_000_000
_TRUE_PEAK_MARGIN_SAMPLES = 256
# K-weighting 按块流式滤波，避免长音频同时保留多份完整声道副本。
_K_WEIGHTING_BLOCK_SAMPLES = 1_000_000

# ITU-R BS.1770 模拟原型参数（双线性变换前）。
_SHELF_F0_HZ = 1681.974450955533
_SHELF_GAIN_DB = 3.999843853973347
_SHELF_Q = 0.7071752369554196
_HIGHPASS_F0_HZ = 38.13547087602444
_HIGHPASS_Q = 0.5003270373238773
_MIN_K_WEIGHTING_RATE = 4000


class LoudnessExtractor:
    """节目响度与动态范围。"""

    def __init__(
        self,
        *,
        block_ms: float = DEFAULT_BLOCK_MS,
        hop_ms: float = DEFAULT_HOP_MS,
        short_term_s: float = DEFAULT_SHORT_TERM_S,
        short_term_hop_s: float = DEFAULT_SHORT_TERM_HOP_S,
        true_peak_oversample: int = DEFAULT_TRUE_PEAK_OVERSAMPLE,
    ) -> None:
        for name, value in (("block_ms", block_ms), ("hop_ms", hop_ms), ("short_term_s", short_term_s)):
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be a positive finite number")
        if not math.isfinite(short_term_hop_s) or short_term_hop_s <= 0.0:
            raise ValueError("short_term_hop_s must be a positive finite number")
        if isinstance(true_peak_oversample, bool) or not 1 <= true_peak_oversample <= 16:
            raise ValueError("true_peak_oversample must be an integer in [1, 16]")
        self._block_ms = block_ms
        self._hop_ms = hop_ms
        self._short_term_s = short_term_s
        self._short_term_hop_s = short_term_hop_s
        self._true_peak_oversample = true_peak_oversample

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="loudness",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"perceptual.loudness"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        matrix = original_matrix(ctx.segment)
        sample_rate = ctx.segment.sample_rate
        channels = matrix.shape[1]
        duration_s = matrix.shape[0] / sample_rate

        filtered_power, weighted = _k_weighted_power(matrix, sample_rate)
        total_power = filtered_power

        block_size = max(1, round(self._block_ms / 1000.0 * sample_rate))
        hop_size = max(1, round(self._hop_ms / 1000.0 * sample_rate))
        powers = _block_power(total_power, block_size, hop_size)
        loudness = np.asarray([_loudness_from_power(float(power)) for power in powers], dtype=np.float64)
        integrated, gated_blocks = _integrated_loudness(powers, loudness)
        momentary_max = _gated_max(loudness)

        short_term_size = max(1, round(self._short_term_s * sample_rate))
        short_term_hop = max(1, round(self._short_term_hop_s * sample_rate))
        short_term_powers = _block_power(total_power, short_term_size, short_term_hop)
        short_term_loudness = np.asarray(
            [_loudness_from_power(float(power)) for power in short_term_powers],
            dtype=np.float64,
        )
        short_term_max = _gated_max(short_term_loudness)
        loudness_range = _loudness_range(short_term_loudness, integrated)

        sample_peak = _sample_peak(matrix)
        rms = _overall_rms(matrix)
        true_peak = _true_peak(matrix, sample_rate, self._true_peak_oversample)

        value: dict[str, JsonValue] = {
            "integrated_lufs": integrated,
            "loudness_range_lu": loudness_range,
            "momentary_lufs_max": momentary_max,
            "short_term_lufs_max": short_term_max,
            "true_peak_dbtp": amplitude_to_db(true_peak),
            "sample_peak_dbfs": amplitude_to_db(sample_peak),
            "crest_factor_db": amplitude_to_db(sample_peak / rms) if rms > 0.0 else None,
            "dc_offset": float(np.mean(matrix)),
        }
        confidence = 0.0 if integrated is None else (0.5 if duration_s < self._block_ms / 1000.0 else 1.0)
        diagnostics = {
            "algorithm": "itu-r-bs.1770-4",
            "sample_rate": str(sample_rate),
            "channels": str(channels),
            "block_ms": f"{self._block_ms:g}",
            "hop_ms": f"{self._hop_ms:g}",
            "short_term_s": f"{self._short_term_s:g}",
            "gated_blocks": str(gated_blocks),
            "k_weighting": "true" if weighted else "false",
            "true_peak_oversample": str(self._true_peak_oversample),
        }
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="mixed",
            confidence=confidence,
            diagnostics=diagnostics,
        )


def _loudness_from_power(power: float) -> float:
    return _LOUDNESS_OFFSET + power_to_db(max(power, _EPS), floor_db=-200.0)


def _block_power(values: np.ndarray, block_size: int, hop_size: int) -> np.ndarray:
    """按块求平均功率；短于一块的信号按实际长度归一化。"""

    length = min(block_size, values.size)
    return frame_sums(values, block_size, hop_size) / max(1, length)


def _gated_max(loudness: np.ndarray) -> float | None:
    gated = loudness[loudness > _ABSOLUTE_GATE_LUFS]
    if gated.size == 0:
        return None
    return float(np.max(gated))


def _integrated_loudness(powers: np.ndarray, loudness: np.ndarray) -> tuple[float | None, int]:
    absolute = loudness > _ABSOLUTE_GATE_LUFS
    if not absolute.any():
        return None, 0
    absolute_mean = float(np.mean(powers[absolute]))
    relative_gate = _LOUDNESS_OFFSET + power_to_db(max(absolute_mean, _EPS), floor_db=-200.0) + _RELATIVE_GATE_LU
    gated = absolute & (loudness > relative_gate)
    if not gated.any():
        gated = absolute
    mean_power = float(np.mean(powers[gated]))
    return _loudness_from_power(mean_power), int(np.count_nonzero(gated))


def _loudness_range(short_term_loudness: np.ndarray, integrated: float | None) -> float | None:
    if integrated is None:
        return None
    absolute = short_term_loudness > _ABSOLUTE_GATE_LUFS
    if not absolute.any():
        return None
    relative_gate = integrated + _LRA_RELATIVE_GATE_LU
    gated = short_term_loudness[absolute & (short_term_loudness > relative_gate)]
    if gated.size < 2:
        return 0.0
    return float(np.percentile(gated, 95) - np.percentile(gated, 10))


def _k_weighted_power(matrix: np.ndarray, sample_rate: int) -> tuple[np.ndarray, bool]:
    """按块执行 K-weighting 并返回逐样本多声道功率和。

    每个声道分块滤波并保留 IIR 状态，峰值内存与音频长度无关；极低采样率
    下回退为原始信号功率。
    """

    total_power = np.zeros(matrix.shape[0], dtype=np.float64)
    channels = matrix.shape[1]
    weighted = sample_rate >= _MIN_K_WEIGHTING_RATE
    if not weighted:
        for start in range(0, matrix.shape[0], _K_WEIGHTING_BLOCK_SAMPLES):
            block = matrix[start : start + _K_WEIGHTING_BLOCK_SAMPLES]
            total_power[start : start + block.shape[0]] = np.square(block).sum(axis=1)
        return total_power, False

    shelf_b, shelf_a = _shelf_coefficients(sample_rate)
    highpass_b, highpass_a = _highpass_coefficients(sample_rate)
    shelf_state_length = max(len(shelf_a), len(shelf_b)) - 1
    highpass_state_length = max(len(highpass_a), len(highpass_b)) - 1
    for channel in range(channels):
        shelf_state = np.zeros(shelf_state_length, dtype=np.float64)
        highpass_state = np.zeros(highpass_state_length, dtype=np.float64)
        for start in range(0, matrix.shape[0], _K_WEIGHTING_BLOCK_SAMPLES):
            block = matrix[start : start + _K_WEIGHTING_BLOCK_SAMPLES, channel]
            filtered, shelf_state = lfilter(shelf_b, shelf_a, block, zi=shelf_state)
            filtered, highpass_state = lfilter(
                highpass_b,
                highpass_a,
                filtered,
                zi=highpass_state,
            )
            np.square(filtered, out=filtered)
            total_power[start : start + block.shape[0]] += filtered
    return total_power, True


def _shelf_coefficients(sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    k = math.tan(math.pi * _SHELF_F0_HZ / sample_rate)
    vh = 10.0 ** (_SHELF_GAIN_DB / 20.0)
    vb = vh**0.4996667741545416
    a0 = 1.0 + k / _SHELF_Q + k * k
    b = np.asarray(
        [
            (vh + vb * k / _SHELF_Q + k * k) / a0,
            2.0 * (k * k - vh) / a0,
            (vh - vb * k / _SHELF_Q + k * k) / a0,
        ],
        dtype=np.float64,
    )
    a = np.asarray(
        [
            1.0,
            2.0 * (k * k - 1.0) / a0,
            (1.0 - k / _SHELF_Q + k * k) / a0,
        ],
        dtype=np.float64,
    )
    return b, a


def _highpass_coefficients(sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    k = math.tan(math.pi * _HIGHPASS_F0_HZ / sample_rate)
    a0 = 1.0 + k / _HIGHPASS_Q + k * k
    b = np.asarray([1.0 / a0, -2.0 / a0, 1.0 / a0], dtype=np.float64)
    a = np.asarray(
        [
            1.0,
            2.0 * (k * k - 1.0) / a0,
            (1.0 - k / _HIGHPASS_Q + k * k) / a0,
        ],
        dtype=np.float64,
    )
    return b, a


def _sample_peak(matrix: np.ndarray) -> float:
    peak = 0.0
    for start in range(0, matrix.shape[0], _TRUE_PEAK_BLOCK_SAMPLES):
        block = matrix[start : start + _TRUE_PEAK_BLOCK_SAMPLES]
        peak = max(peak, float(np.max(np.abs(block))))
    return peak


def _overall_rms(matrix: np.ndarray) -> float:
    flat = np.asarray(matrix, dtype=np.float64).reshape(-1)
    if flat.size == 0:
        return 0.0
    return float(math.sqrt(float(np.dot(flat, flat)) / flat.size))


def _true_peak(matrix: np.ndarray, sample_rate: int, oversample: int) -> float:
    """按通道分块 4× 过采样；块间保留余量并只取中心区，避免边界暂态。"""

    if oversample <= 1:
        return _sample_peak(matrix)
    peak = 0.0
    total = matrix.shape[0]
    for channel in range(matrix.shape[1]):
        for start in range(0, total, _TRUE_PEAK_BLOCK_SAMPLES):
            end = min(start + _TRUE_PEAK_BLOCK_SAMPLES, total)
            left = max(0, start - _TRUE_PEAK_MARGIN_SAMPLES)
            right = min(total, end + _TRUE_PEAK_MARGIN_SAMPLES)
            segment = matrix[left:right, channel]
            upsampled = resample_poly(segment, oversample, 1, padtype="line")
            low = (start - left) * oversample
            high = (end - left) * oversample
            central = upsampled[low:high]
            if central.size:
                peak = max(peak, float(np.max(np.abs(central))))
    return peak


__all__ = [
    "DEFAULT_BLOCK_MS",
    "DEFAULT_HOP_MS",
    "DEFAULT_SHORT_TERM_HOP_S",
    "DEFAULT_SHORT_TERM_S",
    "DEFAULT_TRUE_PEAK_OVERSAMPLE",
    "LoudnessExtractor",
]
