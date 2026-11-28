"""扩展频谱特征提取器。

本模块在 ``basic._SpectralExtractor`` 的共享频谱摘要之上提供标准 MIR 频谱
描述子。所有特征只读 ``AnalysisContext.preprocessed``，不持有跨分析状态。

计算策略：

- 高级分组由 ``AnalysisContext.feature_names`` 决定：9 个标量特征映射到
  ``moments``，``spectral_contrast`` / ``mfcc`` / ``chroma`` 各自成组。
- 一次帧遍历只更新被请求分组的累计器：单个高级特征不触发其余分组，
  多组共享同一遍分块计算；直接调用插件（未注入特征集合）时只计算自身组。
- 参数由内置工厂统一写入 ``_SpectralAnalysisPlan`` 并注入所有高级插件；
  自定义 contrast / MFCC / chroma 参数同样参与共享遍历，不会回退到额外遍历。
- 滤波器组与 DCT 矩阵按分析上下文构建，规模很小；帧数据始终按 1024 帧
  分块处理，峰值内存有界。

参考：

- Klapuri & Davy, *Signal Processing Methods for Music Transcription*, ch. 5.
- Jiang et al., "Music type classification by spectral contrast feature", ICME 2002.
- Ellis, "Chroma feature analysis and synthesis", 2007.
- MFCC：HTK Mel 刻度、三角滤波器组、DCT-II 正交归一。
"""

from __future__ import annotations

import math
from abc import abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar, cast

import numpy as np
from scipy.fft import rfftfreq

from ...contracts import AnalysisContext, FeatureResult, PluginMeta
from .basic import (
    DEFAULT_HOP_LENGTH,
    DEFAULT_N_FFT,
    _iter_frame_magnitudes,
    _meta,
    _SpectralExtractor,
    _SpectralSummary,
)

# 亮度：高于该频率的功率占比（音频工程常用 1.5 kHz 分界）。
DEFAULT_BRIGHTNESS_CUTOFF_HZ = 1500.0

# 八度带电平：标准 10 个倍频程中心频率；最后一带延伸到 Nyquist。
_OCTAVE_BAND_EDGES_HZ = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
_OCTAVE_FLOOR = 1e-12

# 频谱对比度：带宽从 200 Hz 起的 7 个八度带（含 [0, 200) 带），取 2% 分位。
DEFAULT_CONTRAST_FMIN_HZ = 200.0
DEFAULT_CONTRAST_BANDS = 7
DEFAULT_CONTRAST_QUANTILE = 0.02
_CONTRAST_EPS = 1e-12
# 谷值相对峰值的最低比例，等价于最大对比度 120 dB，避免 log(0)。
_CONTRAST_FLOOR_RATIO = 1e-6

# MFCC：26 个 HTK Mel 三角滤波器，取前 13 个 DCT-II 系数。
DEFAULT_MFCC_MELS = 26
DEFAULT_MFCC_COEFFICIENTS = 13
_MEL_FLOOR = 1e-10

# Chroma：A440 固定调音，12 个音级，C=0；默认使用 55 Hz–5 kHz 的频点。
_CHROMA_BINS = 12
DEFAULT_CHROMA_FMIN_HZ = 55.0
DEFAULT_CHROMA_FMAX_HZ = 5000.0
DEFAULT_CHROMA_TUNING_HZ = 440.0

# 数值保护：所有除法都先检查分母，避免 NaN / Inf 进入 FeatureResult。
_STAT_EPS = 1e-12

_SCALAR_FEATURE_NAMES = frozenset(
    {
        "spectral_entropy",
        "spectral_slope",
        "spectral_decrease",
        "spectral_crest",
        "spectral_skewness",
        "spectral_kurtosis",
        "spectral_irregularity",
        "spectral_brightness",
        "spectral_flux",
    }
)


@dataclass(frozen=True, slots=True)
class _SpectralAnalysisPlan:
    """一次分析中全部高级频谱分组的实际生效参数。

    ``builtin_plugins`` 从同一份有效参数构造一个 plan，并注入所有高级插件；
    这样多组共享遍历时不会出现 A 插件用默认值、B 插件用自定义值的错位。
    """

    brightness_cutoff_hz: float = DEFAULT_BRIGHTNESS_CUTOFF_HZ
    contrast_bands: int = DEFAULT_CONTRAST_BANDS
    contrast_fmin_hz: float = DEFAULT_CONTRAST_FMIN_HZ
    contrast_quantile: float = DEFAULT_CONTRAST_QUANTILE
    mfcc_n_mels: int = DEFAULT_MFCC_MELS
    mfcc_n_mfcc: int = DEFAULT_MFCC_COEFFICIENTS
    mfcc_fmin_hz: float = 0.0
    mfcc_fmax_hz: float | None = None
    chroma_fmin_hz: float = DEFAULT_CHROMA_FMIN_HZ
    chroma_fmax_hz: float = DEFAULT_CHROMA_FMAX_HZ
    chroma_tuning_hz: float = DEFAULT_CHROMA_TUNING_HZ


@dataclass(frozen=True, slots=True)
class _AdvancedConfig:
    """一次请求的 plan 子集；缓存键只包含本次请求组的相关参数。"""

    plan: _SpectralAnalysisPlan
    groups: frozenset[str]

    def cache_key(self) -> str:
        parts = [f"groups={','.join(sorted(self.groups))}"]
        if "moments" in self.groups:
            parts.append(f"cutoff={self.plan.brightness_cutoff_hz:.17g}")
        if "contrast" in self.groups:
            parts.append(
                "contrast="
                f"{self.plan.contrast_bands}:"
                f"{self.plan.contrast_fmin_hz:.17g}:"
                f"{self.plan.contrast_quantile:.17g}"
            )
        if "mfcc" in self.groups:
            fmax = "nyquist" if self.plan.mfcc_fmax_hz is None else f"{self.plan.mfcc_fmax_hz:.17g}"
            parts.append(f"mfcc={self.plan.mfcc_n_mels}:{self.plan.mfcc_n_mfcc}:{self.plan.mfcc_fmin_hz:.17g}:{fmax}")
        if "chroma" in self.groups:
            parts.append(
                "chroma="
                f"{self.plan.chroma_fmin_hz:.17g}:"
                f"{self.plan.chroma_fmax_hz:.17g}:"
                f"{self.plan.chroma_tuning_hz:.17g}"
            )
        return "advanced:" + "|".join(parts)


def _requested_groups(feature_names: frozenset[str]) -> frozenset[str]:
    """把已启用特征名映射到高级分组；未知名称由插件自行补上本组。"""

    groups: set[str] = set()
    if feature_names & _SCALAR_FEATURE_NAMES:
        groups.add("moments")
    if "spectral_contrast" in feature_names:
        groups.add("contrast")
    if "mfcc" in feature_names:
        groups.add("mfcc")
    if "chroma" in feature_names:
        groups.add("chroma")
    return frozenset(groups)


def _config_for(ctx: AnalysisContext, plan: _SpectralAnalysisPlan, group: str) -> _AdvancedConfig:
    groups = _requested_groups(ctx.feature_names) | {group}
    return _AdvancedConfig(plan=plan, groups=groups)


_T = TypeVar("_T")


def _require_group(value: _T | None, group: str) -> _T:
    if value is None:
        raise RuntimeError(f"advanced spectral group {group!r} was not computed")
    return value


def _require_plan_value(name: str, actual: object, expected: object) -> None:
    """校验共享 plan 与插件构造参数一致，避免计算与诊断使用不同参数。"""

    if isinstance(actual, float) and isinstance(expected, float):
        if not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError(f"plan {name} does not match constructor value: {actual!r} != {expected!r}")
        return
    if actual != expected:
        raise ValueError(f"plan {name} does not match constructor value: {actual!r} != {expected!r}")


@dataclass(frozen=True, slots=True)
class _FrameMoments:
    """一次帧级矩计算的均值结果，供 9 个标量特征共享。"""

    entropy: float
    slope: float
    decrease: float
    crest: float
    skewness: float
    kurtosis: float
    irregularity: float
    brightness: float
    flux: float


@dataclass(frozen=True, slots=True)
class _AdvancedGroups:
    """一次帧遍历产出的高级频谱分组；未请求的组为 ``None``。"""

    moments: _FrameMoments | None = None
    contrast: np.ndarray | None = None
    mfcc: np.ndarray | None = None
    chroma: np.ndarray | None = None


class _BlockAccumulator(Protocol):
    """接收一个帧幅度块并累计统计量。"""

    def update(self, block: np.ndarray) -> None: ...


def _silent_scalar(extractor: _SpectralExtractor, unit: str, diagnostics: dict[str, str]) -> FeatureResult:
    diagnostics["silent"] = "true"
    return extractor._result(value=0.0, unit=unit, confidence=0.0, diagnostics=diagnostics)


def _silent_vector(
    extractor: _SpectralExtractor,
    length: int,
    unit: str,
    diagnostics: dict[str, str],
) -> FeatureResult:
    diagnostics["silent"] = "true"
    return extractor._vector_result(
        values=np.zeros(length, dtype=np.float64),
        unit=unit,
        confidence=0.0,
        diagnostics=diagnostics,
    )


def _normalized_frequencies(frequencies: np.ndarray) -> np.ndarray:
    peak = float(frequencies[-1]) if frequencies.size else 0.0
    if peak <= 0.0:
        return np.zeros_like(frequencies)
    return frequencies / peak


class _MomentsAccumulator:
    """累计 9 个标量特征所需的帧级矩。"""

    def __init__(self, summary: _SpectralSummary, brightness_cutoff_hz: float) -> None:
        frequencies = summary.frequencies
        self._bin_count = frequencies.size
        normalized = _normalized_frequencies(frequencies)
        normalized2 = normalized * normalized
        normalized3 = normalized2 * normalized
        normalized4 = normalized2 * normalized2
        # 一次 GEMM 同时得到所有矩所需的投影，避免 5 次独立的矩阵-向量乘法。
        self._basis = np.vstack((normalized, normalized2, normalized3, normalized4, frequencies)).T
        self._sum_frequency = float(frequencies.sum())
        denominator = self._bin_count * float(np.dot(frequencies, frequencies)) - self._sum_frequency**2
        self._slope_denominator = max(denominator, _STAT_EPS)
        self._inverse_index = 1.0 / np.arange(1, self._bin_count, dtype=np.float64) if self._bin_count > 1 else None
        self._high_start = int(np.searchsorted(frequencies, brightness_cutoff_hz))
        self._log2_bins = math.log2(max(self._bin_count, 2))
        self._totals = [0.0] * 8
        self._frame_count = 0
        self._flux_total = 0.0
        self._flux_count = 0
        self._previous: np.ndarray | None = None

    def update(self, block: np.ndarray) -> None:
        sums = block.sum(axis=1)
        safe = np.maximum(sums, _STAT_EPS)
        mean_magnitude = safe / self._bin_count
        projected = block @ self._basis

        centroid = projected[:, 0] / safe
        second = projected[:, 1] / safe
        third = projected[:, 2] / safe
        fourth = projected[:, 3] / safe
        raw_slope = projected[:, 4]

        variance = np.maximum(second - centroid * centroid, 0.0)
        bandwidth = np.sqrt(variance)
        skewness = (third - 3.0 * centroid * second + 2.0 * centroid**3) / np.maximum(
            bandwidth**3,
            _STAT_EPS,
        )
        kurtosis = (
            fourth - 4.0 * centroid * third + 6.0 * centroid * centroid * second - 3.0 * centroid**4
        ) / np.maximum(bandwidth**4, _STAT_EPS) - 3.0
        # 零能量帧与零方差谱不应贡献 -3 的虚假峰度。
        kurtosis = np.where(bandwidth > _STAT_EPS, kurtosis, 0.0)

        log_block = np.log2(np.maximum(block, _STAT_EPS))
        entropy = np.clip(
            (np.log2(safe) - np.einsum("ij,ij->i", block, log_block) / safe) / self._log2_bins,
            0.0,
            1.0,
        )

        slope = (self._bin_count * raw_slope - self._sum_frequency * sums) / self._slope_denominator / mean_magnitude

        if self._inverse_index is None:
            decrease = np.zeros(block.shape[0], dtype=np.float64)
        else:
            decrease_numerator = (block[:, 1:] - block[:, :1]) @ self._inverse_index
            decrease_denominator = sums - block[:, 0]
            decrease = decrease_numerator / np.maximum(decrease_denominator, _STAT_EPS)

        crest = block.max(axis=1) / mean_magnitude
        irregularity = np.abs(block[:, 1:] - block[:, :-1]).sum(axis=1) / safe

        power = block * block
        power_total = power.sum(axis=1)
        brightness = power[:, self._high_start :].sum(axis=1) / np.maximum(power_total, _STAT_EPS)

        flux_safe = np.maximum(np.sqrt(power_total), _STAT_EPS)
        normalized_block = block / flux_safe[:, None]
        stacked = normalized_block if self._previous is None else np.vstack((self._previous[None, :], normalized_block))
        differences = np.maximum(0.0, stacked[1:] - stacked[:-1])
        flux = np.sqrt(np.einsum("ij,ij->i", differences, differences))
        self._flux_total += float(flux.sum())
        self._flux_count += int(flux.size)
        self._previous = normalized_block[-1]

        values = (entropy, slope, decrease, crest, skewness, kurtosis, irregularity, brightness)
        for index, value in enumerate(values):
            self._totals[index] += float(value.sum())
        self._frame_count += block.shape[0]

    def result(self) -> _FrameMoments:
        if self._frame_count == 0:
            return _FrameMoments(
                entropy=0.0,
                slope=0.0,
                decrease=0.0,
                crest=0.0,
                skewness=0.0,
                kurtosis=0.0,
                irregularity=0.0,
                brightness=0.0,
                flux=0.0,
            )
        means = [total / self._frame_count for total in self._totals]
        flux = self._flux_total / self._flux_count if self._flux_count else 0.0
        return _FrameMoments(
            entropy=means[0],
            slope=means[1],
            decrease=means[2],
            crest=means[3],
            skewness=means[4],
            kurtosis=means[5],
            irregularity=means[6],
            brightness=means[7],
            flux=flux,
        )


def _run_accumulators(
    summary: _SpectralSummary,
    accumulators: Sequence[_BlockAccumulator],
) -> None:
    """在同一个帧遍历中更新全部累计器。"""

    for block in _iter_frame_magnitudes(
        summary.samples,
        summary.window,
        summary.n_fft,
        summary.hop_length,
        summary.frame_count,
    ):
        for accumulator in accumulators:
            accumulator.update(block)


def _contrast_masks(frequencies: np.ndarray, bands: int, fmin_hz: float) -> tuple[np.ndarray, ...]:
    masks: list[np.ndarray] = []
    lower = 0.0
    for index in range(bands):
        upper = fmin_hz * (2.0**index)
        masks.append((frequencies >= lower) & (frequencies < upper))
        lower = upper
    return tuple(masks)


class _ContrastAccumulator:
    """累计帧级八度带对比度。"""

    def __init__(
        self,
        summary: _SpectralSummary,
        bands: int,
        fmin_hz: float,
        quantile: float,
    ) -> None:
        self._masks = _contrast_masks(summary.frequencies, bands, fmin_hz)
        self._quantile = quantile
        self._totals = np.zeros(len(self._masks), dtype=np.float64)
        self._counts = np.zeros(len(self._masks), dtype=np.int64)

    def update(self, block: np.ndarray) -> None:
        for index, mask in enumerate(self._masks):
            band = block[:, mask]
            bin_count = band.shape[1]
            if bin_count < 2:
                continue
            low_index = int(self._quantile * (bin_count - 1))
            high_index = int((1.0 - self._quantile) * (bin_count - 1))
            partitioned = np.partition(band, (low_index, high_index), axis=1)
            valley = partitioned[:, low_index]
            peak = partitioned[:, high_index]
            floor = np.maximum(peak * _CONTRAST_FLOOR_RATIO, _CONTRAST_EPS)
            valley = np.maximum(valley, floor)
            decibels = np.where(
                peak > _CONTRAST_EPS,
                20.0 * np.log10(np.maximum(peak, _CONTRAST_EPS) / valley),
                0.0,
            )
            self._totals[index] += float(decibels.sum())
            self._counts[index] += decibels.size

    def result(self) -> np.ndarray:
        return np.where(self._counts > 0, self._totals / np.maximum(self._counts, 1), 0.0)


def _hz_to_mel(frequency: float) -> float:
    return 2595.0 * math.log10(1.0 + frequency / 700.0)


def _mel_to_hz(mel: float) -> float:
    return 700.0 * (math.pow(10.0, mel / 2595.0) - 1.0)


def _mel_filterbank(
    sample_rate: int,
    n_fft: int,
    n_mels: int,
    fmin_hz: float,
    fmax_hz: float | None,
) -> np.ndarray:
    """HTK Mel 刻度三角滤波器组，形状 ``(n_mels, n_fft // 2 + 1)``。"""

    frequencies = rfftfreq(n_fft, d=1.0 / sample_rate)
    nyquist = sample_rate / 2.0
    upper = min(fmax_hz if fmax_hz is not None else nyquist, nyquist)
    lower = min(max(fmin_hz, 0.0), max(upper - 1.0, 0.0))
    if upper <= 0.0:
        raise ValueError("fmax_hz must be positive")
    mel_edges = np.linspace(_hz_to_mel(lower), _hz_to_mel(upper), n_mels + 2)
    hz_edges = np.asarray([_mel_to_hz(float(value)) for value in mel_edges], dtype=np.float64)
    bin_edges = np.searchsorted(frequencies, hz_edges)
    filterbank = np.zeros((n_mels, frequencies.size), dtype=np.float64)
    for index in range(n_mels):
        left = int(bin_edges[index])
        center = int(bin_edges[index + 1])
        right = int(bin_edges[index + 2])
        if left >= frequencies.size:
            continue
        center = min(max(center, left + 1), frequencies.size - 1)
        right = min(max(right, center + 1), frequencies.size)
        if center > left:
            filterbank[index, left:center] = (np.arange(left, center) - left) / (center - left)
        if right > center:
            filterbank[index, center:right] = (right - np.arange(center, right)) / (right - center)
    return filterbank


def _dct_matrix(n_mfcc: int, n_mels: int) -> np.ndarray:
    """正交归一 DCT-II 矩阵，形状 ``(n_mfcc, n_mels)``。"""

    coefficient = np.arange(n_mfcc, dtype=np.float64)[:, None]
    mel = np.arange(n_mels, dtype=np.float64)[None, :]
    matrix = np.cos(np.pi * coefficient * (2.0 * mel + 1.0) / (2.0 * n_mels))
    matrix *= math.sqrt(2.0 / n_mels)
    matrix[0, :] = math.sqrt(1.0 / n_mels)
    return matrix


class _MfccAccumulator:
    """累计平均对数 Mel 能量。"""

    def __init__(
        self,
        summary: _SpectralSummary,
        n_mels: int,
        n_mfcc: int,
        fmin_hz: float,
        fmax_hz: float | None,
    ) -> None:
        self._filterbank = _mel_filterbank(summary.sample_rate, summary.n_fft, n_mels, fmin_hz, fmax_hz)
        self._dct = _dct_matrix(n_mfcc, n_mels)
        self._log_mel_total = np.zeros(n_mels, dtype=np.float64)
        self._frame_count = 0

    def update(self, block: np.ndarray) -> None:
        mel_energy = np.square(block) @ self._filterbank.T
        self._log_mel_total += np.log(np.maximum(mel_energy, _MEL_FLOOR)).sum(axis=0)
        self._frame_count += mel_energy.shape[0]

    def result(self) -> np.ndarray:
        mean_log_mel = self._log_mel_total / max(self._frame_count, 1)
        return self._dct @ mean_log_mel


def _chroma_filterbank(
    summary: _SpectralSummary,
    fmin_hz: float,
    fmax_hz: float,
    tuning_hz: float,
) -> np.ndarray:
    """12 音级滤波器组；固定调音，C=0。"""

    frequencies = summary.frequencies
    upper = min(fmax_hz, summary.sample_rate / 2.0)
    valid = (frequencies >= fmin_hz) & (frequencies <= upper)
    filterbank = np.zeros((_CHROMA_BINS, frequencies.size), dtype=np.float64)
    if bool(np.any(valid)):
        midi = 69.0 + 12.0 * np.log2(frequencies[valid] / tuning_hz)
        pitch_classes = np.mod(np.rint(midi).astype(np.int64), _CHROMA_BINS)
        filterbank[pitch_classes, np.flatnonzero(valid)] = 1.0
    return filterbank


class _ChromaAccumulator:
    """累计逐帧 L∞ 归一化 chroma。"""

    def __init__(
        self,
        summary: _SpectralSummary,
        fmin_hz: float,
        fmax_hz: float,
        tuning_hz: float,
    ) -> None:
        self._filterbank = _chroma_filterbank(summary, fmin_hz, fmax_hz, tuning_hz)
        self._totals = np.zeros(_CHROMA_BINS, dtype=np.float64)
        self._frame_count = 0

    def update(self, block: np.ndarray) -> None:
        chroma = np.square(block) @ self._filterbank.T
        peaks = chroma.max(axis=1, keepdims=True)
        normalized = np.where(peaks > 0.0, chroma / np.maximum(peaks, _STAT_EPS), 0.0)
        self._totals += normalized.sum(axis=0)
        self._frame_count += normalized.shape[0]

    def result(self) -> np.ndarray:
        mean = self._totals / max(self._frame_count, 1)
        total = float(mean.sum())
        return mean / total if total > 0.0 else mean


def _compute_chroma(
    summary: _SpectralSummary,
    fmin_hz: float,
    fmax_hz: float,
    tuning_hz: float,
) -> np.ndarray:
    """逐帧 L∞ 归一化后取均值，再按 L1 归一化的 12 维 chroma。"""

    accumulator = _ChromaAccumulator(summary, fmin_hz, fmax_hz, tuning_hz)
    _run_accumulators(summary, (accumulator,))
    return accumulator.result()


def _compute_advanced_groups(summary: _SpectralSummary, config: _AdvancedConfig) -> _AdvancedGroups:
    """按请求组构造累计器，并在一次帧遍历中完成全部计算。"""

    plan = config.plan
    moments_acc = _MomentsAccumulator(summary, plan.brightness_cutoff_hz) if "moments" in config.groups else None
    contrast_acc = (
        _ContrastAccumulator(
            summary,
            plan.contrast_bands,
            plan.contrast_fmin_hz,
            plan.contrast_quantile,
        )
        if "contrast" in config.groups
        else None
    )
    mfcc_acc = (
        _MfccAccumulator(
            summary,
            plan.mfcc_n_mels,
            plan.mfcc_n_mfcc,
            plan.mfcc_fmin_hz,
            plan.mfcc_fmax_hz,
        )
        if "mfcc" in config.groups
        else None
    )
    chroma_acc = (
        _ChromaAccumulator(
            summary,
            plan.chroma_fmin_hz,
            plan.chroma_fmax_hz,
            plan.chroma_tuning_hz,
        )
        if "chroma" in config.groups
        else None
    )
    accumulators: list[_BlockAccumulator] = []
    for accumulator in (moments_acc, contrast_acc, mfcc_acc, chroma_acc):
        if accumulator is not None:
            accumulators.append(accumulator)
    _run_accumulators(summary, accumulators)
    return _AdvancedGroups(
        moments=moments_acc.result() if moments_acc is not None else None,
        contrast=contrast_acc.result() if contrast_acc is not None else None,
        mfcc=mfcc_acc.result() if mfcc_acc is not None else None,
        chroma=chroma_acc.result() if chroma_acc is not None else None,
    )


def _advanced_groups(summary: _SpectralSummary, config: _AdvancedConfig) -> _AdvancedGroups:
    key = config.cache_key()
    return cast(
        "_AdvancedGroups",
        summary.group(key, lambda: _compute_advanced_groups(summary, config)),
    )


def _octave_band_levels(frequencies: np.ndarray, magnitudes: np.ndarray) -> np.ndarray:
    """10 个倍频程带的相对功率，单位 dB（相对总功率，下限 -120 dB）。"""

    power = np.square(magnitudes)
    total = float(power.sum())
    levels = np.full(len(_OCTAVE_BAND_EDGES_HZ), -120.0)
    if total <= 0.0:
        return levels
    for index, lower in enumerate(_OCTAVE_BAND_EDGES_HZ):
        upper = _OCTAVE_BAND_EDGES_HZ[index + 1] if index + 1 < len(_OCTAVE_BAND_EDGES_HZ) else math.inf
        mask = (frequencies >= lower) & (frequencies < upper)
        band_energy = float(power[mask].sum())
        levels[index] = 10.0 * math.log10(max(band_energy / total, _OCTAVE_FLOOR))
    return levels


class _FrameMeanSpectralExtractor(_SpectralExtractor):
    """帧级标量特征基类：共享一次矩计算，取各帧均值。"""

    NAME: str
    CAPABILITY: str
    UNIT: str = "ratio"

    def __init__(
        self,
        *,
        brightness_cutoff_hz: float = DEFAULT_BRIGHTNESS_CUTOFF_HZ,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
        _plan: _SpectralAnalysisPlan | None = None,
    ) -> None:
        super().__init__(n_fft=n_fft, hop_length=hop_length)
        if not math.isfinite(brightness_cutoff_hz) or brightness_cutoff_hz <= 0.0:
            raise ValueError("brightness_cutoff_hz must be a positive finite number")
        if _plan is None:
            _plan = _SpectralAnalysisPlan(brightness_cutoff_hz=brightness_cutoff_hz)
        else:
            _require_plan_value("brightness_cutoff_hz", _plan.brightness_cutoff_hz, brightness_cutoff_hz)
        self._brightness_cutoff_hz = brightness_cutoff_hz
        self._plan = _plan

    @property
    def meta(self) -> PluginMeta:
        return _meta(self.NAME, self.CAPABILITY)

    @abstractmethod
    def _value(self, moments: _FrameMoments) -> float:
        """从共享帧级统计中取标量值。"""

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        summary = self._summary(ctx)
        diagnostics = self._diagnostics(summary.frame_count)
        diagnostics["aggregation"] = "frame_mean"
        diagnostics["brightness_cutoff_hz"] = f"{self._brightness_cutoff_hz:g}"
        if summary.total <= 0.0:
            return _silent_scalar(self, self.UNIT, diagnostics)
        config = _config_for(ctx, self._plan, "moments")
        moments = _require_group(_advanced_groups(summary, config).moments, "moments")
        value = self._value(moments)
        return self._result(value=value, unit=self.UNIT, confidence=1.0, diagnostics=diagnostics)


class SpectralEntropyExtractor(_FrameMeanSpectralExtractor):
    """归一化频谱熵。"""

    NAME = "spectral_entropy"
    CAPABILITY = "spectral.entropy"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.entropy


class SpectralSlopeExtractor(_FrameMeanSpectralExtractor):
    """归一化谱斜率。"""

    NAME = "spectral_slope"
    CAPABILITY = "spectral.slope"
    UNIT = "1/Hz"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.slope


class SpectralDecreaseExtractor(_FrameMeanSpectralExtractor):
    """MPEG-7 频谱下降。"""

    NAME = "spectral_decrease"
    CAPABILITY = "spectral.decrease"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.decrease


class SpectralCrestExtractor(_FrameMeanSpectralExtractor):
    """频谱峰值因数。"""

    NAME = "spectral_crest"
    CAPABILITY = "spectral.crest"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.crest


class SpectralSkewnessExtractor(_FrameMeanSpectralExtractor):
    """频谱三阶标准化矩。"""

    NAME = "spectral_skewness"
    CAPABILITY = "spectral.skewness"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.skewness


class SpectralKurtosisExtractor(_FrameMeanSpectralExtractor):
    """频谱超额峰度。"""

    NAME = "spectral_kurtosis"
    CAPABILITY = "spectral.kurtosis"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.kurtosis


class SpectralIrregularityExtractor(_FrameMeanSpectralExtractor):
    """频谱不规则度。"""

    NAME = "spectral_irregularity"
    CAPABILITY = "spectral.irregularity"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.irregularity


class SpectralBrightnessExtractor(_FrameMeanSpectralExtractor):
    """高于 1.5 kHz 的功率占比。"""

    NAME = "spectral_brightness"
    CAPABILITY = "spectral.brightness"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.brightness


class SpectralFluxExtractor(_FrameMeanSpectralExtractor):
    """帧级频谱通量。"""

    NAME = "spectral_flux"
    CAPABILITY = "spectral.flux"

    def _value(self, moments: _FrameMoments) -> float:
        return moments.flux


class SpectralContrastExtractor(_SpectralExtractor):
    """八度带频谱对比度（dB）。"""

    def __init__(
        self,
        *,
        bands: int = DEFAULT_CONTRAST_BANDS,
        fmin_hz: float = DEFAULT_CONTRAST_FMIN_HZ,
        quantile: float = DEFAULT_CONTRAST_QUANTILE,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
        _plan: _SpectralAnalysisPlan | None = None,
    ) -> None:
        super().__init__(n_fft=n_fft, hop_length=hop_length)
        if isinstance(bands, bool) or not 2 <= bands <= 12:
            raise ValueError("bands must be an integer in [2, 12]")
        if not math.isfinite(fmin_hz) or fmin_hz <= 0.0:
            raise ValueError("fmin_hz must be a positive finite number")
        if not math.isfinite(quantile) or not 0.0 < quantile < 0.5:
            raise ValueError("quantile must be in (0, 0.5)")
        if _plan is None:
            _plan = _SpectralAnalysisPlan(
                contrast_bands=bands,
                contrast_fmin_hz=fmin_hz,
                contrast_quantile=quantile,
            )
        else:
            _require_plan_value("contrast_bands", _plan.contrast_bands, bands)
            _require_plan_value("contrast_fmin_hz", _plan.contrast_fmin_hz, fmin_hz)
            _require_plan_value("contrast_quantile", _plan.contrast_quantile, quantile)
        self._bands = bands
        self._fmin_hz = fmin_hz
        self._quantile = quantile
        self._plan = _plan

    @property
    def meta(self) -> PluginMeta:
        return _meta("spectral_contrast", "spectral.contrast")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        summary = self._summary(ctx)
        diagnostics = self._diagnostics(summary.frame_count)
        diagnostics.update(
            {
                "aggregation": "frame_mean",
                "bands": str(self._bands),
                "fmin_hz": f"{self._fmin_hz:g}",
                "quantile": f"{self._quantile:g}",
            }
        )
        if summary.total <= 0.0:
            return _silent_vector(self, self._bands, "dB", diagnostics)
        config = _config_for(ctx, self._plan, "contrast")
        values = _require_group(_advanced_groups(summary, config).contrast, "contrast")
        return self._vector_result(values=values, unit="dB", confidence=1.0, diagnostics=diagnostics)


class MfccExtractor(_SpectralExtractor):
    """MFCC（默认 13 维）。"""

    def __init__(
        self,
        *,
        n_mels: int = DEFAULT_MFCC_MELS,
        n_mfcc: int = DEFAULT_MFCC_COEFFICIENTS,
        fmin_hz: float = 0.0,
        fmax_hz: float | None = None,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
        _plan: _SpectralAnalysisPlan | None = None,
    ) -> None:
        super().__init__(n_fft=n_fft, hop_length=hop_length)
        if isinstance(n_mels, bool) or n_mels < 2:
            raise ValueError("n_mels must be an integer >= 2")
        if isinstance(n_mfcc, bool) or not 1 <= n_mfcc <= n_mels:
            raise ValueError("n_mfcc must be an integer in [1, n_mels]")
        if not math.isfinite(fmin_hz) or fmin_hz < 0.0:
            raise ValueError("fmin_hz must be a non-negative finite number")
        if fmax_hz is not None and (not math.isfinite(fmax_hz) or fmax_hz <= fmin_hz):
            raise ValueError("fmax_hz must be greater than fmin_hz")
        if _plan is None:
            _plan = _SpectralAnalysisPlan(
                mfcc_n_mels=n_mels,
                mfcc_n_mfcc=n_mfcc,
                mfcc_fmin_hz=fmin_hz,
                mfcc_fmax_hz=fmax_hz,
            )
        else:
            _require_plan_value("mfcc_n_mels", _plan.mfcc_n_mels, n_mels)
            _require_plan_value("mfcc_n_mfcc", _plan.mfcc_n_mfcc, n_mfcc)
            _require_plan_value("mfcc_fmin_hz", _plan.mfcc_fmin_hz, fmin_hz)
            _require_plan_value("mfcc_fmax_hz", _plan.mfcc_fmax_hz, fmax_hz)
        self._n_mels = n_mels
        self._n_mfcc = n_mfcc
        self._fmin_hz = fmin_hz
        self._fmax_hz = fmax_hz
        self._plan = _plan

    @property
    def meta(self) -> PluginMeta:
        return _meta("mfcc", "cepstral.mfcc")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        summary = self._summary(ctx)
        diagnostics = self._diagnostics(summary.frame_count)
        diagnostics.update(
            {
                "aggregation": "mean_log_mel",
                "n_mels": str(self._n_mels),
                "n_mfcc": str(self._n_mfcc),
                "fmin_hz": f"{self._fmin_hz:g}",
                "fmax_hz": "nyquist" if self._fmax_hz is None else f"{self._fmax_hz:g}",
                "mel_scale": "htk",
                "dct": "II-ortho",
            }
        )
        if summary.total <= 0.0:
            return _silent_vector(self, self._n_mfcc, "coefficient", diagnostics)
        config = _config_for(ctx, self._plan, "mfcc")
        values = _require_group(_advanced_groups(summary, config).mfcc, "mfcc")
        return self._vector_result(values=values, unit="coefficient", confidence=1.0, diagnostics=diagnostics)


class ChromaExtractor(_SpectralExtractor):
    """12 维 chroma（C, C#, ..., B）。"""

    def __init__(
        self,
        *,
        fmin_hz: float = DEFAULT_CHROMA_FMIN_HZ,
        fmax_hz: float = DEFAULT_CHROMA_FMAX_HZ,
        tuning_hz: float = DEFAULT_CHROMA_TUNING_HZ,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
        _plan: _SpectralAnalysisPlan | None = None,
    ) -> None:
        super().__init__(n_fft=n_fft, hop_length=hop_length)
        if not math.isfinite(fmin_hz) or fmin_hz < 0.0:
            raise ValueError("fmin_hz must be a non-negative finite number")
        if not math.isfinite(fmax_hz) or fmax_hz <= fmin_hz:
            raise ValueError("fmax_hz must be greater than fmin_hz")
        if not math.isfinite(tuning_hz) or tuning_hz <= 0.0:
            raise ValueError("tuning_hz must be a positive finite number")
        if _plan is None:
            _plan = _SpectralAnalysisPlan(
                chroma_fmin_hz=fmin_hz,
                chroma_fmax_hz=fmax_hz,
                chroma_tuning_hz=tuning_hz,
            )
        else:
            _require_plan_value("chroma_fmin_hz", _plan.chroma_fmin_hz, fmin_hz)
            _require_plan_value("chroma_fmax_hz", _plan.chroma_fmax_hz, fmax_hz)
            _require_plan_value("chroma_tuning_hz", _plan.chroma_tuning_hz, tuning_hz)
        self._fmin_hz = fmin_hz
        self._fmax_hz = fmax_hz
        self._tuning_hz = tuning_hz
        self._plan = _plan

    @property
    def meta(self) -> PluginMeta:
        return _meta("chroma", "pitch.chroma")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        summary = self._summary(ctx)
        diagnostics = self._diagnostics(summary.frame_count)
        diagnostics.update(
            {
                "aggregation": "frame_mean_l1",
                "bins": str(_CHROMA_BINS),
                "tuning_hz": f"{self._tuning_hz:g}",
                "fmin_hz": f"{self._fmin_hz:g}",
                "fmax_hz": f"{min(self._fmax_hz, summary.sample_rate / 2.0):g}",
            }
        )
        if summary.total <= 0.0:
            return _silent_vector(self, _CHROMA_BINS, "ratio", diagnostics)
        config = _config_for(ctx, self._plan, "chroma")
        values = _require_group(_advanced_groups(summary, config).chroma, "chroma")
        return self._vector_result(values=values, unit="ratio", confidence=1.0, diagnostics=diagnostics)


class OctaveBandExtractor(_SpectralExtractor):
    """10 个倍频程带的相对功率（dB）。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("octave_bands", "spectral.octave_bands")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        summary = self._summary(ctx)
        diagnostics = self._diagnostics(summary.frame_count)
        diagnostics.update(
            {
                "aggregation": "ltas",
                "bands": str(len(_OCTAVE_BAND_EDGES_HZ)),
                "edges_hz": ",".join(f"{edge:g}" for edge in _OCTAVE_BAND_EDGES_HZ),
            }
        )
        if summary.total <= 0.0:
            return _silent_vector(self, len(_OCTAVE_BAND_EDGES_HZ), "dB", diagnostics)
        values = _octave_band_levels(summary.frequencies, summary.magnitudes)
        return self._vector_result(values=values, unit="dB", confidence=1.0, diagnostics=diagnostics)


__all__ = [
    "ChromaExtractor",
    "MfccExtractor",
    "OctaveBandExtractor",
    "SpectralBrightnessExtractor",
    "SpectralContrastExtractor",
    "SpectralCrestExtractor",
    "SpectralDecreaseExtractor",
    "SpectralEntropyExtractor",
    "SpectralFluxExtractor",
    "SpectralIrregularityExtractor",
    "SpectralKurtosisExtractor",
    "SpectralSkewnessExtractor",
    "SpectralSlopeExtractor",
]
