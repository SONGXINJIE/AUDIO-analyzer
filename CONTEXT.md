# CONTEXT.md — audio-analyzer 领域上下文

> 本文件记录当前架构（v0.1.0）的领域术语与关键约束。术语或约束变更时同步更新。

## 术语表

### Contract（契约）

`contracts` 层定义的冻结数据模型、`typing.Protocol` 与插件元数据。零第三方依赖，是唯一允许被所有层引用的稳定接口。契约主版本由 `CONTRACT_VERSION` 标识，插件注册时校验一致性。

### Plugin（插件）

实现某个 `Protocol` 的可插拔单元，分三类：特征提取器（`FeatureExtractor`）、编解码器（`Codec`）、报告器（`Reporter`，批量场景可额外实现 `BatchReporter`）。首版内置于同仓库 `plugins/`，通过注册表按名发现，暂不独立分发。当前内置 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV 编解码器，21 个频谱 / 时域特征与 5 个感知维度（`loudness` 响度动态、`rhythm` 节奏节拍、`tonality` 音高调性、`quality` 音质噪声、`stereo` 立体声空间），与 JSON / Markdown / NDJSON / CSV / HTML 报告器。内置特征可通过 `plugins.params` 注入构造参数。

### Perceptual Dimension（感知维度）

面向实际听感与制作决策的高层特征，每个维度返回一个 JSON 对象而不是单一标量：`loudness` 使用 ITU-R BS.1770-4 / EBU R128 计算 LUFS、LRA 与 True Peak；`rhythm` 使用谱通量 + 自相关估计 BPM 与起音结构；`tonality` 使用 Krumhansl 调性轮廓与 ACF 基频；`quality` 估计 SNR、噪声底、削波与静音比例；`stereo` 计算宽度、相位相关、Mid/Side 与声道平衡。响度 / 音质 / 立体声使用解码后的原始多声道样本，节奏 / 调性使用预处理后的单声道样本。

### CLI Adapter（CLI 适配器）

`adapters/cli` 中的 click 命令。通过 `create_cli(plugin_source, plugin_factory=...)` 注入插件源与可配置插件工厂；组合根 `composition.py` 负责把内置插件注入，避免适配层直接 import `plugins`。CLI 提供 `analyze` / `plugins` / `profiles` 三个命令，支持 `--profile` 加载 `configs/<profile>.yaml`，显式参数优先于 profile；未提供 profile 时使用内置 `DEFAULT_PROFILE`。`analyze` 接受一个或多个文件 / 目录路径，目录递归扫描并按编解码器能力过滤；可用 `--output` 写入文件，`--format` 选择 JSON / Markdown / NDJSON / CSV / HTML，`--max-bytes` / `--max-duration` 覆盖 profile 的解码上限，`--jobs` 开启文件级并发，`--fail-on-degraded` 把特征降级映射为退出码 1。批量输入共享同一次调用内的注册表、编排器、特征缓存与结果缓存，输入级错误按文件隔离。

### Registry（注册表）

`core/registry.py` 中负责插件注册、能力校验与 `discover(source)` 的组件。加载期冻结，运行期只读；契约主版本不匹配的插件会被拒绝注册。

### AnalysisContext（分析上下文）

预处理（mono / resample / normalize）只执行一次后产出的只读对象，供所有特征插件共享。插件不得修改输入字段，也不得持有跨分析的可变共享状态。`memo` 是本次分析专用的派生结果缓存，用于共享不可变中间结果（例如频谱摘要），需线程安全访问。`feature_names` 由编排器注入本次实际启用的特征名，高级频谱插件据此只计算被请求的分组；直接构造时为空集合，插件回退为只计算自身分组，该字段不参与相等性比较与缓存键。

### Profile（配置档案）

`configs/*.yaml` 中的预设参数组合。目标 schema 使用 `plugins.enabled` 声明本次分析启用的插件名清单，`plugins.params` 为内置特征注入构造参数；配置加载器位于 `adapters/cli/config.py`，支持 `inherit` 单继承与 Pydantic 校验。

### Content-Addressed Cache（内容寻址缓存）

分两级：特征级缓存键 = `source_hash + 插件名 + 插件版本 + 契约版本 + 管线版本 + 参数摘要`，只缓存 `FeatureResult`；结果级缓存键额外包含 profile、预处理参数、插件名与版本、解码上限、契约 / 管线 / schema 版本，缓存完整 `AnalysisResult`，命中时跳过解码与预处理。两者均序列化为 JSON，禁用 pickle，采用原子写入。

## 关键约束

- **计算后端**：仅 CPU。不实现 GPU / CUDA / CuPy 路径，不编写自定义 Numba JIT 内核。
- **重采样**：带限多相滤波（`scipy.signal.resample_poly`），不使用线性插值。
- **输入上限**：`decode.max_bytes` / `decode.max_duration_s` / `decode.max_decoded_bytes` 由 profile 配置，CLI 可覆盖。
- **批量并发**：`--jobs` 为文件级线程并发，峰值内存随并发数线性增长；默认 1。
- **超时隔离**：未设置 `router.timeout_s` 时插件在线程池内执行；设置后每层插件在 `spawn` 子进程中执行，超时强制 `terminate()` / `kill()`。插件实例必须可 pickle，且插件内不得再创建子进程。
- **解码后端**：`soundfile` 负责 WAV / FLAC / OGG / MP3 / AIFF / CAF / W64 / AU / VOC；PyAV（自带 FFmpeg）负责 M4A / M4B / MP4 / AAC / MOV。PyAV 轮子按 LGPL/GPL 捆绑 FFmpeg。
- **依赖事实**：`librosa 0.11` 硬依赖 `numba>=0.51.0`，故 `numba` / `llvmlite` 作为传递依赖保留。
- **Python 版本**：`>=3.12,<3.13`。
- **正确性不变量**：内容寻址缓存、插件失败降级且必写 warning、profile 名称白名单、错误信息截断 200 字符、缓存禁用 pickle、共享上下文输入只读（`memo` 仅存不可变派生结果）。
- **开源合规**：`audio-test/` 中的商业版权音源不得提交或分发；`.workbuddy/` 为内部数据，不得公开。

## 参见

设计规格：`docs/superpowers/specs/2026-11-14-audio-analyzer-platform-design.md`
