"""基础特征提取器与共享频谱基础设施。

全部特征只读取 ``AnalysisContext.preprocessed``，不修改共享状态，不创建线程
池。数值统一转换为 Python ``float``，保证 ``FeatureResult.value`` 可 JSON 序列化。

本模块提供：

- RMS / Peak / ZCR / Crest Factor 与 4 个基础频谱特征。
- ``_SpectralSummary``：按分析上下文共享的频率轴、聚合幅度谱与惰性帧级分组。
- ``_SpectralExtractor``：视图分帧、分块 rFFT、短信号零填充与结果构造。

扩展频谱特征位于 ``spectral_advanced.py``，复用本模块的共享摘要与分块遍历；
不依赖 librosa，也不编写自定义 Numba JIT 内核。
"""

from __future__ import annotations

import math
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import numpy as np
from scipy.fft import rfft, rfftfreq

from ...contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    FeatureResult,
    PluginMeta,
)

_PLUGIN_VERSION = "1.0.0"
DEFAULT_N_FFT = 2048
DEFAULT_HOP_LENGTH = 512

# 85% 幅度滚降是频谱滚降的常用定义（按聚合幅度谱累计和计算）。
DEFAULT_ROLLOFF_PERCENT = 0.85
# 频谱平坦度使用对数几何均值；按最大幅度加相对极小量，避免 log(0) 且保持尺度不变。
_FLATNESS_EPSILON = 1e-12
# 频谱聚合按块处理，避免长音频一次性创建全部帧副本，限制峰值内存。
_SPECTRAL_BLOCK_FRAMES = 1024

# 同一 AnalysisContext 内共享频谱摘要的私有键与创建锁。
_SPECTRAL_MEMO_KEY = object()
_MEMO_CREATION_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class _SpectralSummary:
    """一次频谱分析的不可变摘要，供同一上下文中的多个特征复用。

    基础幅度谱与频率轴始终计算；帧级派生统计（flux / contrast / MFCC /
    chroma）按需计算并缓存在 ``groups`` 中，避免未启用对应特征时付出额外开销。
    """

    frequencies: np.ndarray
    magnitudes: np.ndarray
    total: float
    frame_count: int
    samples: np.ndarray
    n_fft: int
    hop_length: int
    sample_rate: int
    window: np.ndarray
    groups: dict[str, object] = field(default_factory=dict, compare=False, repr=False)
    lock: threading.Lock = field(default_factory=threading.Lock, compare=False, repr=False)

    def __post_init__(self) -> None:
        for array in (self.frequencies, self.magnitudes, self.window, self.samples):
            array.setflags(write=False)

    def group(self, name: str, compute: Callable[[], object]) -> object:
        """按名称懒计算一个帧级分组；同一分组在单个上下文内只计算一次。"""

        with self.lock:
            cached = self.groups.get(name)
            if cached is not None:
                return cached
            value = compute()
            self.groups[name] = value
            return value


class _SpectralMemo:
    """按上下文共享的频谱摘要缓存；同一个 key 只计算一次。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[int, int, int], _SpectralSummary] = {}

    def get_or_compute(
        self,
        key: tuple[int, int, int],
        compute: Callable[[], _SpectralSummary],
    ) -> _SpectralSummary:
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                return cached
            summary = compute()
            self._entries[key] = summary
            return summary


def _memo_for(ctx: AnalysisContext) -> _SpectralMemo:
    """取得当前上下文的频谱缓存，保证并发首次访问只创建一个实例。"""

    with _MEMO_CREATION_LOCK:
        existing = ctx.memo.get(_SPECTRAL_MEMO_KEY)
        if isinstance(existing, _SpectralMemo):
            return existing
        memo = _SpectralMemo()
        ctx.memo[_SPECTRAL_MEMO_KEY] = memo
        return memo


def _meta(name: str, capability: str) -> PluginMeta:
    return PluginMeta(
        name=name,
        version=_PLUGIN_VERSION,
        contract_version=CONTRACT_VERSION,
        provides=frozenset({capability}),
    )


def _samples(ctx: AnalysisContext) -> np.ndarray:
    return np.asarray(ctx.preprocessed, dtype=np.float64)


def _is_positive_int(value: object) -> bool:
    """运行时判定正整数，显式排除 ``bool``（它是 ``int`` 的子类）。"""

    return isinstance(value, int) and not isinstance(value, bool) and value > 0


class RmsExtractor:
    """均方根幅度。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("rms", "loudness.rms")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = _samples(ctx)
        value = float(np.sqrt(np.mean(np.square(samples))))
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="amplitude",
            confidence=1.0,
            diagnostics={"sample_count": str(samples.size)},
        )


class PeakExtractor:
    """峰值绝对幅度。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("peak", "loudness.peak")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = _samples(ctx)
        value = float(np.max(np.abs(samples)))
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="amplitude",
            confidence=1.0,
            diagnostics={"sample_count": str(samples.size)},
        )


class ZeroCrossingRateExtractor:
    """零交叉率：相邻样本符号变化次数 / 间隔数。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("zcr", "temporal.zero_crossing_rate")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = _samples(ctx)
        if samples.size < 2:
            value = 0.0
        else:
            signs = np.signbit(samples)
            changes = int(np.count_nonzero(signs[1:] != signs[:-1]))
            value = changes / (samples.size - 1)
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="ratio",
            confidence=1.0,
            diagnostics={"sample_count": str(samples.size)},
        )


class CrestFactorExtractor:
    """峰值因数：峰值绝对幅度 / RMS，恒大于等于 1。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("crest_factor", "dynamics.crest_factor")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = _samples(ctx)
        rms = float(np.sqrt(np.mean(np.square(samples))))
        diagnostics = {"sample_count": str(samples.size)}
        if rms <= 0.0:
            diagnostics["silent"] = "true"
            return FeatureResult(
                name=self.meta.name,
                plugin_version=self.meta.version,
                value=0.0,
                unit="ratio",
                confidence=0.0,
                diagnostics=diagnostics,
            )
        peak = float(np.max(np.abs(samples)))
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=peak / rms,
            unit="ratio",
            confidence=1.0,
            diagnostics=diagnostics,
        )


class _SpectralExtractor(ABC):
    """频谱类特征的共享分帧与 FFT 计算。"""

    def __init__(self, *, n_fft: int = DEFAULT_N_FFT, hop_length: int = DEFAULT_HOP_LENGTH) -> None:
        if not _is_positive_int(n_fft):
            raise ValueError("n_fft must be a positive integer")
        if not _is_positive_int(hop_length):
            raise ValueError("hop_length must be a positive integer")
        self._n_fft = n_fft
        self._hop_length = hop_length

    @property
    @abstractmethod
    def meta(self) -> PluginMeta:
        """插件元数据，由具体特征实现。"""

    def _summary(self, ctx: AnalysisContext) -> _SpectralSummary:
        """取得当前上下文的共享频谱摘要，首次访问时计算。"""

        key = (self._n_fft, self._hop_length, ctx.sample_rate)
        return _memo_for(ctx).get_or_compute(key, lambda: self._compute_summary(ctx))

    def _analyze(self, ctx: AnalysisContext) -> tuple[np.ndarray, np.ndarray, float, int]:
        """返回 ``(频率轴, 聚合幅度谱, 幅度总和, 帧数)``。

        同一上下文、同一 ``(n_fft, hop_length, sample_rate)`` 的频谱摘要只计算
        一次；现有基础特征共享结果，避免重复分帧与 FFT。
        """

        summary = self._summary(ctx)
        return summary.frequencies, summary.magnitudes, summary.total, summary.frame_count

    def _compute_summary(self, ctx: AnalysisContext) -> _SpectralSummary:
        """执行一次视图分帧、分块 FFT 与幅度谱聚合。"""

        samples = _samples(ctx)
        frame_count = self._frame_count(samples.size)
        window = np.hanning(self._n_fft)
        magnitudes = np.zeros(self._n_fft // 2 + 1, dtype=np.float64)
        for block in _iter_frame_magnitudes(
            samples,
            window,
            self._n_fft,
            self._hop_length,
            frame_count,
        ):
            magnitudes += block.sum(axis=0)
        frequencies = rfftfreq(self._n_fft, d=1.0 / ctx.sample_rate)
        return _SpectralSummary(
            frequencies=frequencies,
            magnitudes=magnitudes,
            total=float(magnitudes.sum()),
            frame_count=frame_count,
            samples=samples,
            n_fft=self._n_fft,
            hop_length=self._hop_length,
            sample_rate=ctx.sample_rate,
            window=window,
        )

    def _frame_count(self, sample_count: int) -> int:
        if sample_count < self._n_fft:
            return 1
        return 1 + (sample_count - self._n_fft) // self._hop_length

    def _diagnostics(self, frame_count: int) -> dict[str, str]:
        return {
            "n_fft": str(self._n_fft),
            "hop_length": str(self._hop_length),
            "frame_count": str(frame_count),
        }

    def _result(
        self,
        *,
        value: float,
        unit: str,
        confidence: float,
        diagnostics: dict[str, str],
    ) -> FeatureResult:
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit=unit,
            confidence=confidence,
            diagnostics=diagnostics,
        )

    def _vector_result(
        self,
        *,
        values: np.ndarray,
        unit: str,
        confidence: float,
        diagnostics: dict[str, str],
    ) -> FeatureResult:
        """构造向量值结果；逐元素转成 Python ``float`` 保证 JSON 可序列化。"""

        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=[float(item) for item in values],
            unit=unit,
            confidence=confidence,
            diagnostics=diagnostics,
        )


def _iter_frame_magnitudes(
    samples: np.ndarray,
    window: np.ndarray,
    n_fft: int,
    hop_length: int,
    frame_count: int,
) -> Iterator[np.ndarray]:
    """按块产出帧幅度谱，形状为 ``(frames_in_block, n_fft // 2 + 1)``。

    视图分帧 + 1024 帧分块，避免长音频一次性复制全部帧；短信号零填充为单帧。
    """

    if samples.size < n_fft:
        padded = np.zeros(n_fft, dtype=np.float64)
        padded[: samples.size] = samples
        yield np.abs(rfft(padded * window, overwrite_x=True))[None, :]
        return
    frames = np.lib.stride_tricks.sliding_window_view(samples, n_fft)[::hop_length]
    for start in range(0, frame_count, _SPECTRAL_BLOCK_FRAMES):
        block = frames[start : start + _SPECTRAL_BLOCK_FRAMES]
        yield np.abs(rfft(block * window, axis=1, overwrite_x=True))


class SpectralCentroidExtractor(_SpectralExtractor):
    """频谱质心：幅度谱的加权平均频率。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("spectral_centroid", "spectral.centroid")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        frequencies, magnitudes, total, frame_count = self._analyze(ctx)
        diagnostics = self._diagnostics(frame_count)
        if total <= 0.0:
            diagnostics["silent"] = "true"
            return self._result(value=0.0, unit="Hz", confidence=0.0, diagnostics=diagnostics)
        value = float((frequencies * magnitudes).sum() / total)
        return self._result(value=value, unit="Hz", confidence=1.0, diagnostics=diagnostics)


class SpectralRolloffExtractor(_SpectralExtractor):
    """频谱滚降：累计幅度达到指定比例时的频率。"""

    def __init__(
        self,
        *,
        roll_percent: float = DEFAULT_ROLLOFF_PERCENT,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
    ) -> None:
        super().__init__(n_fft=n_fft, hop_length=hop_length)
        if not math.isfinite(roll_percent) or not 0.0 < roll_percent < 1.0:
            raise ValueError("roll_percent must be in (0, 1)")
        self._roll_percent = roll_percent

    @property
    def meta(self) -> PluginMeta:
        return _meta("rolloff", "spectral.rolloff")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        frequencies, magnitudes, total, frame_count = self._analyze(ctx)
        diagnostics = self._diagnostics(frame_count)
        diagnostics["roll_percent"] = f"{self._roll_percent:g}"
        if total <= 0.0:
            diagnostics["silent"] = "true"
            return self._result(value=0.0, unit="Hz", confidence=0.0, diagnostics=diagnostics)
        cumulative = np.cumsum(magnitudes)
        index = int(np.searchsorted(cumulative, self._roll_percent * total, side="left"))
        value = float(frequencies[min(index, frequencies.size - 1)])
        return self._result(value=value, unit="Hz", confidence=1.0, diagnostics=diagnostics)


class SpectralBandwidthExtractor(_SpectralExtractor):
    """频谱带宽：幅度谱相对质心的加权标准差。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("bandwidth", "spectral.bandwidth")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        frequencies, magnitudes, total, frame_count = self._analyze(ctx)
        diagnostics = self._diagnostics(frame_count)
        if total <= 0.0:
            diagnostics["silent"] = "true"
            return self._result(value=0.0, unit="Hz", confidence=0.0, diagnostics=diagnostics)
        centroid = float((frequencies * magnitudes).sum() / total)
        variance = float((np.square(frequencies - centroid) * magnitudes).sum() / total)
        diagnostics["centroid_hz"] = f"{centroid:.6f}"
        return self._result(value=float(np.sqrt(variance)), unit="Hz", confidence=1.0, diagnostics=diagnostics)


class SpectralFlatnessExtractor(_SpectralExtractor):
    """频谱平坦度：幅度谱几何均值 / 算术均值，范围 ``[0, 1]``。"""

    @property
    def meta(self) -> PluginMeta:
        return _meta("flatness", "spectral.flatness")

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        _, magnitudes, total, frame_count = self._analyze(ctx)
        diagnostics = self._diagnostics(frame_count)
        if total <= 0.0:
            diagnostics["silent"] = "true"
            return self._result(value=0.0, unit="ratio", confidence=0.0, diagnostics=diagnostics)
        shifted = magnitudes + _FLATNESS_EPSILON * float(np.max(magnitudes))
        geometric = float(np.exp(np.mean(np.log(shifted))))
        arithmetic = float(np.mean(shifted))
        value = min(1.0, max(0.0, geometric / arithmetic))
        return self._result(value=value, unit="ratio", confidence=1.0, diagnostics=diagnostics)


__all__ = [
    "DEFAULT_HOP_LENGTH",
    "DEFAULT_N_FFT",
    "CrestFactorExtractor",
    "PeakExtractor",
    "RmsExtractor",
    "SpectralBandwidthExtractor",
    "SpectralCentroidExtractor",
    "SpectralFlatnessExtractor",
    "SpectralRolloffExtractor",
    "ZeroCrossingRateExtractor",
]
