# audio-analyzer

纯 CPU、插件化的音频分析平台。采用四层架构（契约 / 核心 / 插件 / 适配器），特征提取器、编解码器与报告器可独立开发、独立测试、按需组合。

> **项目状态：Alpha / 阶段 17。** 当前仓库包含工程治理规范、设计规格、契约层、核心层、内置插件层（15 种格式、21 个频谱 / 时域特征 + 5 个感知维度、5 种报告器）、CLI（批量 / 目录输入、文件级并发、多格式输出、两级缓存、插件参数化、硬超时隔离）、profile 配置加载器与 26 特征金标语料基线；GPU 相关配置与依赖已全部移除。请勿在生产环境使用。

## 基本信息

| 项目 | 值 |
|---|---|
| 版本 | `0.1.0`（SemVer；pre-1.0，公开 API 可能变更） |
| Python | `>=3.12,<3.13` |
| 计算后端 | 仅 CPU；不提供 GPU / CUDA 路径 |
| 许可证 | MIT |
| 开发状态 | 3 - Alpha |

## 架构

| 层 | 职责 |
|---|---|
| `contracts` | 数据模型、协议、插件元数据、异常基类；零第三方依赖 |
| `core` | 注册表、DAG 编排、共享数值上下文、内容寻址缓存、错误映射 |
| `plugins` | 特征提取器、编解码器、报告器 |
| `adapters` | 首版仅 CLI |

依赖单向向下：基座不感知插件，插件不感知适配器。完整设计见 [设计规格](docs/superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)。

## 安装

```bash
git clone https://github.com/SONGXINJIE/AUDIO-analyzer.git
cd AUDIO-analyzer
uv sync --extra dev
```

依赖由 `uv.lock` 锁定，`uv` 版本与开发环境配置见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 当前可用能力

阶段 1 已交付契约层（冻结数据模型、插件协议、插件元数据、异常层次）；阶段 2 已交付核心层（插件注册表、依赖 DAG、线程池编排、内容寻址缓存、共享数值上下文、错误降级）；阶段 3 已交付内置插件层（WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC 解码、8 个基础与频谱特征、JSON / Markdown 报告器）；阶段 4 已交付首版 CLI；阶段 5 已交付 profile 配置加载器与 YAML 迁移；阶段 6 已移除全部 GPU 配置/依赖并加入 MP3；阶段 7 已支持批量输入、`--output` 输出文件与金标语料基线；阶段 8 已扩展 Crest Factor、Rolloff、Bandwidth、Flatness 特征；阶段 9 已支持目录扫描、可配置解码上限与带限重采样；阶段 10 已扩展 10 种格式、`--jobs` 文件级并发与分块频谱聚合；阶段 11 已让 4 个频谱特征共享一次频谱摘要；阶段 12 已切换 SciPy FFT 后端（实测约 4.17×）、引入缓存管线版本与解码后内存上限；阶段 13 已用子进程隔离实现硬超时，超时任务被强制终止；阶段 14 已扩展到 21 个特征（新增熵 / 斜率 / 下降 / 峰值因数 / 偏度 / 峰度 / 不规则度 / 亮度 / 通量 / 对比度 / MFCC / chroma / 倍频程带），并提供 `spectral` 全量 profile（阶段 16 起 MFCC / chroma 按参数独立缓存滤波器组）；阶段 15 已用 PyAV 补齐 M4A / M4B / MP4 / AAC / MOV 解码，内置格式达到 15 种；阶段 16 已交付结果级缓存与阶段耗时、`plugins.params` 特征参数化、NDJSON / CSV / HTML 报告器、批处理 summary / `--fail-on-degraded` / `plugins` / `profiles` 命令，以及 21 特征金标、Hypothesis 属性测试与 AvCodec / 隔离分支覆盖；阶段 17 已交付感知五维分析（响度动态 / 节奏节拍 / 音高调性 / 音质噪声 / 立体声空间），新增 `perceptual` 与 `full` profile，修复频谱特征使用原始采样率而非预处理后有效采样率的既有问题，并让高级频谱分组按本次请求只计算所需组、多组共享一次帧遍历（自定义参数同样共享）：

```bash
audio-analyzer analyze test_audio.wav --profile test --config-dir configs
audio-analyzer analyze a.wav b.flac c.mp3 --plugin rms --plugin peak
audio-analyzer analyze audio-corpus/ --jobs 4 --output report.json
audio-analyzer analyze test_audio.wav --profile spectral --config-dir configs --output report.json
audio-analyzer analyze audio-corpus/ --profile perceptual --config-dir configs --output perceptual.json
audio-analyzer analyze audio-corpus/ --profile full --config-dir configs --format html --output report.html
audio-analyzer analyze audio-corpus/ --format csv --output report.csv
audio-analyzer analyze audio-corpus/ --format ndjson --output report.ndjson
audio-analyzer plugins
audio-analyzer profiles --config-dir configs
```

未安装 console script 时可用 `uv run python -m audio_analyzer analyze ...`。质量门禁已可运行：`uv run pytest -q`（753 通过 + 1 个金标 `slow` 用例默认跳过，覆盖率 96.33%）。核心层 API 与可运行示例见 [docs/core_api.md](docs/core_api.md)，内置插件说明见 [docs/plugins_api.md](docs/plugins_api.md)，CLI 用法见 [docs/cli.md](docs/cli.md)。

## 开发

```bash
.venv/Scripts/ruff.exe check src
.venv/Scripts/python.exe -m mypy src
.venv/Scripts/python.exe -m pytest -q
```

质量门禁、提交约定与分支策略见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/README.md](docs/README.md) | 工程文档入口与文档地图 |
| [docs/architecture.md](docs/architecture.md) | 架构、模块职责、依赖关系与当前差距 |
| [docs/api_reference.md](docs/api_reference.md) | 契约层 API |
| [docs/core_api.md](docs/core_api.md) | 核心层 API |
| [docs/plugins_api.md](docs/plugins_api.md) | 内置插件 API |
| [docs/cli.md](docs/cli.md) | CLI 用法、选项与退出码 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 分支策略、约定式提交、PR 流程、本地验证 |
| [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | 社区行为准则 |
| [SECURITY.md](SECURITY.md) | 漏洞报告渠道与支持版本 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录 |
| [CONTEXT.md](CONTEXT.md) | 领域术语与关键约束 |
| [设计规格](docs/superpowers/specs/2026-11-14-audio-analyzer-platform-design.md) | 目标、非目标、验收标准与架构设计 |

## 测试数据

仓库根目录的 `test_audio.wav` 与 `_test_meta.wav` 是程序生成的合成信号，可自由使用。`audio-test/` 目录含商业版权音源，已被 `.gitignore` 排除，**不得提交或分发**；本地回归测试请使用自备的合法音源。

## 许可证

[MIT](LICENSE) — 详见 `LICENSE` 文件。
