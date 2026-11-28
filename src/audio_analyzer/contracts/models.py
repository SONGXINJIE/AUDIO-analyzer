"""契约层数据模型。

本模块只允许导入 Python 标准库及同层的 ``metadata``。所有模型均为冻结
dataclass，保证跨插件共享时不会被意外修改。
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, cast

from .metadata import CONTRACT_VERSION

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]

type FeatureStatus = Literal["ok", "degraded"]

SCHEMA_VERSION: Final[int] = 1


def _validate_json_value(value: object, path: str = "value") -> None:
    """递归校验一个值可 JSON 序列化且不含 NaN / Inf。

    Args:
        value: 待校验的值。
        path: 错误信息中的定位路径，递归时自动拼接。

    Raises:
        TypeError: 含不可 JSON 序列化的类型，或映射的键不是字符串。
        ValueError: 浮点数为 NaN 或无穷大。
    """
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite float: {value!r}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_json_value(item, f"{path}[{index}]")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} has a non-string key: {key!r}")
            _validate_json_value(item, f"{path}[{key!r}]")
        return
    raise TypeError(f"{path} must be JSON-serialisable, got {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class DecodeLimits:
    """解码输入上限，防止超大文件造成内存耗尽。

    Attributes:
        max_bytes: 允许的最大文件字节数，必须为正。
        max_duration_s: 允许的最大音频时长（秒），必须为正的有限数。
        max_decoded_bytes: 允许的最大解码后样本字节数（float64），``None`` 表示不限制。
    """

    max_bytes: int
    max_duration_s: float
    max_decoded_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        if not math.isfinite(self.max_duration_s) or self.max_duration_s <= 0:
            raise ValueError("max_duration_s must be a positive finite number")
        if self.max_decoded_bytes is not None and self.max_decoded_bytes <= 0:
            raise ValueError("max_decoded_bytes must be a positive integer or None")


@dataclass(frozen=True, slots=True)
class AudioSegment:
    """解码后的音频片段。

    ``samples`` 使用标准库 ``Sequence`` 抽象，运行时由 Codec 传入只读序列
    （通常是数值数组的只读视图）；契约层本身不依赖任何第三方包。

    Attributes:
        samples: 只读样本序列，不得为空。
        sample_rate: 采样率（Hz），必须为正。
        channels: 声道数，必须为正。
        duration_s: 时长（秒），必须为非负有限数。
        source_hash: 源文件内容哈希，贯穿缓存键与结果留痕。
    """

    samples: Sequence[float]
    sample_rate: int
    channels: int
    duration_s: float
    source_hash: str

    def __post_init__(self) -> None:
        if len(self.samples) == 0:
            raise ValueError("samples must not be empty")
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if self.channels <= 0:
            raise ValueError("channels must be positive")
        if not math.isfinite(self.duration_s) or self.duration_s < 0:
            raise ValueError("duration_s must be a non-negative finite number")
        if not self.source_hash:
            raise ValueError("source_hash must not be empty")


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    """所有特征插件共享的只读上下文。

    预处理在核心层只执行一次，产出的 ``preprocessed`` 以只读视图传给每个插件。
    ``memo`` 是本次分析专用的派生结果缓存：插件可在其中存放不可变的中间结果
    （例如频谱摘要），但不得修改 ``segment`` / ``preprocessed`` / ``params``。

    Attributes:
        segment: 原始解码片段。
        preprocessed: 预处理后的样本序列。
        params: 本次分析的标量参数。
        profile: 使用的 profile 名称。
        memo: 按次分析共享的派生结果缓存；不参与相等性比较，也不序列化。
        feature_names: 本次分析实际启用的特征插件名集合；空集合表示调用方
            未提供，插件应回退到只计算自身分组。

    预处理可能改变采样率，因此需要频率轴的特征必须使用 :attr:`sample_rate`
    （预处理后的有效采样率），而不是 ``segment.sample_rate``（解码时的原始
    采样率）。两者在未重采样时相同。
    """

    segment: AudioSegment
    preprocessed: Sequence[float]
    params: Mapping[str, JsonScalar]
    profile: str
    memo: MutableMapping[object, object] = field(default_factory=dict, compare=False, repr=False)
    feature_names: frozenset[str] = field(default_factory=frozenset, compare=False, repr=False)

    @property
    def sample_rate(self) -> int:
        """预处理后样本的有效采样率（Hz）。

        ``params["target_sr"]`` 由 ``build_context`` 与解析后的预处理设置保持
        一致；缺失或非法时回退到解码采样率。
        """

        target = self.params.get("target_sr")
        if isinstance(target, int) and not isinstance(target, bool) and target > 0:
            return target
        return self.segment.sample_rate

    def __post_init__(self) -> None:
        if len(self.preprocessed) == 0:
            raise ValueError("preprocessed must not be empty")
        if not self.profile:
            raise ValueError("profile must not be empty")
        if not isinstance(self.memo, MutableMapping):
            raise TypeError("memo must be a mutable mapping")
        if not isinstance(self.feature_names, frozenset):
            raise TypeError("feature_names must be a frozenset")
        for name in cast("Iterable[object]", self.feature_names):
            if not isinstance(name, str) or not name:
                raise TypeError("feature_names must contain non-empty strings")
        for key, value in self.params.items():
            if not isinstance(key, str):
                raise TypeError("params keys must be str")
            # 类型契约是 Mapping[str, JsonScalar]；这里显式拒绝嵌套 JSON，
            # 避免缓存键与预处理参数出现未定义的结构。
            if value is not None and not isinstance(value, (str, int, float, bool)):
                raise TypeError(f"params[{key!r}] must be a JSON scalar")
            _validate_json_value(value, f"params[{key!r}]")


@dataclass(frozen=True, slots=True)
class FeatureResult:
    """单个插件的产出。

    ``value`` 被严格限制为可 JSON 序列化的类型且不含非有限浮点数，这是缓存
    采用 JSON 而非 pickle 的前提，用于消除反序列化 RCE 风险。

    Attributes:
        name: 插件名，须与 ``AnalysisResult.features`` 中的键一致。
        plugin_version: 产出该结果的插件版本。
        value: 结果值，仅允许 JSON 可序列化类型。
        unit: 结果单位。
        confidence: 置信度，取值区间 ``[0.0, 1.0]`` 的有限数。
        diagnostics: 诊断信息，键与值均为字符串。
        status: ``ok`` 或 ``degraded``。
    """

    name: str
    plugin_version: str
    value: JsonValue
    unit: str
    confidence: float
    diagnostics: Mapping[str, str]
    status: FeatureStatus = "ok"

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("name must not be empty")
        if not self.plugin_version:
            raise ValueError("plugin_version must not be empty")
        if not math.isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be a finite number in [0.0, 1.0]")
        if self.status not in ("ok", "degraded"):
            raise ValueError("status must be 'ok' or 'degraded'")
        for key, value in cast("Mapping[object, object]", self.diagnostics).items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("diagnostics must map str to str")
        _validate_json_value(self.value)


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """一次完整分析的结果，包含可复现与可解释所需的全部元数据。

    Attributes:
        source: 输入文件标识。
        profile: 使用的 profile 名称。
        contract_version: 产出该结果时遵循的契约主版本。
        features: 插件名到 ``FeatureResult`` 的映射。
        timings: 各阶段耗时（秒），非负有限数。
        warnings: 警告列表，插件降级时必须非空。
        schema_version: 结果结构版本。
    """

    source: str
    profile: str
    contract_version: int
    features: Mapping[str, FeatureResult]
    timings: Mapping[str, float]
    warnings: tuple[str, ...]
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.source:
            raise ValueError("source must not be empty")
        if not self.profile:
            raise ValueError("profile must not be empty")
        if self.contract_version != CONTRACT_VERSION:
            raise ValueError(f"contract_version mismatch: got {self.contract_version}, expected {CONTRACT_VERSION}")
        if self.schema_version <= 0:
            raise ValueError("schema_version must be positive")
        for name, result in cast("Mapping[object, object]", self.features).items():
            if not isinstance(name, str) or not isinstance(result, FeatureResult):
                raise TypeError("features must map str to FeatureResult")
            if result.name != name:
                raise ValueError(f"features key {name!r} does not match result.name {result.name!r}")
        for name, seconds in self.timings.items():
            if not isinstance(name, str):
                raise TypeError("timings keys must be str")
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError(f"timings[{name!r}] must be a non-negative finite number")
        for warning in self.warnings:
            if not isinstance(warning, str):
                raise TypeError("warnings must contain only str")
