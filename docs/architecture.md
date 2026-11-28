# 项目架构说明

本文档描述 `audio-analyzer` 的架构、模块职责、依赖关系与运行边界。内容以当前仓库代码为准；尚未落地的能力明确标注为「规划中」，目标设计以[设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)为准。

> 文档基线：`0.1.0`（Alpha，阶段 17）。契约层、核心层、内置插件层（15 种格式、21 个频谱 / 时域特征 + 5 个感知维度、5 种报告器）、CLI（批量 / 目录输入、文件级并发、多格式输出、两级缓存、插件参数化、硬超时隔离）、profile 配置加载器与 26 特征金标语料基线已实现；GPU 相关配置与依赖已全部移除。

## 1. 项目定位

`audio-analyzer` 是一个**纯 CPU、插件化**的音频分析平台。目标是把音频解码、特征提取与结果渲染拆分为可独立开发、独立测试、按需组合的插件，并通过稳定的契约层约束插件与核心层、适配层之间的边界。

当前阶段已交付**契约层**（冻结数据模型、插件协议、插件元数据、异常层次）、**核心层**（注册表、依赖 DAG、线程池编排、特征级与结果级缓存、共享数值上下文、错误降级）、**内置插件层**（WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV 解码、21 个频谱 / 时域特征、5 个感知维度、5 种报告器）、**CLI**（`audio-analyzer analyze` / `plugins` / `profiles`）、**profile 配置加载器与插件参数化**、**批量 / 目录分析与多格式输出**与**26 特征金标语料基线**。CQT / CENS / Tonnetz / HPCP、节拍网格对齐、PDF / Excel 报告尚未开始。

### 1.1 已实现与规划中的能力

| 层 | 目录 | 状态 | 说明 |
|---|---|---|---|
| 契约层 | [`src/audio_analyzer/contracts/`](../src/audio_analyzer/contracts/) | 已实现 | 数据模型、协议、元数据、异常；零第三方依赖 |
| 包入口 | [`src/audio_analyzer/__init__.py`](../src/audio_analyzer/__init__.py) | 已实现 | 仅再导出契约层公共 API 与版本号 |
| 核心层 | [`src/audio_analyzer/core/`](../src/audio_analyzer/core/) | 已实现 | 注册表、DAG 编排、共享数值上下文、特征级 / 结果级缓存、错误映射 |
| 插件层 | [`src/audio_analyzer/plugins/`](../src/audio_analyzer/plugins/) | 部分实现 | 已内置 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV 编解码、21 个频谱 / 时域特征、5 个感知维度、JSON / Markdown / NDJSON / CSV / HTML 报告器 |
| 适配层 | [`src/audio_analyzer/adapters/cli/`](../src/audio_analyzer/adapters/cli/) | 部分实现 | CLI（`analyze` / `plugins` / `profiles`）、profile 配置与插件参数加载器 |
| 组合根 | [`src/audio_analyzer/composition.py`](../src/audio_analyzer/composition.py) | 已实现 | 把内置插件注入 CLI，避免适配层 import 插件 |

当前 `src/` 下有 `audio_analyzer/__init__.py`、`py.typed`、`contracts/`、`core/`、`plugins/`、`adapters/`、`composition.py` 与 `__main__.py`。CLI 已可按 profile 对 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV 文件产出特征结果。

## 2. 四层架构

### 2.1 分层模型

| 层 | 角色 | 稳定性 | 允许依赖 |
|---|---|---|---|
| 契约层 `contracts` | 数据模型、协议、插件元数据、异常基类 | 稳定基座 | 仅 Python 标准库 |
| 核心层 `core` | 注册表、DAG 编排、共享数值上下文、内容寻址缓存、错误映射 | 稳定基座 | `contracts` + 标准库 |
| 插件层 `plugins` | 特征提取器、编解码器、报告器 | 可变外围 | `contracts` + 自身计算库（numpy / scipy / librosa 等） |
| 适配层 `adapters` | 首版仅 CLI | 可变外围 | `core` + `contracts` |

依赖方向单向向下：**基座不感知插件，插件不感知适配器**。

```mermaid
flowchart TB
    subgraph 外围[可变外围]
        A[adapters<br/>CLI 适配器<br/>部分实现]
        P[plugins<br/>codecs / features / reporters<br/>部分实现]
    end
    subgraph 基座[稳定基座]
        C[core<br/>registry / orchestrator / compute / cache / errors<br/>已实现]
        K[contracts<br/>models / protocols / metadata / errors<br/>已实现]
    end
    A --> C
    A --> K
    C --> K
    P --> K
    C -.->|"运行时按 Protocol 使用插件实例<br/>不 import 具体插件模块"| P
```

> 图中的虚线表示运行时协作，不是 Python import。设计规格 4.3 明确规定 `core` 禁止 import `plugins`，`adapters` 禁止 import 具体插件模块；插件实例由注册表发现后以 `Protocol` 形式注入。当前 `discover(source)` 只支持可调用的内置源，`entry_points` 与外部发现仍未实现。

### 2.2 当前目录结构

```text
e:\AUDIO
├── src/
│   └── audio_analyzer/
│       ├── __init__.py                  # 公共 API 再导出，__version__ = "0.1.0"
│       ├── __main__.py                  # python -m audio_analyzer 入口
│       ├── composition.py               # 组合根：内置插件 → CLI
│       ├── py.typed                     # PEP 561 类型标记
│       ├── contracts/                   # 已实现，仅标准库
│       │   ├── __init__.py              # 契约层公共 API
│       │   ├── models.py                # 数据模型与 JSON 值校验
│       │   ├── protocols.py             # Codec / FeatureExtractor / Reporter
│       │   ├── metadata.py              # PluginMeta / CONTRACT_VERSION
│       │   └── errors.py                # 异常层次
│       ├── core/                        # 已实现，仅 compute.py 使用 NumPy / SciPy
│       │   ├── __init__.py              # 核心层公共 API
│       │   ├── registry.py              # 插件注册、能力校验、依赖 DAG
│       │   ├── orchestrator.py          # 分层并行、缓存、超时、降级与聚合
│       │   ├── isolation.py             # 子进程隔离执行与硬超时
│       │   ├── compute.py               # 预处理与共享 AnalysisContext
│       │   ├── cache.py                 # 内容寻址缓存（JSON + 原子写）
│       │   └── errors.py                # 错误分类与降级结果
│       ├── plugins/                     # 部分实现
│       │   ├── __init__.py              # builtin_plugins 发现源
│       │   ├── codecs/
│       │   │   ├── soundfile.py         # SoundFileCodec（FLAC/OGG/MP3/AIFF）
│       │   │   ├── avcodec.py           # AvCodec（M4A/MP4/AAC/MOV）
│       │   │   └── wav.py               # WavCodec
│       │   ├── features/
│       │   │   ├── basic.py             # 基础特征 + 共享频谱摘要
│       │   │   └── spectral_advanced.py # 13 个扩展频谱 / 倒谱 / 音级特征
│       │   └── reporters/               # JSON / Markdown / NDJSON / CSV / HTML 报告器
│       └── adapters/                    # 部分实现
│           └── cli/
│               ├── __init__.py          # create_cli
│               ├── config.py            # Pydantic profile schema / inherit / 白名单
│               └── main.py              # click 命令、参数校验、退出码映射
├── tests/
│   ├── unit/contracts/                  # 契约单元测试
│   │   ├── test_models.py
│   │   ├── test_metadata.py
│   │   ├── test_errors.py
│   │   └── test_protocols.py
│   ├── unit/core/                       # 核心层单元测试
│   │   ├── test_registry.py
│   │   ├── test_orchestrator.py
│   │   ├── test_cache.py
│   │   ├── test_compute.py
│   │   └── test_errors.py
│   ├── unit/plugins/                    # 插件层单元测试
│   │   ├── test_wav_codec.py
│   │   ├── test_soundfile_codec.py
│   │   ├── test_features.py
│   │   ├── test_reporters.py
│   │   └── test_builtin_plugins.py
│   ├── unit/adapters/                   # 适配层单元测试
│   │   └── test_config.py
│   └── integration/
│       ├── test_contract_boundaries.py  # 分层依赖、零第三方依赖、版本对齐
│       ├── test_core_pipeline.py        # 预处理 → 注册表 → 编排 → 缓存
│       ├── test_builtin_pipeline.py     # WAV 解码 → 编排 → 报告
│       └── test_cli.py                  # CLI 参数、输出、退出码与缓存
├── configs/                             # 目标 schema profile
├── docs/
│   ├── README.md                        # 文档入口
│   ├── architecture.md                  # 本文档
│   ├── api_reference.md                 # 契约层 API
│   ├── core_api.md                      # 核心层 API
│   ├── plugins_api.md                   # 内置插件 API
│   ├── cli.md                           # CLI 用法
│   ├── development.md                   # 运行与开发
│   └── superpowers/specs/
│       └── 2026-11-14-audio-analyzer-platform-design.md
├── .github/
│   ├── workflows/ci.yml                 # 质量门禁
│   ├── workflows/conventional-commits.yml
│   ├── ISSUE_TEMPLATE/
│   └── dependabot.yml
├── .pre-commit-config.yaml              # 本地钩子
├── pyproject.toml                       # 构建、依赖、ruff / mypy / pytest 配置
├── uv.lock                              # 依赖锁定
├── README.md
├── CONTEXT.md
├── CONTRIBUTING.md
├── CHANGELOG.md
├── SECURITY.md
├── LICENSE
├── test_audio.wav                       # 合成测试 fixture
└── _test_meta.wav                       # 合成测试 fixture
```

配置加载器只接受 `audio / decode / preprocess / plugins / cache / router` 目标 schema。

## 3. 模块职责

### 3.1 包入口 `audio_analyzer/__init__.py`

- 只再导出契约层公共 API 与 `__version__`，不含业务逻辑。
- `__version__ = "0.1.0"`，必须与 `pyproject.toml` 的 `[project].version` 一致；该一致性由 [`test_contract_boundaries.py`](../tests/integration/test_contract_boundaries.py) 强制。
- `__all__` 共 20 个名称（含 `__version__`）。

### 3.2 契约层模块

| 模块 | 关键内容 | 职责 |
|---|---|---|
| [`contracts/models.py`](../src/audio_analyzer/contracts/models.py) | `JsonScalar`、`JsonValue`、`FeatureStatus`、`SCHEMA_VERSION`、`_validate_json_value`、`DecodeLimits`、`AudioSegment`、`AnalysisContext`、`FeatureResult`、`AnalysisResult` | 定义跨层共享的冻结数据模型，并在构造时执行不变量校验 |
| [`contracts/protocols.py`](../src/audio_analyzer/contracts/protocols.py) | `Codec`、`FeatureExtractor`、`Reporter`、`BatchReporter` | 定义三类插件的结构化接口；`BatchReporter` 在 `Reporter` 之上增加 `render_many`；均为 `runtime_checkable` 的 `typing.Protocol` |
| [`contracts/metadata.py`](../src/audio_analyzer/contracts/metadata.py) | `CONTRACT_VERSION`、`PluginMeta` | 插件能力声明、版本信息与契约主版本校验 |
| [`contracts/errors.py`](../src/audio_analyzer/contracts/errors.py) | `AudioAnalyzerError`、`DecodeError`、`ConfigError`、`PluginError`、`ContractVersionError` | 定义框架可识别的异常层次；插件无需 import `core` 即可抛出 |
| [`contracts/__init__.py`](../src/audio_analyzer/contracts/__init__.py) | 再导出上述公共 API | 契约层唯一公共入口 |

设计约束：

- 契约层**只允许导入 Python 标准库**。`models.py` 额外允许同层 `metadata`。
- 所有模型均为 `@dataclass(frozen=True, slots=True)`，禁止在插件之间共享可变状态。
- 不使用 Pydantic 定义契约模型（D-5）；Pydantic 规划用于配置加载与 CLI 校验。
- `FeatureResult.value` 仅允许 JSON 可序列化类型且不得为 `NaN` / `Inf`，这是缓存禁用 pickle 的前提（D-10）。

### 3.3 核心层模块

| 模块 | 关键内容 | 职责 |
|---|---|---|
| [`core/registry.py`](../src/audio_analyzer/core/registry.py) | `PluginRegistry`、`PluginRecord`、`PluginKind`、`PluginSource`、`PluginFactory`、`PluginParams` | 插件注册、能力唯一性校验、依赖 DAG 排序、加载期冻结、`discover(source)`、可配置插件工厂类型 |
| [`core/orchestrator.py`](../src/audio_analyzer/core/orchestrator.py) | `AnalysisOrchestrator`、`OrchestratorSettings` | 依赖分层、线程池并行、缓存查询、超时降级、结果聚合；设置超时后切换到进程隔离 |
| [`core/isolation.py`](../src/audio_analyzer/core/isolation.py) | `run_isolated_level`、`IsolatedLevelResult` | `spawn` 子进程执行一层插件、流式回传结果、超时 `terminate()` / `kill()` |
| [`core/cache.py`](../src/audio_analyzer/core/cache.py) | `FeatureCache`、`CacheStats`、`build_cache_key` | 特征级内容寻址缓存、JSON schema 校验、原子写、TTL |
| [`core/result_cache.py`](../src/audio_analyzer/core/result_cache.py) | `AnalysisResultCache`、`ResultCacheStats`、`build_result_cache_key` | 结果级缓存：源哈希 + profile + 参数 + 插件版本 + 解码上限 + 版本号构造键，命中跳过解码 / 预处理 |
| [`core/compute.py`](../src/audio_analyzer/core/compute.py) | `PreprocessSettings`、`preprocess`、`build_context` | mono / resample / normalize，一次性构造只读 `AnalysisContext` |
| [`core/errors.py`](../src/audio_analyzer/core/errors.py) | `ErrorLevel`、`classify_exception`、`degraded_result`、`truncate_error_message`、`warning_message` | 三级错误分类、降级结果与 200 字符截断 |
| [`core/__init__.py`](../src/audio_analyzer/core/__init__.py) | 再导出上述公共 API | 核心层唯一公共入口 |

核心层约束：

- 只依赖 `contracts` 与标准库；**唯一例外**是 `core/compute.py` 导入 NumPy / SciPy。设计规格 §4.2 要求该模块提供 NumPy 共享上下文，§4.3 又限制 `core` 只用标准库，两处存在冲突；当前按 §4.2 执行并在代码与架构文档中显式登记。`core/__init__.py` 对 `compute` 采用惰性导出，仅导入核心层不会加载 NumPy / SciPy。
- 注册表加载期冻结，运行期只读。
- 编排器只通过 `Protocol` 使用插件，不 import 具体插件模块。
- 依赖 DAG 目前只保证执行顺序，不向上游传递特征结果。

### 3.4 插件层模块

| 模块 | 关键内容 | 职责 |
|---|---|---|
| [`plugins/__init__.py`](../src/audio_analyzer/plugins/__init__.py) | `builtin_plugins`、`BuiltinPlugin` | 内置插件发现源；每次返回新实例 |
| [`plugins/codecs/soundfile.py`](../src/audio_analyzer/plugins/codecs/soundfile.py) | `SoundFileCodec`、`SOUNDFILE_SUFFIXES` | FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC 解码、大小 / 时长 / 帧数一致性校验、`source_hash` |
| [`plugins/codecs/avcodec.py`](../src/audio_analyzer/plugins/codecs/avcodec.py) | `AvCodec`、`AV_SUFFIXES` | M4A / M4B / MP4 / AAC / MOV 解码；PyAV 流式读取、采样格式归一化、解码中持续校验上限 |
| [`plugins/codecs/wav.py`](../src/audio_analyzer/plugins/codecs/wav.py) | `WavCodec`、`SUPPORTED_SUFFIXES` | 复用通用 soundfile 实现的 WAV 解码器 |
| [`plugins/features/basic.py`](../src/audio_analyzer/plugins/features/basic.py) | 8 个特征提取器 | RMS / Peak / ZCR / Crest Factor 与 4 个基础频谱特征；共享 `_SpectralExtractor`，视图分帧 + 分块 FFT 聚合；按需缓存帧级分组 |
| [`plugins/features/spectral_advanced.py`](../src/audio_analyzer/plugins/features/spectral_advanced.py) | 13 个扩展特征提取器 | 9 个帧级标量（entropy / slope / decrease / crest / skewness / kurtosis / irregularity / brightness / flux）、7 带 contrast、13 维 MFCC、12 维 chroma、10 带 octave levels |
| [`plugins/features/loudness.py`](../src/audio_analyzer/plugins/features/loudness.py) | `LoudnessExtractor` | ITU-R BS.1770-4 LUFS / LRA / True Peak / DC / Crest |
| [`plugins/features/rhythm.py`](../src/audio_analyzer/plugins/features/rhythm.py) | `RhythmExtractor` | 谱通量、起音率、自相关 BPM、节拍稳定性 |
| [`plugins/features/tonality.py`](../src/audio_analyzer/plugins/features/tonality.py) | `TonalityExtractor` | Krumhansl 调性、ACF 基频、浊音比例、谐波性 |
| [`plugins/features/quality.py`](../src/audio_analyzer/plugins/features/quality.py) | `QualityExtractor` | 时域 / 谱平坦度 SNR、噪声底、削波、静音比例 |
| [`plugins/features/stereo.py`](../src/audio_analyzer/plugins/features/stereo.py) | `StereoExtractor` | 立体声宽度、相位相关、Mid/Side、声道平衡 |
| [`plugins/reporters/json_reporter.py`](../src/audio_analyzer/plugins/reporters/json_reporter.py) | `JsonReporter` | 缩进 JSON 渲染 |
| [`plugins/reporters/markdown_reporter.py`](../src/audio_analyzer/plugins/reporters/markdown_reporter.py) | `MarkdownReporter` | Markdown 表格与 warnings 渲染 |
| [`plugins/reporters/ndjson_reporter.py`](../src/audio_analyzer/plugins/reporters/ndjson_reporter.py) | `NdjsonReporter` | 单行紧凑 JSON 与流式批量输出 |
| [`plugins/reporters/csv_reporter.py`](../src/audio_analyzer/plugins/reporters/csv_reporter.py) | `CsvReporter` | RFC 4180 矩形表，向量以 JSON 文本写入 |
| [`plugins/reporters/html_reporter.py`](../src/audio_analyzer/plugins/reporters/html_reporter.py) | `HtmlReporter` | 自包含 HTML 报告，统一转义 |

插件层约束：

- 只依赖 `contracts` 与自身计算库（NumPy / SciPy / soundfile / PyAV），不 import `core` 或 `adapters`。
- 内置插件名、能力名唯一；全部声明 `contract_version=CONTRACT_VERSION`。
- `WavCodec` 只支持 `.wav`，`SoundFileCodec` 支持 FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC，`AvCodec` 支持 M4A / M4B / MP4 / AAC / MOV；特征为 21 个频谱 / 时域项 + 5 个感知维度；报告器为 JSON / Markdown / NDJSON / CSV / HTML。
- 插件构造参数由 `builtin_plugins(params)` 注入；未知插件名 / 参数名抛 `ConfigError`，参数进入插件诊断与缓存键。
- 插件不持有可变共享状态，`compute` 只读 `AnalysisContext`。

### 3.5 适配层与组合根

| 模块 | 关键内容 | 职责 |
|---|---|---|
| [`adapters/cli/main.py`](../src/audio_analyzer/adapters/cli/main.py) | `create_cli`、`AnalyzeOptions`、`_expand_paths`、`_run_paths`、`_AnalysisSession`、`_select_codec`、`_select_reporter`、`_render_results` | click 命令（`analyze` / `plugins` / `profiles`）、目录展开、批量输入、5 种输出格式、NDJSON 流式写盘、结果缓存、参数校验、profile 解析、退出码映射 |
| [`adapters/cli/config.py`](../src/audio_analyzer/adapters/cli/config.py) | `ProfileConfig`、`load_profile`、`DEFAULT_PROFILE` | Pydantic schema、`inherit` 继承、profile 白名单、安全路径 |
| [`adapters/cli/__init__.py`](../src/audio_analyzer/adapters/cli/__init__.py) | `AnalyzeOptions`、`create_cli` | 适配层公共入口 |
| [`composition.py`](../src/audio_analyzer/composition.py) | `cli`、`main` | 组合根：把 `builtin_plugins` 注入 CLI；console script 入口 |
| [`__main__.py`](../src/audio_analyzer/__main__.py) | `main` | `python -m audio_analyzer` 入口 |

适配层约束：

- `adapters` 只依赖 `contracts` 与 `core`，**不 import 具体插件模块**；编解码器与报告器都从注册表按协议 / 能力选择。
- 配置加载器位于 `adapters/cli/config.py`，使用 Pydantic 做 schema 校验，支持 `inherit` 单继承；profile 名称与继承路径都经过白名单校验。
- 只有组合根 `composition.py` 同时 import `adapters` 与 `plugins`，负责依赖注入。
- 输入级错误映射为退出码 2；未启用 `--fail-on-degraded` 时插件级降级返回 0，启用后返回 1；`KeyboardInterrupt` 返回 130，`MemoryError` 与未预期异常返回 1。
- 批量输入共享一次调用内的注册表、编排器、特征缓存与结果缓存；输入级错误按文件隔离，全部失败时不产生输出文件。
- 目录输入递归扫描，按编解码器 `supports` 能力过滤并去重；不支持的音频类后缀统一输出跳过 warning 与 summary；解码上限来自 profile 的 `decode` 段，可被 CLI 覆盖。
- `--jobs N` 开启文件级并发，结果按输入顺序聚合；插件级并行度仍由 `--max-workers` 控制。
- 输出形状由展开后的输入数量决定：单文件为单个 JSON 对象，多文件为 JSON 数组、`---` 分隔的 Markdown、逐行 NDJSON、矩形 CSV 或单份 HTML；`BatchReporter` 实现 `render_many` 负责批次级渲染。
- 结果缓存命中时跳过解码与预处理，并在 `timings` 中记录 `decode` / `preprocess` / `analysis` / `wall` 与 `result_cache_hit`。
- CLI 参数优先于 profile 默认值；profile 的 `plugins.params` 通过组合根注入的插件工厂生效。

### 3.6 测试模块

| 测试文件 | 覆盖内容 |
|---|---|
| [`tests/unit/contracts/test_models.py`](../tests/unit/contracts/test_models.py) | JSON 值校验、五个数据模型的正常路径、边界值与非法输入、冻结性 |
| [`tests/unit/contracts/test_metadata.py`](../tests/unit/contracts/test_metadata.py) | `PluginMeta` 名称 / 版本正则、契约版本不匹配、能力集合校验、自依赖拒绝 |
| [`tests/unit/contracts/test_errors.py`](../tests/unit/contracts/test_errors.py) | 异常继承关系、消息格式、可诊断字段 |
| [`tests/unit/contracts/test_protocols.py`](../tests/unit/contracts/test_protocols.py) | `runtime_checkable` 结构兼容性：完整实现通过、缺成员拒绝、无关对象拒绝 |
| [`tests/unit/core/test_registry.py`](../tests/unit/core/test_registry.py) | 注册、重复名称 / 能力、冻结、依赖排序、缺失依赖、环检测、`discover` |
| [`tests/unit/core/test_orchestrator.py`](../tests/unit/core/test_orchestrator.py) | 并行、缓存命中、降级、硬超时终止、隔离模式结果 / 异常 / 提前退出、系统 / 输入异常透传、错误返回类型 |
| [`tests/unit/core/test_cache.py`](../tests/unit/core/test_cache.py) | 特征缓存键、原子读写、TTL、损坏条目、I/O 失败 |
| [`tests/unit/core/test_result_cache.py`](../tests/unit/core/test_result_cache.py) | 结果缓存键确定性 / 敏感性、往返、损坏 / 版本 / TTL、清理 |
| [`tests/unit/core/test_result_cache_properties.py`](../tests/unit/core/test_result_cache_properties.py) | Hypothesis：缓存键顺序无关与任意 JSON 结果往返 |
| [`tests/unit/core/test_isolation.py`](../tests/unit/core/test_isolation.py) | 隔离消息协议、超时 / drain / 提前退出、启动失败清理、终止升级 |
| [`tests/unit/core/test_compute.py`](../tests/unit/core/test_compute.py) | mono / resample / normalize、带限重采样、非法参数、非有限样本、只读结果 |
| [`tests/unit/core/test_errors.py`](../tests/unit/core/test_errors.py) | 三级分类、截断、降级结果 |
| [`tests/unit/plugins/test_wav_codec.py`](../tests/unit/plugins/test_wav_codec.py) | WAV 解码、大小 / 时长限制、损坏文件、非有限样本、立体声 |
| [`tests/unit/plugins/test_soundfile_codec.py`](../tests/unit/plugins/test_soundfile_codec.py) | 10 种格式解码、大小 / 时长限制、帧数一致性、损坏 / 截断文件 |
| [`tests/unit/plugins/test_av_codec.py`](../tests/unit/plugins/test_av_codec.py) | 真实 AAC/M4A 编解码、平面 / 打包格式转换、s16/s32/s64/u8、参数突变、视频容器拒绝、大小 / 时长 / 字节上限 |
| [`tests/unit/plugins/test_features.py`](../tests/unit/plugins/test_features.py) | 8 个基础特征的正常、静音与边界路径 |
| [`tests/unit/plugins/test_spectral_advanced.py`](../tests/unit/plugins/test_spectral_advanced.py) | 13 个扩展特征的数值语义、共享分组、短信号 / 静音 / 混合信号与非法参数 |
| [`tests/unit/plugins/test_reporters.py`](../tests/unit/plugins/test_reporters.py) | 5 种报告器的 JSON / Markdown / NDJSON / CSV / HTML 渲染、转义、批量形状 |
| [`tests/unit/plugins/test_reporter_properties.py`](../tests/unit/plugins/test_reporter_properties.py) | Hypothesis：NDJSON 往返、CSV 矩形性、HTML 全量转义 |
| [`tests/unit/plugins/test_plugin_params.py`](../tests/unit/plugins/test_plugin_params.py) | `plugins.params` 注入、默认值、参数校验与未知键拒绝 |
| [`tests/unit/plugins/test_loudness.py`](../tests/unit/plugins/test_loudness.py) | LUFS / LRA / True Peak / 立体声双单声道 / 静音与动态范围 |
| [`tests/unit/plugins/test_rhythm.py`](../tests/unit/plugins/test_rhythm.py) | 120/90 BPM 节拍、稳态正弦、静音、短信号与参数校验 |
| [`tests/unit/plugins/test_tonality.py`](../tests/unit/plugins/test_tonality.py) | 440 Hz 基频、C 大调识别、静音、白噪声与参数校验 |
| [`tests/unit/plugins/test_quality.py`](../tests/unit/plugins/test_quality.py) | 时域 / 谱 SNR、噪声底、削波、静音与白噪声 |
| [`tests/unit/plugins/test_stereo.py`](../tests/unit/plugins/test_stereo.py) | 单声道、同相、反相、单边与不相关噪声、参数校验 |
| [`tests/unit/plugins/test_builtin_plugins.py`](../tests/unit/plugins/test_builtin_plugins.py) | 内置插件协议覆盖、名称 / 能力唯一性、注册表发现 |
| [`tests/integration/test_contract_boundaries.py`](../tests/integration/test_contract_boundaries.py) | 分层 import 白名单、契约层零第三方依赖、子进程导入验证、版本与契约常量对齐 |
| [`tests/integration/test_core_pipeline.py`](../tests/integration/test_core_pipeline.py) | 预处理 → 注册表 → 编排 → 缓存端到端流程 |
| [`tests/integration/test_builtin_pipeline.py`](../tests/integration/test_builtin_pipeline.py) | WAV 解码 → 编排 → JSON / Markdown 报告端到端流程 |
| [`tests/integration/test_cli.py`](../tests/integration/test_cli.py) | CLI 5 种输出格式、profile / 参数注入、两级缓存、目录扫描与跳过报告、批量输入与 summary、`--fail-on-degraded`、`plugins` / `profiles` 命令、文件级并发、解码上限、隔离执行、退出码与错误映射 |
| [`tests/unit/adapters/test_config.py`](../tests/unit/adapters/test_config.py) | Pydantic schema、inherit、白名单、路径安全、`plugins.params` 校验、未知 profile 拒绝 |
| [`tests/golden/test_golden_corpus.py`](../tests/golden/test_golden_corpus.py) | 22 首 FLAC、26 个特征（含向量与感知维度对象）的金标基线回归（`slow`，默认跳过） |

当前共 754 个测试（753 个默认执行，1 个金标 `slow` 用例默认跳过），覆盖率 96.33%（3628 statements，133 missed）。

### 3.7 配置档案 `configs/`

9 个 YAML 文件用于描述不同分析场景的参数组合，全部使用目标 schema 并由 CLI 加载。详见第 8 节。

### 3.8 工程治理文件

| 文件 | 作用 |
|---|---|
| [`pyproject.toml`](../pyproject.toml) | 构建后端、运行 / 可选 / 开发依赖、ruff、mypy、pytest、coverage 配置 |
| [`uv.lock`](../uv.lock) | 依赖锁定；`uv sync` 的唯一依赖真相 |
| [`.pre-commit-config.yaml`](../.pre-commit-config.yaml) | 本地 ruff / mypy / whitespace 钩子 |
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | 仓库卫生检查、依赖同步、ruff、mypy、pytest |
| [`.github/workflows/conventional-commits.yml`](../.github/workflows/conventional-commits.yml) | PR 标题的约定式提交校验 |
| [`CONTEXT.md`](../CONTEXT.md) | 领域术语与关键约束 |
| [`CONTRIBUTING.md`](../CONTRIBUTING.md) | 分支策略、提交规范、PR 流程、本地验证 |
| [`CHANGELOG.md`](../CHANGELOG.md) | 变更记录（Keep a Changelog 格式） |

## 4. 依赖关系

### 4.1 内部依赖图

```mermaid
flowchart LR
    K[contracts]
    C[core] --> K
    P[plugins] --> K
    A[adapters/cli] --> C
    A --> K
    R[composition 组合根] --> A
    R --> P
```

规则表（设计规格 4.3）：

| 层 | 允许 import | 禁止 import |
|---|---|---|
| `contracts` | 仅标准库 | 任何第三方包、项目其他层 |
| `core` | `contracts` + 标准库；`core/compute.py` 额外允许 NumPy / SciPy | `plugins`、`adapters` |
| `plugins` | `contracts` + 自身计算库 | `core` 内部实现、其他插件、`adapters` |
| `adapters` | `core` + `contracts` | `plugins` 具体模块（必须经注册表发现） |
| `composition`（根模块） | `adapters` + `plugins` | — |

> `core/compute.py` 的 NumPy / SciPy 例外来自设计规格 §4.2 与 §4.3 的冲突；当前实现只在该模块导入 NumPy / SciPy，其余 core 模块仍保持 `contracts` + 标准库。`composition.py` 是唯一同时认识适配器与插件具体实现的组合根。

### 4.2 依赖规则的强制方式

[`test_contract_boundaries.py`](../tests/integration/test_contract_boundaries.py) 使用标准库 `ast` 解析 `src/audio_analyzer` 下的全部 `.py` 文件：

1. `test_layer_import_whitelist`：按层校验 import 目标是否在允许集合内。
2. `test_contracts_import_only_stdlib`：契约层每个绝对导入的顶层模块必须属于 `sys.stdlib_module_names`。
3. `test_contracts_import_loads_no_third_party_modules`：在子进程中 `import audio_analyzer.contracts`，断言 `numpy`、`librosa`、`scipy`、`pydantic`、`click`、`yaml`、`soundfile`、`numba`、`matplotlib` 均未被加载。
4. `test_version_and_contract_constants`：校验 `__version__` 与 `pyproject.toml` 一致、`CONTRACT_VERSION == 1`、`SCHEMA_VERSION == 1`。

不引入 `import-linter` 等额外依赖。

### 4.3 第三方依赖

运行时依赖（`pyproject.toml` 的 `dependencies`）：

| 依赖 | 版本约束 | 规划用途 | 当前是否被 `src/` 使用 |
|---|---|---|---|
| `numpy` | `>=1.26,<3` | 数值数组与信号处理 | 是（`core/compute.py`、`plugins/features`） |
| `librosa` | `>=0.11,<0.12` | 音频特征与频谱分析 | 否 |
| `scipy` | `>=1.12,<2` | 信号处理、滤波、统计 | 是（`core/compute.py`、`plugins/features`） |
| `pydantic` | `>=2.0,<3` | 配置加载与 CLI 校验（D-5） | 是（`adapters/cli/config.py`） |
| `pydantic-settings` | `>=2.0,<3` | 配置来源管理 | 否 |
| `click` | `>=8.0,<9` | CLI 适配器 | 是（`adapters/cli`） |
| `pyyaml` | `>=6.0,<7` | 读取 `configs/*.yaml` | 是（`adapters/cli/config.py`） |
| `soundfile` | `>=0.12,<1` | 音频文件解码 | 是（`plugins/codecs`） |
| `av` | `>=13,<17` | MP4 / M4A / AAC 解码（PyAV 自带 FFmpeg） | 是（`plugins/codecs/avcodec.py`） |
| `psutil` | `>=5.9,<7` | 运行时资源信息 | 否 |
| `numba` | `>=0.61,<0.67` | `librosa` 的硬传递依赖，显式保留 | 否 |
| `llvmlite` | `>=0.44,<0.47` | `numba` 的传递依赖，显式保留 | 否 |
| `matplotlib` | `>=3.8,<4` | 报告图表 | 否 |

可选依赖：

| 组 | 依赖 | 说明 |
|---|---|---|
| `optional` | `praat-parselmouth`、`pyloudnorm`、`webrtcvad`、`pyarrow`、`mutagen`、`dtw-python`、`audioflux` | 规划中的高级特征 / 元数据能力 |
| `dev` | `pytest`、`pytest-cov`、`pytest-mock`、`pytest-xdist`、`ruff`、`mypy` | 测试与质量门禁 |

测试依赖：`tests/` 直接导入 `audio_analyzer.contracts`、`audio_analyzer.core`、`audio_analyzer.plugins`、`audio_analyzer.adapters.cli`、`audio_analyzer.composition`、`pytest`、`click`、`pydantic`、`numpy`、`soundfile`、`av` 与 Python 标准库；集成测试通过 `subprocess` 验证契约层的零第三方依赖。

> 当前 `src/` 运行时使用标准库、NumPy、SciPy、soundfile、PyAV、click、Pydantic 与 PyYAML。`librosa` 等依赖是为后续高级特征预置的，不代表已经实现对应功能。

## 5. 数据流

以下流程来自设计规格第 6 节。核心层、内置插件、CLI 与 profile 配置加载已实现第 1～7 步的文件与目录路径；第 1 步的输入路径白名单仍未实现：

1. **输入**（部分实现）：CLI 展开目录并按编解码器能力过滤，校验后缀；`WavCodec` / `SoundFileCodec` 按 profile 的 `decode` 上限校验大小与时长并计算 `source_hash`；profile 名称白名单与 `inherit` 安全路径已实现；文件路径白名单 / 符号链接逃逸防护尚未实现。
2. **解码**（已实现）：`WavCodec` / `SoundFileCodec` / `AvCodec.decode` → `AudioSegment`；校验采样率、声道数、时长、有限值与帧数一致性。支持 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV。
3. **预处理**（已实现）：`core/compute.py` 按声明参数执行 mono / resample / normalize，**仅一次**，产出只读 `AnalysisContext`。
4. **编排**（已实现）：`orchestrator` 依 `PluginMeta.requires` 构建 DAG；`registry` 做环检测与依赖缺失拒绝；查询内容寻址缓存。
5. **计算**（已实现）：无依赖的插件并行执行，上限由 `max_workers` 控制；设置 `router.timeout_s` 后整层在子进程中执行，超时即 `terminate()` / `kill()`，底层计算真正停止；单插件异常或超时 → 降级 `FeatureResult` 并写入 `warnings`，不中断整次分析。已内置 21 个频谱 / 时域特征与 5 个感知维度；高级频谱分组按 `AnalysisContext.feature_names` 只计算被请求组，多组（含自定义参数）共享一次帧遍历，4 个基础频谱特征共享聚合幅度谱。
6. **聚合**（已实现）：生成 `AnalysisResult`，含契约版本、各插件版本、`timings` 与 `warnings`。
7. **输出**（已实现）：5 种报告器渲染到 stdout 或 `--output` 文件；批量输入输出 JSON 数组、`---` 分隔的 Markdown、逐行 NDJSON、矩形 CSV 或单份 HTML；NDJSON 写文件时流式落盘并原子替换。

```mermaid
sequenceDiagram
    participant CLI as CLI 适配器
    participant Core as 核心层
    participant Codec as Codec 插件
    participant Ctx as 共享上下文
    participant FE as FeatureExtractor 插件
    participant Cache as 内容寻址缓存
    participant Reporter as Reporter 插件

    CLI->>Core: 分析请求（路径 + profile）
    Core->>Core: 路径校验 + source_hash
    Core->>Codec: decode(path, limits)
    Codec-->>Core: AudioSegment
    Core->>Ctx: 预处理一次，构造只读 AnalysisContext
    Core->>Cache: 查询 FeatureResult
    Cache-->>Core: 命中 / 未命中
    Core->>FE: compute(ctx)（线程池并行）
    FE-->>Core: FeatureResult
    Core->>Cache: 写入未命中结果
    Core-->>CLI: AnalysisResult
    CLI->>Reporter: render(result)
    Reporter-->>CLI: str
```

> 设置 `router.timeout_s` 时，`Core->>FE` 一步改为：父进程 `spawn` 子进程并传入只读上下文与插件实例；子进程内仍用线程池并行，每完成一个插件就通过管道回传结果；父进程到达时限后终止子进程。

### 5.1 性能设计

- **频谱摘要共享**：4 个频谱特征在同一 `AnalysisContext` 内共享一次分帧 / FFT / 幅度谱聚合；与 librosa 对 STFT 做低层缓存（cache level 20）的思路一致，但缓存生命周期严格限定为单次分析。
- **按请求分组**：编排器把本次实际启用的插件名注入 `AnalysisContext.feature_names`；高级频谱插件只构造被请求分组的累计器，单组不陪跑、多组共享一次帧遍历，自定义参数通过共享 plan 进入同一遍历。
- **有界内存**：帧通过 `sliding_window_view` 按 hop 切片，不复制整段音频；幅度谱按 1024 帧分块累加。
- **FFT 后端**：使用 `scipy.fft`（单线程在 1024×2048 块上比 `numpy.fft` 快约 25%），并以 `overwrite_x=True` 复用临时缓冲。
- **解码单次打开**：`SoundFileCodec` 用同一个 `SoundFile` 句柄完成元数据校验与读取，避免 `info` + `read` 两次解析容器。
- **文件级并发**：CLI `--jobs` 用线程池并行分析多个文件，结果顺序不变；峰值内存随并发数线性增长，默认 1。
- **编排层级**：并行层级直接由注册表的拓扑序推导，不再重复实现 DAG 缺失依赖 / 环校验。
- **缓存隔离**：缓存键包含 `pipeline_version`，预处理 / 特征算法变化时旧缓存自动失效。
- **惰性导入**：`core/__init__.py` 只在访问 `PreprocessSettings` / `build_context` / `preprocess` 时加载 `compute`，仅导入核心层不再触发 NumPy / SciPy。
- **硬超时隔离**：未设置超时时保持线程快路径；设置超时后按层启动子进程，超时强制终止。代价是每次分析多一次 `spawn` 与依赖导入（Windows 上含 SciPy 时实测约 1.4 秒），缓存命中时不启动子进程。

实测（Windows，9,081,072 样本 FLAC，目标 22050 Hz）：4 个基础频谱特征从 0.448s 降至 0.107s（约 4.17×）；单次解码打开策略约快 10%；完整 8 特征流水线约 0.55–0.64s（受机器负载影响）。

扩展特征基准（Windows，190 秒 / 96 kHz FLAC，重采样到 22050 Hz 后 4.19M 样本）：8 个基础特征 0.201s；21 个频谱 / 时域特征约 1.3–1.6s（受机器负载影响）。全量高级特征（9 个标量特征、contrast、MFCC 与 chroma）共享一次帧遍历，相比逐组遍历实测约 1.8×；只启用单个高级特征时仅计算所属分组，自定义向量参数同样进入共享遍历，不再回退。感知五维默认不在 `default` / `spectral` profile 中启用，`perceptual` / `full` profile 按需开启。感知维度对长音频按块流式处理：29 分钟 / 44.1 kHz 立体声 M4A 的五维分析约 73 秒（Windows，单 job），响度 / 音质 / 立体声的峰值内存与音频长度基本无关。

参考：
- [librosa caching](https://librosa.org/doc/0.10.2/cache.html)
- [SciPy ShortTimeFFT](https://docs.scipy.org/doc/scipy-1.15.2/reference/generated/scipy.signal.ShortTimeFFT.html)
- [NumPy sliding_window_view](https://numpy.org/doc/stable/reference/generated/numpy.lib.stride_tricks.sliding_window_view.html)

## 6. 错误处理模型

设计规格第 7 节定义三级处理：

| 级别 | 触发 | 行为 | CLI 退出码 |
|---|---|---|---|
| 输入级 | 文件缺失、编码不支持、路径越界、参数非法 | 结构化错误，终止分析 | 2 |
| 插件级 | 异常、超时、NaN / Inf、契约校验失败、不可序列化值 | 降级 `FeatureResult` + 强制 `warning`，继续其余特征 | 0 |
| 系统级 | `KeyboardInterrupt` / `MemoryError` / `SystemExit` | 透传，不吞 | 130 / 1 / 原样 |

当前契约层与核心层已提供该模型所需的主要能力：

- `AudioAnalyzerError` 及其子类用于输入级 / 插件级错误分类。
- `FeatureResult.status = "degraded"` 表示插件级降级。
- `AnalysisResult.warnings` 用于强制留痕。
- `core/errors.py` 提供 `ErrorLevel`、`classify_exception`、`degraded_result` 与 200 字符截断。
- 编排器已实现输入级 / 系统级异常透传与插件级降级；CLI 已实现退出码映射（2 / 0 / 130 / 1）。

## 7. 正确性不变量

以下约束是架构级要求，不是实现者自觉的约定（设计规格 §1.1、§7、§8）：

1. **内容寻址缓存**：缓存键 = `source_hash + 插件名 + 插件版本 + 契约版本 + 管线版本 + 参数摘要`；同一路径被原地覆写为不同内容后必须得到不同结果。
2. **失败必留痕**：任一插件异常或超时，其余特征仍产出，且 `warnings` 必须包含该插件。
3. **profile 名称白名单**：`^[A-Za-z0-9_-]{1,64}$`；拒绝 `..`、绝对路径越界、符号链接逃逸。
4. **错误信息截断**：对外错误信息截断至 200 字符，防泄漏 traceback、绝对路径与内部状态。
5. **禁用 pickle**：缓存使用 JSON + 显式 schema 校验，从根上消除反序列化 RCE 面。
6. **共享上下文输入只读**：`AnalysisContext` 的输入字段冻结，预处理只执行一次；`memo` 是按次分析共享的派生缓存，只能存放不可变结果并需线程安全访问；插件不得持有跨分析的可变共享状态。
7. **依赖单向**：契约层零第三方依赖；核心层不感知插件实现；插件不感知适配器。
8. **契约版本校验**：`PluginMeta.contract_version` 必须等于 `CONTRACT_VERSION`，否则拒绝注册。

已由代码或测试直接保障的不变量：

| 不变量 | 保障点 |
|---|---|
| 冻结数据模型 | 全部 `@dataclass(frozen=True, slots=True)`；测试断言 `FrozenInstanceError` |
| JSON 可序列化且无 NaN / Inf | `_validate_json_value`；`FeatureResult` / `AnalysisContext.params` 构造时校验 |
| 契约版本一致 | `PluginMeta.__post_init__` 抛 `ContractVersionError`；`AnalysisResult.__post_init__` 校验 |
| 分层依赖 | `test_layer_import_whitelist` |
| 契约层零第三方依赖 | `test_contracts_import_only_stdlib`、`test_contracts_import_loads_no_third_party_modules` |
| 版本对齐 | `test_version_and_contract_constants` |

## 8. 配置档案

### 8.1 Profile 一览

| Profile | 继承 | `plugins.enabled` | `preprocess.steps` | 缓存 | `router.max_workers` |
|---|---|---|---|---|---|
| `default` | — | 8 个基础与频谱特征 | `mono / resample / normalize` | 关闭 | 3 |
| `fast` | `default.yaml` | 8 个基础与频谱特征 | `mono / normalize` | 开启 | 3 |
| `accurate` | `default.yaml` | 8 个基础与频谱特征 | `mono / resample / normalize` | 开启 | 3 |
| `dev` | `default.yaml` | 8 个基础与频谱特征 | 继承 default | 开启，TTL 1 天 | 3 |
| `prod` | `default.yaml` | 8 个基础与频谱特征 | 继承 default | 开启，TTL 30 天 | 3 |
| `test` | `default.yaml` | 8 个基础与频谱特征 | 继承 default | 关闭 | 1 |
| `spectral` | `default.yaml` | 21 个频谱 / 时域特征 | 继承 default | 开启 | 3 |
| `perceptual` | `default.yaml` | 5 个感知维度 | 继承 default | 开启 | 3 |
| `full` | `default.yaml` | 26 个特征（21 频谱 / 时域 + 5 感知维度） | 继承 default | 开启 | 3 |

所有 profile 默认继承 `decode.max_bytes=536870912`（512 MiB）、`decode.max_duration_s=3600` 与 `decode.max_decoded_bytes=2147483648`（2 GiB 解码后 float64 样本）。

### 8.2 目标 schema

`configs/*.yaml` 已迁移到目标 schema：

```yaml
profile: default
description: "..."

audio:
  target_sr: 22050
  mono: true

decode:
  max_bytes: 536870912
  max_duration_s: 3600.0
  max_decoded_bytes: 2147483648

preprocess:
  steps: [mono, resample, normalize]

plugins:
  enabled: [rms, peak, zcr, crest_factor, spectral_centroid, rolloff, bandwidth, flatness]

cache:
  enabled: false
  directory: "~/.cache/audio-analyzer"
  ttl_seconds: 604800

router:
  max_workers: 3
  timeout_s: null
```

- `audio.mono` 当前必须为 `true`，因为内置特征按单声道序列计算。
- `plugins.enabled` 必须是唯一、非空的合法插件名列表。
- `cache.ttl_seconds` 与 `router.timeout_s` 允许 `null`，否则必须是正有限数。
- 未知字段会被 Pydantic `extra="forbid"` 拒绝，避免旧 schema 静默混入。

### 8.3 配置加载与 CLI 优先级

配置加载器位于 [`adapters/cli/config.py`](../src/audio_analyzer/adapters/cli/config.py)：

- 读取 `configs/<profile>.yaml`，使用 Pydantic 校验。
- 支持单继承 `inherit: default.yaml`，递归深合并；检测继承环。
- profile 名称与 `inherit` 文件名都经过白名单校验（`^[A-Za-z0-9_-]{1,64}$` 与 `*.yaml`）。
- 解析后的路径必须位于配置目录内，防止路径穿越与符号链接逃逸。

CLI 解析优先级：

1. 显式参数（如 `--target-sr`、`--no-normalize`、`--cache`）覆盖 profile。
2. `--plugin` 非空时覆盖 `plugins.enabled`。
3. 未提供 `--profile` 时使用内置 `DEFAULT_PROFILE`。
4. `--config-dir` 默认 `configs`；`--profile` 从该目录加载。
5. `target_sr` 仅在 profile 含 `resample` 步骤或显式传入 `--target-sr` 时生效。

## 9. 关键设计决策

| ID | 决策 | 影响 |
|---|---|---|
| D-1 | 采用可扩展平台 / 框架路线 | 四层架构、插件协议、注册表 |
| D-2 | 同仓库起步，契约层按可独立分发标准定义；暂不引入 `entry_points` | `discover(source)` 预留扩展点，首版只有内置源 |
| D-3 | 永久纯 CPU；不提供 GPU 计算后端或 profile | 不做多后端插件；项目仅保留 CPU 路径 |
| D-4 | `features.enabled` 改为 `plugins.enabled` | 配置 schema 已迁移 |
| D-5 | 契约层用标准库 dataclass + Protocol，不用 Pydantic | Pydantic 用于 profile 配置加载与 CLI 校验 |
| D-6 | 共享 `AnalysisContext` 只读，预处理只执行一次 | 所有特征插件共享同一上下文 |
| D-7 | 线程池并行；设置超时后按层进程隔离并强制终止；单插件失败降级并强制写 `warning` | 不中断整次分析；默认无超时保持线程快路径 |
| D-8 | 内容寻址缓存，只缓存 `FeatureResult` | 缓存键包含 `source_hash`，避免原地覆写误命中 |
| D-9 | 异常基类上移 `contracts/errors.py` | 插件无需 import `core` 即可抛框架异常 |
| D-10 | 缓存用 JSON + 显式 schema 校验，禁用 pickle | `FeatureResult.value` 必须是 JSON 值 |
| D-11 | 确定性验收用相对容差 `1e-9` | AC-1 不要求逐字段严格相等 |

## 10. 扩展点

### 10.1 新增特征提取器

目标流程（注册表与 CLI 已实现）：

1. 实现 `FeatureExtractor` 协议：`meta` 属性与 `compute(ctx) -> FeatureResult`。
2. 构造 `PluginMeta`：`name`、`version`、`contract_version=CONTRACT_VERSION`、`provides`，必要时 `requires`。
3. 在 `compute` 中只读 `ctx`，不修改共享状态，不创建线程池。
4. 插件实例必须可 pickle：启用 `router.timeout_s` 时插件会被传入隔离子进程；不可 pickle 的实例在分析前报 `ConfigError`。插件内也不得再创建子进程；调用方遵循 `if __name__ == "__main__":` 入口约定（`spawn` 要求）。
5. 返回值必须满足 `FeatureResult` 的全部校验：JSON 值、有限浮点、置信度 `[0, 1]`。
6. 在目标 profile 的 `plugins.enabled` 中声明插件名（schema 已迁移）。
7. 为正常路径、边界路径、异常路径补充测试。

### 10.2 新增编解码器

实现 `Codec`：

- `meta: PluginMeta`
- `supports(suffix: str) -> bool`：判断扩展名是否受支持。
- `decode(path: str, limits: DecodeLimits) -> AudioSegment`：执行解码并遵守输入上限；失败抛 `DecodeError`。

### 10.3 新增报告器

实现 `Reporter`：

- `meta: PluginMeta`
- `render(result: AnalysisResult) -> str`：把单个结果渲染为 JSON、Markdown、NDJSON、CSV 或 HTML 等文本格式。
- `BatchReporter.render_many(results: Sequence[AnalysisResult]) -> str`：批次级渲染（CSV 表头、HTML 文档、NDJSON 多行）；CLI 在批量输出时优先使用。

### 10.4 新增适配器

适配器只能依赖 `core` 与 `contracts`，不得 import 具体插件模块。CLI 通过组合根注入内置插件：

```toml
[project.scripts]
audio-analyzer = "audio_analyzer.composition:main"
```

`composition.py` 是唯一同时 import 适配器与插件实现的模块；CLI 适配器本身只认识 `contracts` 与 `core`。

## 11. 当前差距与风险

以下内容是对当前仓库的客观记录，不代表已经修复。G-12（线程超时无法强制终止）已在阶段 13 通过子进程隔离解决，不再列为差距：

| 编号 | 差距 / 风险 | 影响 | 设计规格对应 |
|---|---|---|---|
| G-1 | 适配层实现 CLI + profile（含批量、目录扫描、并发与输出文件）；插件层内置 15 格式 + 21 个频谱 / 时域特征 + 5 个感知维度 + 5 个报告器 | 特征与报告器覆盖仍可继续扩展 | §4.2、§12 |
| G-4 | profile 只覆盖内置插件与固定字段 | 新增格式 / 特征 / 输出格式时需同步扩展 schema | §5、§9 |
| G-5 | `AudioSegment` 不校验样本有限性（NaN / Inf） | `WavCodec` / `SoundFileCodec` 与 `core/compute.py` 在边界处校验；契约层不兜底 | §6、§7.2 |
| G-11 | `FeatureExtractor.compute(ctx)` 不接收上游特征结果 | 依赖 DAG 只保证顺序，不提供数据传递 | §5.2、§6 |
| G-14 | `core/compute.py` 导入 NumPy / SciPy，与设计规格 §4.3 字面规则冲突 | 依赖规则需 ADR 收敛；当前仅该模块例外 | §4.2、§4.3 |
| G-15 | 未实现 CQT / CENS / Tonnetz / HPCP 等高级音高特征、节拍网格对齐；未提供 PDF / Excel 报告 | 特征与输出能力仍有扩展空间 | §1.2、§12 |
| G-16 | profile schema 不包含输出格式、输出路径与批量参数 | 这些参数仅由 CLI 选项控制 | §9 |
| G-17 | 文件级并发按文件占用内存 | `--jobs` 提升吞吐，但峰值内存随并发数线性增长 | §1.2、§12 |

## 12. 版本与兼容性

| 常量 | 当前值 | 位置 | 语义 |
|---|---|---|---|
| `__version__` | `"0.1.0"` | `audio_analyzer/__init__.py` | 包版本，必须与 `pyproject.toml` 一致 |
| `CONTRACT_VERSION` | `1` | `contracts/metadata.py` | 契约主版本；插件注册时校验 |
| `SCHEMA_VERSION` | `1` | `contracts/models.py` | `AnalysisResult` 结构版本 |

兼容性规则：

- `CONTRACT_VERSION` 使用整数主版本。修改公开数据模型、协议成员或异常语义时，必须评估是否递增该版本。
- `PluginMeta.contract_version` 不等于 `CONTRACT_VERSION` 时，构造 `PluginMeta` 即抛 `ContractVersionError`。
- `AnalysisResult.contract_version` 不等于 `CONTRACT_VERSION` 时，构造 `AnalysisResult` 抛 `ValueError`（不是 `ContractVersionError`）。
- 包版本遵循 SemVer；pre-1.0 阶段公开 API 仍可能变更，但变更必须记录在 `CHANGELOG.md`。

## 13. 相关文档

- [文档入口](README.md)
- [契约层 API 参考](api_reference.md)
- [核心层 API 参考](core_api.md)
- [内置插件参考](plugins_api.md)
- [CLI 使用指南](cli.md)
- [开发与运行](development.md)
- [设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)
- [领域术语](../CONTEXT.md)
- [贡献指南](../CONTRIBUTING.md)
