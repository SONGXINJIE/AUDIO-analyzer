# 契约层 API 参考

本文档描述 `audio_analyzer.contracts` 的公开 API：数据模型、插件协议、插件元数据、异常与校验规则。所有内容以当前代码为准；标注「规划中」的 API 尚不存在。

> 基线：`audio-analyzer 0.1.0`，`CONTRACT_VERSION = 1`，`SCHEMA_VERSION = 1`。

## 1. 导入方式

推荐从契约层公共入口导入：

```python
from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioAnalyzerError,
    AudioSegment,
    BatchReporter,
    Codec,
    ConfigError,
    ContractVersionError,
    DecodeError,
    DecodeLimits,
    FeatureExtractor,
    FeatureResult,
    FeatureStatus,
    JsonScalar,
    JsonValue,
    PluginError,
    PluginMeta,
    Reporter,
)
```

包顶层 `audio_analyzer` 再导出同一组名称（另含 `__version__`）：

```python
import audio_analyzer as aa

print(aa.__version__)        # "0.1.0"
print(aa.CONTRACT_VERSION)   # 1
```

`audio_analyzer/__init__.py` 不包含业务逻辑，只做再导出。

## 2. 公开 API 总览

| 名称 | 类别 | 定义位置 | 说明 |
|---|---|---|---|
| `CONTRACT_VERSION` | 常量 `Final[int]` | `contracts/metadata.py` | 契约主版本，当前为 `1` |
| `SCHEMA_VERSION` | 常量 `Final[int]` | `contracts/models.py` | `AnalysisResult` 结构版本，当前为 `1` |
| `JsonScalar` | 类型别名 | `contracts/models.py` | `str \| int \| float \| bool \| None` |
| `JsonValue` | 递归类型别名 | `contracts/models.py` | 标量、`list[JsonValue]` 或 `dict[str, JsonValue]` |
| `FeatureStatus` | 类型别名 | `contracts/models.py` | `Literal["ok", "degraded"]` |
| `DecodeLimits` | 冻结 dataclass | `contracts/models.py` | 解码输入上限 |
| `AudioSegment` | 冻结 dataclass | `contracts/models.py` | 解码后的音频片段 |
| `AnalysisContext` | 冻结 dataclass | `contracts/models.py` | 所有特征插件共享的只读上下文 |
| `FeatureResult` | 冻结 dataclass | `contracts/models.py` | 单个插件的产出 |
| `AnalysisResult` | 冻结 dataclass | `contracts/models.py` | 一次完整分析的结果 |
| `Codec` | `runtime_checkable` Protocol | `contracts/protocols.py` | 音频解码插件 |
| `FeatureExtractor` | `runtime_checkable` Protocol | `contracts/protocols.py` | 特征提取插件 |
| `Reporter` | `runtime_checkable` Protocol | `contracts/protocols.py` | 结果渲染插件 |
| `BatchReporter` | `runtime_checkable` Protocol | `contracts/protocols.py` | 批量结果渲染插件（`render_many`） |
| `PluginMeta` | 冻结 dataclass | `contracts/metadata.py` | 插件能力与版本声明 |
| `AudioAnalyzerError` | 异常基类 | `contracts/errors.py` | 所有项目自定义异常的基类 |
| `DecodeError` | 异常 | `contracts/errors.py` | 输入缺失、编码不支持或内容损坏 |
| `ConfigError` | 异常 | `contracts/errors.py` | 配置非法、profile 名称非法、依赖声明有误 |
| `PluginError` | 异常 | `contracts/errors.py` | 插件执行失败，携带插件名与阶段 |
| `ContractVersionError` | 异常 | `contracts/errors.py` | 插件契约主版本不匹配 |

## 3. 常量与类型别名

### 3.1 `CONTRACT_VERSION`

```python
CONTRACT_VERSION: Final[int] = 1
```

- 契约主版本，整数。
- 插件注册时必须与 `PluginMeta.contract_version` 一致。
- 修改公开数据模型、协议成员或异常语义时，评估是否递增。
- 当前测试强制其为 `1`。

### 3.2 `SCHEMA_VERSION`

```python
SCHEMA_VERSION: Final[int] = 1
```

- `AnalysisResult.schema_version` 的默认值。
- 表示结果结构版本，与契约主版本分离。
- 当前测试强制其为 `1`。

### 3.3 `JsonScalar` / `JsonValue` / `FeatureStatus`

```python
type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]
type FeatureStatus = Literal["ok", "degraded"]
```

使用 Python 3.12 的 `type` 语句定义。`JsonValue` 是递归类型，允许嵌套列表与字典；字典键必须是字符串。

## 4. 数据模型

所有模型均为：

```python
@dataclass(frozen=True, slots=True)
```

### 4.1 `DecodeLimits`

```python
@dataclass(frozen=True, slots=True)
class DecodeLimits:
    max_bytes: int
    max_duration_s: float
    max_decoded_bytes: int | None = None
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `max_bytes` | `int` | 必须 `> 0` |
| `max_duration_s` | `float` | 必须是正有限数（`> 0` 且非 `NaN` / `Inf`） |
| `max_decoded_bytes` | `int \| None` | 默认 `None`（不限制）；非 `None` 时必须 `> 0` |

校验失败抛 `ValueError`。`max_decoded_bytes` 防止高采样率 / 多声道文件在解码为 float64 时耗尽内存。

```python
from audio_analyzer.contracts import DecodeLimits

limits = DecodeLimits(max_bytes=64 * 1024 * 1024, max_duration_s=600.0, max_decoded_bytes=2 * 1024**3)
```

### 4.2 `AudioSegment`

```python
@dataclass(frozen=True, slots=True)
class AudioSegment:
    samples: Sequence[float]
    sample_rate: int
    channels: int
    duration_s: float
    source_hash: str
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `samples` | `Sequence[float]` | 不得为空；约定为只读序列 / 只读数组视图 |
| `sample_rate` | `int` | 必须 `> 0` |
| `channels` | `int` | 必须 `> 0` |
| `duration_s` | `float` | 必须 `>= 0` 且有限 |
| `source_hash` | `str` | 不得为空；贯穿缓存键与结果留痕 |

校验失败抛 `ValueError`。

注意：

- 契约层**不校验** `samples` 中每个样本是否为有限数。NaN / Inf 检查由解码层在构造 `AudioSegment` 之前负责；核心层 `core/compute.py` 预处理时也会拒绝非有限样本。
- `samples` 使用标准库 `Sequence` 抽象，契约层不依赖 NumPy。运行时通常传入数值数组的只读视图。
- `frozen=True` 只阻止属性重新绑定，不深层冻结 `samples` 引用的容器。

```python
from audio_analyzer.contracts import AudioSegment

segment = AudioSegment(
    samples=(0.0, 0.5, -0.5),
    sample_rate=22050,
    channels=1,
    duration_s=3 / 22050,
    source_hash="sha256:demo",
)
```

### 4.3 `AnalysisContext`

```python
@dataclass(frozen=True, slots=True)
class AnalysisContext:
    segment: AudioSegment
    preprocessed: Sequence[float]
    params: Mapping[str, JsonScalar]
    profile: str
    feature_names: frozenset[str] = frozenset()
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `segment` | `AudioSegment` | 原始解码片段 |
| `preprocessed` | `Sequence[float]` | 不得为空；约定为只读视图 |
| `params` | `Mapping[str, JsonScalar]` | 键必须为 `str`；每个值必须是 JSON 标量（`str` / `int` / `float` / `bool` / `None`），不得为嵌套 `list` / `dict`，且通过有限值校验 |
| `profile` | `str` | 不得为空 |
| `memo` | `MutableMapping[object, object]` | 默认空字典；按次分析共享的派生结果缓存，不参与相等性比较，不序列化 |
| `feature_names` | `frozenset[str]` | 本次请求实际启用的特征名；由编排器注入，直接构造时为空集合；不参与相等性比较，也不进入缓存键 |
| `sample_rate` | `int`（只读属性） | 预处理后的有效采样率：优先取正整数 `params["target_sr"]`，否则回退 `segment.sample_rate` |

校验失败：

- `preprocessed` 为空或 `profile` 为空：`ValueError`。
- `params` 的值不是 JSON 标量或不可 JSON 序列化：`TypeError`。
- `params` 的值含 `NaN` / `Inf`：`ValueError`。
- `params` 的映射键不是字符串：`TypeError`。
- `memo` 不是可变映射：`TypeError`。
- `feature_names` 不是 `frozenset`，或元素不是非空字符串：`TypeError`。

运行时显式拒绝嵌套 `list` / `dict`，与 `Mapping[str, JsonScalar]` 类型注解保持一致。`memo` 用于插件在单次分析内共享不可变派生结果（例如频谱摘要）；输入字段仍保持只读。频率相关插件必须使用 `ctx.sample_rate`，不能使用 `ctx.segment.sample_rate`，否则重采样后 Hz 类特征会按原始采样率解释。

`feature_names` 是插件层的计算范围提示：编排器在解析请求后注入本次实际执行的插件名（含依赖自动纳入的插件），高级频谱插件据此只计算被请求的分组。库用户直接构造上下文时保持空集合，插件回退为只计算自身分组；`memo` 与 `params` 不受注入影响，缓存键也不包含该字段，因此同一插件在不同请求集合下仍命中同一缓存条目。

```python
from audio_analyzer.contracts import AnalysisContext

ctx = AnalysisContext(
    segment=segment,
    preprocessed=segment.samples,
    params={"target_sr": 22050, "mono": True},
    profile="fast",
)
```

### 4.4 `FeatureResult`

```python
@dataclass(frozen=True, slots=True)
class FeatureResult:
    name: str
    plugin_version: str
    value: JsonValue
    unit: str
    confidence: float
    diagnostics: Mapping[str, str]
    status: FeatureStatus = "ok"
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `name` | `str` | 不得为空；在 `AnalysisResult.features` 中必须与键一致 |
| `plugin_version` | `str` | 不得为空 |
| `value` | `JsonValue` | 必须是 JSON 可序列化类型，且不含 `NaN` / `Inf` |
| `unit` | `str` | 单位文本；当前不校验非空 |
| `confidence` | `float` | 有限数，取值区间 `[0.0, 1.0]` |
| `diagnostics` | `Mapping[str, str]` | 键和值都必须是 `str` |
| `status` | `FeatureStatus` | 只能是 `"ok"` 或 `"degraded"`，默认 `"ok"` |

校验失败：

- `name` / `plugin_version` 为空：`ValueError`。
- `confidence` 非有限或越界：`ValueError`。
- `status` 非法：`ValueError`。
- `diagnostics` 的键或值不是 `str`：`TypeError`。
- `value` 不可 JSON 序列化：`TypeError`。
- `value` 含非有限浮点：`ValueError`。

`value` 允许的类型：

- `None`、`bool`、`str`、`int`
- 有限 `float`
- `list[JsonValue]`
- `dict[str, JsonValue]`

`value` 不允许的类型：

- `tuple`、`set`、`bytes`
- 自定义对象
- 非字符串键的字典
- `NaN`、`Inf`、`-Inf`

```python
from audio_analyzer.contracts import FeatureResult

result = FeatureResult(
    name="loudness",
    plugin_version="1.0.0",
    value=-14.2,
    unit="LUFS",
    confidence=0.95,
    diagnostics={"method": "rms"},
)

degraded = FeatureResult(
    name="loudness",
    plugin_version="1.0.0",
    value=None,
    unit="LUFS",
    confidence=0.0,
    diagnostics={"error": "timeout"},
    status="degraded",
)
```

### 4.5 `AnalysisResult`

```python
@dataclass(frozen=True, slots=True)
class AnalysisResult:
    source: str
    profile: str
    contract_version: int
    features: Mapping[str, FeatureResult]
    timings: Mapping[str, float]
    warnings: tuple[str, ...]
    schema_version: int = SCHEMA_VERSION
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `source` | `str` | 不得为空 |
| `profile` | `str` | 不得为空 |
| `contract_version` | `int` | 必须等于 `CONTRACT_VERSION` |
| `features` | `Mapping[str, FeatureResult]` | 键必须是 `str`，值必须是 `FeatureResult`，且 `result.name == key` |
| `timings` | `Mapping[str, float]` | 键必须是 `str`，值必须是非负有限数 |
| `warnings` | `tuple[str, ...]` | 每个元素必须是 `str` |
| `schema_version` | `int` | 必须 `> 0`，默认 `SCHEMA_VERSION` |

校验失败：

- `source` / `profile` 为空：`ValueError`。
- `contract_version` 不匹配：`ValueError`（注意不是 `ContractVersionError`）。
- `schema_version <= 0`：`ValueError`。
- `features` 的键或值类型错误：`TypeError`。
- `features[key].name != key`：`ValueError`。
- `timings` 的键不是 `str`：`TypeError`；值为负或非有限：`ValueError`。
- `warnings` 含非 `str` 元素：`TypeError`。

```python
from audio_analyzer.contracts import CONTRACT_VERSION, AnalysisResult

analysis = AnalysisResult(
    source="track.flac",
    profile="fast",
    contract_version=CONTRACT_VERSION,
    features={result.name: result},
    timings={"decode": 0.12, "compute": 0.03},
    warnings=(),
)
```

## 5. 插件协议

三个协议都定义在 [`contracts/protocols.py`](../src/audio_analyzer/contracts/protocols.py)，均为 `typing.Protocol` + `@runtime_checkable`。

### 5.1 `Codec`

```python
@runtime_checkable
class Codec(Protocol):
    @property
    def meta(self) -> PluginMeta: ...

    def supports(self, suffix: str) -> bool: ...

    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment: ...
```

| 成员 | 签名 | 约定 |
|---|---|---|
| `meta` | `PluginMeta` | 插件元数据；注册时校验契约版本 |
| `supports` | `(suffix: str) -> bool` | 判断扩展名是否受支持；测试示例使用带点的 `".wav"` |
| `decode` | `(path: str, limits: DecodeLimits) -> AudioSegment` | 同步解码；失败抛 `DecodeError` |

### 5.2 `FeatureExtractor`

```python
@runtime_checkable
class FeatureExtractor(Protocol):
    @property
    def meta(self) -> PluginMeta: ...

    def compute(self, ctx: AnalysisContext) -> FeatureResult: ...
```

| 成员 | 签名 | 约定 |
|---|---|---|
| `meta` | `PluginMeta` | 插件元数据 |
| `compute` | `(ctx: AnalysisContext) -> FeatureResult` | 必须只读 `ctx`，不得持有可变共享状态 |

### 5.3 `Reporter`

```python
@runtime_checkable
class Reporter(Protocol):
    @property
    def meta(self) -> PluginMeta: ...

    def render(self, result: AnalysisResult) -> str: ...
```

| 成员 | 签名 | 约定 |
|---|---|---|
| `meta` | `PluginMeta` | 插件元数据 |
| `render` | `(result: AnalysisResult) -> str` | 同步渲染为文本（JSON / Markdown / NDJSON / CSV / HTML 等） |

### 5.4 `BatchReporter`

```python
@runtime_checkable
class BatchReporter(Reporter, Protocol):
    def render_many(self, results: Sequence[AnalysisResult]) -> str: ...
```

| 成员 | 签名 | 约定 |
|---|---|---|
| `render_many` | `(results: Sequence[AnalysisResult]) -> str` | 批次级渲染：CSV 表头、HTML 文档、NDJSON 多行 |

CLI 在批量输出时优先调用 `render_many`；仅实现 `Reporter` 的插件退回逐条 `render` 拼接。

### 5.5 `runtime_checkable` 的边界

`isinstance(obj, Codec)` 只检查成员是否存在，**不检查签名、参数类型或返回类型**。例如某个类存在 `decode` 属性但参数完全不对，`isinstance` 仍可能通过。因此：

- 静态类型检查（mypy strict）是主要保障。
- 运行时校验应依赖注册表的显式能力检查与契约测试。
- 测试用例覆盖「完整实现通过、缺成员拒绝、无关对象拒绝」，但不覆盖签名错误。

## 6. `PluginMeta`

```python
@dataclass(frozen=True, slots=True)
class PluginMeta:
    name: str
    version: str
    contract_version: int
    provides: frozenset[str]
    requires: frozenset[str] = frozenset()
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `name` | `str` | 正则 `^[a-z][a-z0-9_.-]{0,63}$` 整串匹配：小写字母开头，仅含 `a-z`、`0-9`、`_`、`.`、`-`，最长 64 |
| `version` | `str` | 正则 `^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$` 整串匹配：字母或数字开头，最长 64 |
| `contract_version` | `int` | 必须等于 `CONTRACT_VERSION`（当前 `1`） |
| `provides` | `frozenset[str]` | 不得为空；每个能力名不得为空字符串 |
| `requires` | `frozenset[str]` | 默认空集合；每个能力名不得为空；不得与 `provides` 重叠 |

异常：

- 名称 / 版本格式非法（含结尾换行）：`ValueError`。
- `contract_version` 不匹配：`ContractVersionError`，携带 `name`、`expected`、`actual`。
- `provides` 为空：`ValueError`。
- 能力名为空：`ValueError`。
- `requires` 与 `provides` 重叠（自依赖环）：`ValueError`。

```python
from audio_analyzer.contracts import CONTRACT_VERSION, PluginMeta

meta = PluginMeta(
    name="spectral_centroid",
    version="1.0.0",
    contract_version=CONTRACT_VERSION,
    provides=frozenset({"spectral.centroid"}),
    requires=frozenset({"spectral.stft"}),
)
```

`provides` / `requires` 中放的是**能力标识**，用于注册表构建依赖 DAG；不是 Python 模块路径，也不是插件类名。`requires` 中的能力必须由某个已注册插件提供，否则核心层注册表会拒绝。

## 7. 异常层次

```text
Exception
└── AudioAnalyzerError
    ├── DecodeError
    ├── ConfigError
    ├── PluginError
    └── ContractVersionError
```

| 异常 | 构造签名 | 属性 | 用途 |
|---|---|---|---|
| `AudioAnalyzerError` | `(message)` | — | 所有项目自定义异常的基类 |
| `DecodeError` | `(message)` | — | 输入文件缺失、编码不支持、内容损坏 |
| `ConfigError` | `(message)` | — | 配置非法、profile 名称非法、依赖声明有误 |
| `PluginError` | `(plugin: str, stage: str, message: str)` | `plugin`、`stage`、`message` | 插件执行失败；核心层据此映射为降级与 warning；实现 `__reduce__`，可跨进程传输 |
| `ContractVersionError` | `(name: str, expected: int, actual: int)` | `name`、`expected`、`actual` | 插件契约主版本不匹配 |

消息格式：

```python
PluginError("rms", "compute", "input is empty")
# str(...) == "[rms/compute] input is empty"

ContractVersionError("legacy", expected=1, actual=7)
# str(...) == "plugin 'legacy' declares contract version 7, expected 1"
```

`stage` 的约定取值：`decode`、`compute`、`render`（设计规格 §5.3 示例）。当前代码不枚举限制，传入其他字符串不会被拒绝。

## 8. 内部校验函数 `_validate_json_value`

```python
def _validate_json_value(value: object, path: str = "value") -> None: ...
```

位置：[`contracts/models.py`](../src/audio_analyzer/contracts/models.py)。这是私有函数，不在 `__all__` 中，可能随实现调整，不属于稳定公开 API。

行为：

- 接受 `None`、`bool`、`str`、`int`、有限 `float`、`list`、`Mapping`。
- 对 `list` 逐项递归；对 `Mapping` 逐键递归，且键必须是 `str`。
- 其他类型抛 `TypeError`。
- 非有限浮点抛 `ValueError`。
- 错误信息包含递归定位路径，例如 `value['items'][0]`、`params['ratio']`。

该函数被 `AnalysisContext.params`、`FeatureResult.value` 的 `__post_init__` 调用，是「禁用 pickle、缓存结果必须可 JSON 序列化」这一架构约束的运行时兜底。

## 9. 序列化与冻结语义

### 9.1 JSON 序列化

`FeatureResult` 与 `AnalysisResult` 可以直接通过 `dataclasses.asdict` + `json.dumps` 序列化：

```python
import dataclasses
import json

payload = json.dumps(dataclasses.asdict(analysis), ensure_ascii=False)
```

前提：

- `FeatureResult.value` 必须是 JSON 值（见 4.4）。
- `diagnostics`、`params`、`timings` 的键必须是字符串。
- 不要传入不可 JSON 序列化的自定义对象。

### 9.2 冻结不等于深冻结

`@dataclass(frozen=True)` 只阻止重新绑定字段：

```python
segment.sample_rate = 44100  # FrozenInstanceError
```

但它不会冻结字段引用的容器：

- `AudioSegment.samples` 若是可变列表，仍可被原地修改。
- `AnalysisContext.params` 若是可变字典，仍可被原地修改。
- `FeatureResult.diagnostics`、`AnalysisResult.features` / `timings` 同理。

因此架构中的「只读上下文」指输入字段只读，依赖调用方传入只读视图 / 不可变容器，并由核心层在构造上下文时保证；`memo` 是唯一的按次分析派生缓存，插件只能存放不可变结果。

## 10. 完整示例：一个最小特征提取器

以下示例只依赖契约层，可直接运行；它不涉及核心层、注册表或 CLI。核心层端到端示例见 [core_api.md](core_api.md)。

```python
from __future__ import annotations

import dataclasses
import json

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    FeatureExtractor,
    FeatureResult,
    PluginMeta,
)


class RmsExtractor:
    """按 preprocessed 样本计算 RMS 的最小特征提取器。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="rms",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"loudness.rms"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = ctx.preprocessed
        mean_square = sum(float(sample) ** 2 for sample in samples) / len(samples)
        rms = mean_square**0.5
        return FeatureResult(
            name="rms",
            plugin_version=self.meta.version,
            value=rms,
            unit="amplitude",
            confidence=1.0,
            diagnostics={"sample_count": str(len(samples))},
        )


segment = AudioSegment(
    samples=(0.0, 0.5, -0.5),
    sample_rate=22050,
    channels=1,
    duration_s=3 / 22050,
    source_hash="sha256:demo",
)
context = AnalysisContext(
    segment=segment,
    preprocessed=segment.samples,
    params={"target_sr": 22050},
    profile="fast",
)

extractor = RmsExtractor()
assert isinstance(extractor, FeatureExtractor)

feature = extractor.compute(context)
result = AnalysisResult(
    source="demo.wav",
    profile="fast",
    contract_version=CONTRACT_VERSION,
    features={feature.name: feature},
    timings={"compute": 0.001},
    warnings=(),
)

print(json.dumps(dataclasses.asdict(result), ensure_ascii=False, indent=2))
```

预期输出（数值随样本而定）：

```json
{
  "source": "demo.wav",
  "profile": "fast",
  "contract_version": 1,
  "features": {
    "rms": {
      "name": "rms",
      "plugin_version": "1.0.0",
      "value": 0.408248290463863,
      "unit": "amplitude",
      "confidence": 1.0,
      "diagnostics": {
        "sample_count": "3"
      },
      "status": "ok"
    }
  },
  "timings": {
    "compute": 0.001
  },
  "warnings": [],
  "schema_version": 1
}
```

## 11. API 稳定性

| 范围 | 稳定性 | 说明 |
|---|---|---|
| `contracts` 公开名称（`__all__`） | 稳定基座 | 变更需评估 `CONTRACT_VERSION` 与 `CHANGELOG.md` |
| 数据模型字段与校验规则 | 稳定基座 | 新增字段优先提供默认值；删除 / 重命名属于破坏性变更 |
| 协议成员 | 稳定基座 | 新增成员会影响所有实现，需按破坏性变更处理 |
| `_validate_json_value` | 私有 | 不属于公开 API，可随实现调整 |
| `core` 公开 API | 当前阶段 | 已实现；内置插件与 CLI 通过组合根接入；变更需记录 `CHANGELOG.md` |
| 插件层 / CLI API | 当前阶段 | 已实现首版内置插件与 CLI；变更需记录 `CHANGELOG.md` |

## 12. 相关文档

- [项目架构](architecture.md)
- [核心层 API](core_api.md)
- [开发与运行](development.md)
- [设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)
- [领域术语](../CONTEXT.md)
