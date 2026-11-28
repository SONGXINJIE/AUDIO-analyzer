"""核心层共享数值上下文。

设计规格 §4.2 明确 ``core/compute.py`` 负责 NumPy 共享数值上下文，而 §4.3
把 ``core`` 的允许依赖写成 ``contracts`` + 标准库。两处存在冲突；本模块按
§4.2 执行——**core 中仅本模块允许导入 NumPy**，其他 core 模块保持
``contracts`` + 标准库。该边界在架构文档中登记，后续如需调整应通过 ADR 收敛。

预处理（mono / resample / normalize）只执行一次，产出的只读数组通过
``AnalysisContext.preprocessed`` 共享给所有特征插件。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import gcd
from typing import cast

import numpy as np
from scipy.signal import resample_poly

from ..contracts import AnalysisContext, AudioSegment, ConfigError, JsonScalar


@dataclass(frozen=True, slots=True)
class PreprocessSettings:
    """预处理参数。

    Attributes:
        target_sr: 目标采样率；``None`` 表示保持原采样率。
        mono: 是否下混为单声道。
        normalize: 是否做峰值归一化。
    """

    target_sr: int | None = None
    mono: bool = True
    normalize: bool = True

    def __post_init__(self) -> None:
        if self.target_sr is not None and not _is_positive_int(self.target_sr):
            raise ValueError("target_sr must be a positive integer or None")
        if not isinstance(self.mono, bool):
            raise ValueError("mono must be a bool")
        if not isinstance(self.normalize, bool):
            raise ValueError("normalize must be a bool")

    @classmethod
    def from_params(cls, params: Mapping[str, JsonScalar]) -> PreprocessSettings:
        """从分析参数构造预处理设置。

        Raises:
            ConfigError: ``target_sr`` / ``mono`` / ``normalize`` 类型或取值非法。
        """

        target_sr = params.get("target_sr")
        target_sr_value: int | None = None
        if target_sr is not None:
            if not _is_positive_int(target_sr):
                raise ConfigError("params['target_sr'] must be a positive integer")
            target_sr_value = cast("int", target_sr)
        mono = params.get("mono", True)
        if not isinstance(mono, bool):
            raise ConfigError("params['mono'] must be a bool")
        normalize = params.get("normalize", True)
        if not isinstance(normalize, bool):
            raise ConfigError("params['normalize'] must be a bool")
        return cls(target_sr=target_sr_value, mono=mono, normalize=normalize)


def preprocess(segment: AudioSegment, settings: PreprocessSettings) -> np.ndarray:
    """执行 mono / resample / normalize，返回只读的 float64 数组。

    多声道样本按交错序列解释（``[L0, R0, L1, R1, ...]``）。``mono=False`` 时
    保留交错布局并逐声道重采样，最终仍以交错序列返回。

    Raises:
        ValueError: 样本为空、含 NaN / Inf、长度不能被声道数整除，或采样率非法。
    """

    samples = np.asarray(segment.samples, dtype=np.float64)
    if samples.ndim != 1:
        samples = samples.reshape(-1)
    if samples.size == 0:
        raise ValueError("samples must not be empty")
    if not bool(np.all(np.isfinite(samples))):
        raise ValueError("samples contain non-finite values")
    if segment.sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if segment.channels <= 0:
        raise ValueError("channels must be positive")
    if samples.size % segment.channels != 0:
        raise ValueError("samples length must be divisible by channels")

    matrix = samples.reshape(-1, segment.channels)
    if settings.mono and segment.channels > 1:
        matrix = matrix.mean(axis=1, keepdims=True)

    if settings.target_sr is not None and settings.target_sr != segment.sample_rate:
        matrix = np.column_stack(
            [
                _resample_1d(matrix[:, index], segment.sample_rate, settings.target_sr)
                for index in range(matrix.shape[1])
            ]
        )

    flattened = matrix.reshape(-1)
    if settings.normalize:
        peak = float(np.max(np.abs(flattened)))
        if peak > 0.0:
            flattened = flattened / peak

    result = np.ascontiguousarray(flattened, dtype=np.float64)
    # 共享上下文必须只读；np.ndarray 的 writeable=False 是运行时约束。
    result.setflags(write=False)
    return result


def build_context(
    segment: AudioSegment,
    *,
    profile: str,
    params: Mapping[str, JsonScalar] | None = None,
    settings: PreprocessSettings | None = None,
) -> AnalysisContext:
    """预处理一次并构造只读 ``AnalysisContext``。

    ``settings`` 为 ``None`` 时从 ``params`` 读取 ``target_sr`` / ``mono`` /
    ``normalize``，缺省保持原采样率、下混单声道、峰值归一化。
    """

    if not profile:
        raise ValueError("profile must not be empty")
    actual_params = dict(params or {})
    effective_settings = settings if settings is not None else PreprocessSettings.from_params(actual_params)
    # 让 context.sample_rate 与真正执行的预处理保持一致：显式 settings 优先，
    # 且当 target_sr 为 None 时移除被忽略的旧参数。
    if effective_settings.target_sr is not None:
        actual_params["target_sr"] = effective_settings.target_sr
    else:
        actual_params.pop("target_sr", None)
    preprocessed = preprocess(segment, effective_settings)
    return AnalysisContext(
        segment=segment,
        preprocessed=cast("Sequence[float]", preprocessed),
        params=actual_params,
        profile=profile,
    )


def _resample_1d(samples: np.ndarray, source_sr: int, target_sr: int) -> np.ndarray:
    """使用多相滤波做带限重采样单声道。

    ``scipy.signal.resample_poly`` 按有理数比例上采样、低通滤波、再下采样，
    避免线性插值在高频处产生混叠。短音频的边界样本受滤波器暂态影响，长音频
    内部不受影响；单样本信号保持为常量，避免滤波器暂态产生错误数值。
    """

    if source_sr <= 0 or target_sr <= 0:
        raise ValueError("sample rates must be positive")
    target_length = max(1, round(samples.size * target_sr / source_sr))
    if samples.size == 1:
        return np.full(target_length, samples[0], dtype=np.float64)
    divisor = gcd(source_sr, target_sr)
    resampled = cast("np.ndarray", resample_poly(samples, target_sr // divisor, source_sr // divisor))
    return np.asarray(resampled, dtype=np.float64)


def _is_positive_int(value: object) -> bool:
    """运行时判定正整数，显式排除 ``bool``（它是 ``int`` 的子类）。"""

    return isinstance(value, int) and not isinstance(value, bool) and value > 0


__all__ = ["PreprocessSettings", "build_context", "preprocess"]
