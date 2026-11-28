# 核心层 API 参考

本文档描述 `audio_analyzer.core` 的公开 API：插件注册表、分析编排器、内容寻址缓存、共享数值上下文与错误降级策略。

> 基线：`audio-analyzer 0.1.0`，`CONTRACT_VERSION = 1`。核心层、内置插件、CLI 与 profile 配置加载器已实现。

## 1. 导入方式

推荐从核心层公共入口导入：

```python
from audio_analyzer.core import (
    AnalysisOrchestrator,
    AnalysisResultCache,
    CacheStats,
    ErrorLevel,
    FeatureCache,
    OrchestratorSettings,
    PluginFactory,
    PluginKind,
    PluginParams,
    PluginRecord,
    PluginRegistry,
    PluginSource,
    PreprocessSettings,
    ResultCacheStats,
    build_cache_key,
    build_context,
    build_result_cache_key,
    classify_exception,
    degraded_result,
    preprocess,
    truncate_error_message,
    warning_message,
)
```

核心层只依赖 `audio_analyzer.contracts`；其中 `core/compute.py` 额外使用 NumPy（见第 7 节边界说明）。

## 2. API 总览

| 名称 | 类别 | 定义位置 | 说明 |
|---|---|---|---|
| `PluginRegistry` | 类 | `core/registry.py` | 插件注册、能力校验、依赖排序与冻结 |
| `PluginRecord` | 冻结 dataclass | `core/registry.py` | 已注册插件记录：`meta` / `plugin` / `kind` |
| `PluginKind` | 类型别名 | `core/registry.py` | `Literal["codec", "feature", "reporter"]` |
| `PluginSource` | 类型别名 | `core/registry.py` | `Callable[[], Iterable[object]]` |
| `PluginFactory` | 类型别名 | `core/registry.py` | `Callable[[PluginParams], Iterable[object]]` |
| `PluginParams` | 类型别名 | `core/registry.py` | `Mapping[str, Mapping[str, JsonScalar]]` |
| `FeatureCache` | 类 | `core/cache.py` | 文件系统特征级内容寻址缓存 |
| `CacheStats` | 冻结 dataclass | `core/cache.py` | `hits` / `misses` / `writes` / `errors` 快照 |
| `build_cache_key` | 函数 | `core/cache.py` | 计算 SHA-256 内容寻址缓存键 |
| `AnalysisResultCache` | 类 | `core/result_cache.py` | 文件系统结果级缓存（完整 `AnalysisResult`） |
| `ResultCacheStats` | 冻结 dataclass | `core/result_cache.py` | 结果缓存计数器快照 |
| `build_result_cache_key` | 函数 | `core/result_cache.py` | 计算结果级缓存键 |
| `PreprocessSettings` | 冻结 dataclass | `core/compute.py` | `target_sr` / `mono` / `normalize` |
| `preprocess` | 函数 | `core/compute.py` | 执行预处理并返回只读 float64 数组 |
| `build_context` | 函数 | `core/compute.py` | 预处理一次并构造 `AnalysisContext` |
| `AnalysisOrchestrator` | 类 | `core/orchestrator.py` | 依赖分层、并行执行、缓存、降级与结果聚合 |
| `OrchestratorSettings` | 冻结 dataclass | `core/orchestrator.py` | `max_workers` / `plugin_timeout_s` |
| `ErrorLevel` | `StrEnum` | `core/errors.py` | `INPUT` / `PLUGIN` / `SYSTEM` |
| `classify_exception` | 函数 | `core/errors.py` | 按设计规格第 7 节分类异常 |
| `degraded_result` | 函数 | `core/errors.py` | 把插件异常转换为降级 `FeatureResult` |
| `truncate_error_message` | 函数 | `core/errors.py` | 错误信息截断至 200 字符 |
| `warning_message` | 函数 | `core/errors.py` | 构造 `warnings` 条目 |

## 3. `PluginRegistry`

```python
class PluginRegistry:
    def register(self, plugin: object) -> PluginRecord: ...
    def register_all(self, plugins: Iterable[object]) -> tuple[PluginRecord, ...]: ...
    def freeze(self) -> None: ...
    def get(self, name: str) -> PluginRecord: ...
    def find(self, name: str) -> PluginRecord | None: ...
    def capability_owner(self, capability: str) -> PluginRecord | None: ...
    def records(self) -> tuple[PluginRecord, ...]: ...
    def feature_extractors(self) -> tuple[PluginRecord, ...]: ...
    def codecs(self) -> tuple[PluginRecord, ...]: ...
    def reporters(self) -> tuple[PluginRecord, ...]: ...
    def names(self) -> tuple[str, ...]: ...
    def resolve_order(self, names: Iterable[str] | None = None) -> tuple[PluginRecord, ...]: ...
    def discover(self, source: PluginSource) -> tuple[PluginRecord, ...]: ...
    @property
    def is_frozen(self) -> bool: ...
```

### 3.1 注册规则

- 插件必须通过 `.meta` 暴露 `PluginMeta`。
- 插件必须结构化实现 `Codec`、`FeatureExtractor`、`Reporter` 之一；多协议实现按 codec → feature → reporter 优先识别。
- 插件名与能力名不得重复。
- 注册表冻结后禁止继续注册。
- `PluginMeta` 构造时已校验契约主版本，非法版本在进入注册表前即抛 `ContractVersionError`。

### 3.2 依赖解析

`resolve_order(names)` 的行为：

1. `names=None` 选择全部插件；否则只选择指定插件。
2. 按 `PluginMeta.requires` 中的能力名递归补齐依赖插件。
3. 缺失能力抛 `ConfigError`。
4. 依赖成环抛 `ConfigError`。
5. 返回确定性拓扑顺序（同层按名称排序）。

能力必须唯一对应一个插件；重复能力在注册阶段即被拒绝。

### 3.3 发现与冻结

```python
registry = PluginRegistry()
registry.discover(lambda: [RmsExtractor(), PeakExtractor()])
assert registry.is_frozen
```

`discover(source)` 调用无参可调用源，注册返回的所有插件，然后冻结注册表。当前只有内置可调用源，不实现 `entry_points`、热加载或远程市场。

## 4. `AnalysisOrchestrator`

```python
class AnalysisOrchestrator:
    def __init__(
        self,
        registry: PluginRegistry,
        *,
        cache: FeatureCache | None = None,
        settings: OrchestratorSettings | None = None,
    ) -> None: ...

    def analyze(
        self,
        ctx: AnalysisContext,
        *,
        source: str,
        plugins: Iterable[str] | None = None,
    ) -> AnalysisResult: ...
```

### 4.1 `OrchestratorSettings`

| 字段 | 默认 | 约束 |
|---|---|---|
| `max_workers` | `3` | 正整数；同层并行线程上限 |
| `plugin_timeout_s` | `None` | 正有限数或 `None`；单层等待上限。设置后整层在子进程中执行，超时强制终止 |

### 4.2 `analyze` 行为

1. 校验 `source` 非空。
2. `plugins=None` 时选择全部特征提取器；显式清单中的插件必须是特征提取器。
3. 通过注册表解析依赖并自动纳入依赖插件，随后把实际执行的特征名集合注入 `AnalysisContext.feature_names`；`memo` / `params` 与缓存键保持不变。
4. 按依赖层级执行；同层插件并行。`plugin_timeout_s=None` 时在线程池内执行，设置后改用子进程隔离。
5. 每个插件按缓存键查缓存；命中则跳过 `compute`。
6. 插件成功且 `status="ok"` 时写缓存。
7. 插件级异常 / 超时 / 非法返回类型 / 结果名不匹配 → 降级 `FeatureResult` + `warnings` 条目。
8. 输入级（`DecodeError` / `ConfigError`）与系统级（`KeyboardInterrupt` / `MemoryError` / `SystemExit` 等）异常透传。
9. 聚合 `AnalysisResult`，`features` 按名称排序，`timings` 包含各插件耗时与 `"total"`。

### 4.3 并行与超时边界

- `plugin_timeout_s` 是**层级批次**的等待上限，不是严格的每插件独立计时器。
- 未设置超时：同层插件在线程池并行，`max_workers` 控制并发数。
- 设置超时：整层插件交给 `spawn` 启动的子进程，子进程内仍按 `max_workers` 并行。到达等待上限后父进程依次执行 `terminate()` / `kill()`，底层计算真正停止（G-12 已解决）。
- 子进程每完成一个插件就立即回传结果；同层某个插件超时不会丢弃已完成插件的结果。
- 隔离模式要求插件实例可 pickle，否则在启动子进程前抛 `ConfigError`；插件内不得再创建子进程（daemon 进程限制）。
- 隔离模式基于 `spawn`，调用方需遵循 `if __name__ == "__main__":` 入口约定；子进程无法启动时插件降级为 `degraded`，warning 说明工作进程提前退出。
- `AnalysisContext.memo` 不跨进程传输；频谱摘要等派生缓存只在单个子进程内共享。
- 首次隔离执行需要启动子进程并重新导入插件依赖（Windows 上包含 SciPy 时实测约 1.4 秒）；批量分析会为每个文件承担一次该成本，缓存命中时不会启动子进程。

### 4.4 依赖 DAG 的数据边界

`FeatureExtractor.compute(ctx)` 只接收 `AnalysisContext`，不接收上游特征结果。因此当前 DAG 只保证执行顺序，不提供插件间数据传递。需要数据依赖时应扩展协议，而不是在插件间共享可变状态。

## 5. `FeatureCache`

```python
class FeatureCache:
    def __init__(self, directory: str | Path, *, ttl_seconds: float | None = None) -> None: ...
    @property
    def directory(self) -> Path: ...
    @property
    def stats(self) -> CacheStats: ...
    def get(self, key: str) -> FeatureResult | None: ...
    def put(self, key: str, result: FeatureResult) -> bool: ...
    def clear(self) -> int: ...
    def __len__(self) -> int: ...
```

### 5.1 缓存键

```python
key = build_cache_key(
    source_hash=ctx.segment.source_hash,
    plugin_name=meta.name,
    plugin_version=meta.version,
    contract_version=CONTRACT_VERSION,
    params=ctx.params,
)
```

- 摘要算法：SHA-256。
- 输入：`source_hash + 插件名 + 插件版本 + 契约版本 + 管线版本 + 参数摘要`。
- 参数使用规范化 JSON（键排序、紧凑分隔符、禁止 NaN / Inf）。
- 同一路径被原地覆写为不同内容后，只要 `source_hash` 更新，缓存键即变化。

### 5.2 存储与安全

- 只缓存 `FeatureResult`；序列化为 JSON，禁用 pickle。
- 写入使用同目录临时文件 + `Path.replace()` 原子替换。
- 读取时显式校验 schema；损坏条目视为未命中并记录 warning。
- `put` 在 I/O 或序列化失败时返回 `False`，不阻断分析。
- `ttl_seconds` 可选；超过 TTL 的条目视为未命中。
- 缓存键必须是 64 位小写十六进制字符串，防止路径穿越。

### 5.3 统计

```python
stats = cache.stats
# CacheStats(hits=..., misses=..., writes=..., errors=...)
```

### 5.4 `AnalysisResultCache`

```python
class AnalysisResultCache:
    def __init__(self, directory: str | Path, *, ttl_seconds: float | None = None) -> None: ...
    @property
    def stats(self) -> ResultCacheStats: ...
    def get(self, key: str) -> AnalysisResult | None: ...
    def put(self, key: str, result: AnalysisResult) -> bool: ...
    def clear(self) -> int: ...
    def __len__(self) -> int: ...
```

结果级缓存把完整 `AnalysisResult` 存到独立目录（CLI 使用 `<cache-dir>/results`），命中后可跳过解码与预处理。

```python
key = build_result_cache_key(
    source_hash=segment.source_hash,
    profile=ctx.profile,
    params=ctx.params,
    plugins=(("rms", "1.0.0"), ("peak", "1.0.0")),
    decode_limits={"max_bytes": ..., "max_duration_s": ..., "max_decoded_bytes": ...},
    contract_version=CONTRACT_VERSION,
    pipeline_version=PIPELINE_VERSION,
    schema_version=SCHEMA_VERSION,
)
```

- 键内容包含 `RESULT_CACHE_VERSION`、源哈希、profile、参数、排序后的插件名 / 版本、解码上限与三个框架版本号。
- 参数或插件集合变化必然产生新键；插件列表顺序不影响键。
- 存储、原子写、TTL、损坏 / 版本不匹配视为未命中的行为与 `FeatureCache` 一致。
- 缓存内容显式校验 `FeatureResult` 字段与 `AnalysisResult` 不变量，避免旧 schema 污染结果。

## 6. 共享数值上下文

```python
@dataclass(frozen=True, slots=True)
class PreprocessSettings:
    target_sr: int | None = None
    mono: bool = True
    normalize: bool = True

def preprocess(segment: AudioSegment, settings: PreprocessSettings) -> np.ndarray: ...
def build_context(
    segment: AudioSegment,
    *,
    profile: str,
    params: Mapping[str, JsonScalar] | None = None,
    settings: PreprocessSettings | None = None,
) -> AnalysisContext: ...
```

### 6.1 预处理顺序

1. 展平并转换为 `float64`。
2. 校验样本非空且全部有限。
3. 校验样本数可被声道数整除。
4. 可选下混单声道（多声道按交错序列解释）。
5. 可选重采样。
6. 可选峰值归一化。
7. 返回只读、C 连续的 `float64` 数组。

### 6.2 `from_params`

`PreprocessSettings.from_params(params)` 读取：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `target_sr` | 正整数 | `None` | 目标采样率；非法值抛 `ConfigError` |
| `mono` | `bool` | `True` | 是否下混单声道 |
| `normalize` | `bool` | `True` | 是否峰值归一化 |

### 6.3 重采样实现

使用 `scipy.signal.resample_poly` 做多相滤波的带限重采样：按源 / 目标采样率的最大公约数得到有理数比例，先上采样、低通滤波、再下采样，避免线性插值在高频处产生混叠。

- 单样本信号直接复制为目标长度，避免滤波器暂态产生错误数值。
- 短音频的边界样本受滤波器暂态影响；长音频内部不受影响。
- 重采样仍不改变 `PreprocessSettings` 公开契约。
- `build_context` 会把实际生效的 `target_sr` 同步到 `AnalysisContext.params`，并以 `AnalysisContext.sample_rate` 暴露预处理后的有效采样率；频谱 / 调性 / 节奏插件必须使用该属性构造频率轴，不能使用 `segment.sample_rate`。

### 6.4 NumPy / SciPy 依赖边界

设计规格 §4.2 要求 `core/compute.py` 提供 NumPy 共享数值上下文，§4.3 又把 `core` 的允许依赖写成 `contracts` + 标准库。两者存在冲突；当前实现按 §4.2 执行：**仅 `core/compute.py` 允许导入 NumPy / SciPy**，其他 `core` 模块保持 `contracts` + 标准库。该边界已在架构文档登记。

## 7. 错误分类与降级

```python
class ErrorLevel(StrEnum):
    INPUT = "input"
    PLUGIN = "plugin"
    SYSTEM = "system"

def classify_exception(exc: BaseException) -> ErrorLevel: ...
def degraded_result(
    *,
    plugin_name: str,
    plugin_version: str,
    exc: BaseException,
    stage: str = "compute",
) -> FeatureResult: ...
def truncate_error_message(exc: BaseException) -> str: ...
def warning_message(plugin_name: str, exc: BaseException) -> str: ...
```

分类规则：

| 级别 | 异常 | 编排器行为 |
|---|---|---|
| `INPUT` | `DecodeError`、`ConfigError` | 透传，终止分析 |
| `PLUGIN` | 其他 `Exception`（含 `PluginError`、`TimeoutError`、`ValueError`） | 降级结果 + warning，继续 |
| `SYSTEM` | `KeyboardInterrupt`、`SystemExit`、`GeneratorExit`、`MemoryError` | 透传，不吞 |

`degraded_result` 产出：

- `value=None`、`unit=""`、`confidence=0.0`、`status="degraded"`。
- `diagnostics` 包含 `stage`、`error_type` 与截断后的 `error`。
- 错误信息截断至 200 字符。

## 8. 完整示例

以下示例只依赖现有代码，可直接运行；它定义两个特征提取器，构建上下文，注册插件，执行一次带缓存的编排。

```python
from __future__ import annotations

import tempfile
from pathlib import Path

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AudioSegment,
    FeatureResult,
    PluginMeta,
)
from audio_analyzer.core import (
    AnalysisOrchestrator,
    FeatureCache,
    OrchestratorSettings,
    PluginRegistry,
    build_context,
)


class RmsExtractor:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="rms",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"loudness.rms"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = list(ctx.preprocessed)
        mean_square = sum(float(sample) ** 2 for sample in samples) / len(samples)
        return FeatureResult(
            name="rms",
            plugin_version="1.0.0",
            value=mean_square**0.5,
            unit="amplitude",
            confidence=1.0,
            diagnostics={"sample_count": str(len(samples))},
        )


class PeakExtractor:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="peak",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"loudness.peak"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = list(ctx.preprocessed)
        return FeatureResult(
            name="peak",
            plugin_version="1.0.0",
            value=max(abs(float(sample)) for sample in samples),
            unit="amplitude",
            confidence=1.0,
            diagnostics={},
        )


segment = AudioSegment(
    samples=(0.5, -0.5, 0.25, -0.25),
    sample_rate=4,
    channels=1,
    duration_s=1.0,
    source_hash="sha256:demo",
)
context = build_context(
    segment,
    profile="test",
    params={"target_sr": 4, "mono": True, "normalize": False},
)

registry = PluginRegistry()
registry.register(RmsExtractor())
registry.register(PeakExtractor())

with tempfile.TemporaryDirectory() as tmp:
    orchestrator = AnalysisOrchestrator(
        registry,
        cache=FeatureCache(Path(tmp)),
        settings=OrchestratorSettings(max_workers=2),
    )
    result = orchestrator.analyze(context, source="demo.wav")

print(list(result.features))          # ['peak', 'rms']
print(result.features["rms"].value)   # 0.39528470752104744
print(result.features["peak"].value)  # 0.5
print(result.warnings)                # ()
```

## 9. 已知限制

1. 依赖 DAG 只保证执行顺序，不传递上游特征结果。
2. 超时隔离模式要求插件实例可 pickle；不可 pickle 的插件在分析开始前报 `ConfigError`。
3. 带限重采样在音频边界存在滤波器暂态；短音频的边界特征可能受影响。
4. 缓存只缓存 `FeatureResult`，且编排器只写入 `status="ok"` 的结果。
5. `core/compute.py` 是核心层中唯一允许导入 NumPy / SciPy 的模块；该边界与设计规格 §4.3 的字面表述存在冲突，等待 ADR 收敛。
6. 配置加载器位于 `adapters/cli/config.py`；核心层本身不读取 `configs/*.yaml`。

## 10. 相关文档

- [项目架构](architecture.md)
- [契约层 API](api_reference.md)
- [开发与运行](development.md)
- [设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)
