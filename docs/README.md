# audio-analyzer 项目文档

本目录是 `audio-analyzer` 的工程文档入口。文档描述**当前代码仓库的真实状态**，并明确区分「已实现」与「规划中」两类内容；目标架构以[设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)为准。

> 文档基线：`0.1.0`（Alpha，阶段 17）。契约层、核心层、内置插件层（15 种格式、21 个频谱 / 时域特征 + 5 个感知维度、5 种报告器）、CLI（批量 / 目录输入、文件级并发、多格式输出、两级缓存、插件参数化、硬超时隔离）、profile 配置加载器与 26 特征金标语料基线已实现；GPU 相关配置与依赖已全部移除。

## 文档地图

| 文档 | 内容 | 适合读者 |
|---|---|---|
| [architecture.md](architecture.md) | 四层架构、目录结构、模块职责、依赖规则、目标数据流、配置档案、当前差距与风险 | 架构评审、二次开发、代码审查 |
| [api_reference.md](api_reference.md) | 契约层公开 API：数据模型、协议、插件元数据、异常、校验规则与可运行示例 | 插件开发者、库使用者 |
| [core_api.md](core_api.md) | 核心层公开 API：注册表、编排器、缓存、预处理、错误分类与可运行示例 | 核心层开发者、适配器开发者 |
| [plugins_api.md](plugins_api.md) | 内置插件：多格式编解码、21 个频谱 / 时域特征、5 个感知维度、5 种报告器、参数化与端到端示例 | 插件开发者、库使用者 |
| [cli.md](cli.md) | CLI 用法、选项、退出码、架构说明与当前限制 | CLI 使用者、适配器开发者 |
| [development.md](development.md) | 环境安装、运行方式、测试、Lint / 类型检查、CI、Git 工作流、排障 | 贡献者、CI 维护者 |
| [设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md) | 目标、非目标、验收标准（AC-1 ~ AC-6）、架构决策与实施顺序 | 项目负责人、架构评审 |
| [CONTEXT.md](../CONTEXT.md) | 领域术语与关键约束 | 所有人 |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | 分支策略、约定式提交、PR 流程 | 贡献者 |
| [CHANGELOG.md](../CHANGELOG.md) | 版本变更记录 | 所有人 |
| [SECURITY.md](../SECURITY.md) | 漏洞报告渠道与支持版本 | 安全研究者 |

## 项目速览

| 项目 | 值 |
|---|---|
| 包名 | `audio-analyzer` |
| 当前版本 | `0.1.0`（SemVer，pre-1.0） |
| Python | `>=3.12,<3.13` |
| 计算后端 | 仅 CPU；不实现 GPU / CUDA 计算路径 |
| 架构 | 契约层 / 核心层 / 插件层 / 适配层，依赖单向向下 |
| 契约版本 | `CONTRACT_VERSION = 1` |
| 结果结构版本 | `SCHEMA_VERSION = 1` |
| 测试 | 754 个用例（753 个默认执行 + 1 个金标 `slow` 用例），覆盖率 96.33%（3628 statements） |
| 许可证 | MIT |

## 当前能力边界

**已实现**

- `src/audio_analyzer/contracts/`：冻结数据模型、`runtime_checkable` 插件协议、插件元数据与契约版本校验、异常层次。
- `src/audio_analyzer/core/`：插件注册表与依赖 DAG、线程池编排、特征级与结果级缓存、共享数值上下文（含带限重采样）、错误分类与降级。
- `src/audio_analyzer/plugins/`：WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV 编解码器、21 个频谱 / 时域特征 + 5 个感知维度（`loudness` / `rhythm` / `tonality` / `quality` / `stereo`）、JSON / Markdown / NDJSON / CSV / HTML 报告器。
- `src/audio_analyzer/adapters/cli/`：`audio-analyzer analyze PATH...` 命令，支持单文件 / 批量 / 目录输入、`--jobs` 文件级并发、5 种输出格式、`--output` 输出文件、`--fail-on-degraded`、目录跳过报告与批量 summary、可配置解码上限、插件选择、采样率 / 归一化控制、两级缓存与退出码映射；另提供 `plugins` / `profiles` 查询命令。
- `src/audio_analyzer/adapters/cli/config.py`：Pydantic profile schema、`inherit` 继承、`plugins.params` 插件参数校验、profile 名称白名单与安全路径校验。
- `src/audio_analyzer/composition.py`：组合根，把内置插件注入 CLI，避免适配层 import 插件具体模块。
- `configs/*.yaml`：`audio / decode / preprocess / plugins / cache / router` 目标 schema，CLI 通过 `--profile` 加载。
- `src/audio_analyzer/__init__.py`：再导出契约层公共 API 与 `__version__`。
- `tests/`：契约层、核心层、插件层、配置加载器、CLI 单元 / 集成测试与金标语料回归。
- 工程质量门禁：ruff、mypy strict、pytest + coverage、pre-commit、GitHub Actions。

**未实现**

- 扩展特征：CQT / CENS / Tonnetz / HPCP、LUFS 之外的更多广播响度标准、节拍网格对齐等尚未实现。
- 报告格式：PDF / Excel 尚未实现；现有 JSON / Markdown / NDJSON / CSV / HTML 已可用。

## 快速开始

```powershell
# 1. 安装运行时与开发依赖（uv.lock 为唯一依赖真相）
uv sync --extra dev

# 2. 验证包可导入
uv run python -c "import audio_analyzer as aa; print(aa.__version__, aa.CONTRACT_VERSION, aa.SCHEMA_VERSION)"
# 预期输出：0.1.0 1 1

# 3. 运行测试与质量门禁
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src

# 4. 运行 CLI（安装 console script 后）
audio-analyzer analyze test_audio.wav --profile test --config-dir configs
audio-analyzer analyze test_audio.wav --plugin rms --plugin peak
```

更完整的运行说明见 [development.md](development.md)；核心层 API 与端到端示例见 [core_api.md](core_api.md)，内置插件说明见 [plugins_api.md](plugins_api.md)，CLI 用法见 [cli.md](cli.md)。

## 文档维护约定

1. 修改 `contracts` 公开 API（模型字段、协议成员、常量、异常）时，同步更新 [api_reference.md](api_reference.md) 与 `CHANGELOG.md`。
2. 修改 `core` 公开 API（注册表、编排器、缓存、预处理、错误分类）时，同步更新 [core_api.md](core_api.md) 与 `CHANGELOG.md`。
3. 修改内置插件（格式、特征、报告器）时，同步更新 [plugins_api.md](plugins_api.md) 与 `CHANGELOG.md`。
4. 修改 CLI 参数、退出码或组合根时，同步更新 [cli.md](cli.md) 与 `CHANGELOG.md`。
5. 修改分层边界、目录结构或依赖方向时，同步更新 [architecture.md](architecture.md)；涉及架构决策变更时先改设计规格。
6. 修改工具链、CI、依赖或运行命令时，同步更新 [development.md](development.md)。
7. 文档中的示例代码必须可运行；命令必须在仓库根目录可执行。
8. 不使用「省略」「参考实现」等占位描述；无法确认的内容明确标注为「规划中」或「待确认」。
