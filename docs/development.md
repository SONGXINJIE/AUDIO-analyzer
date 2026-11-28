# 开发与运行指南

本文档说明 `audio-analyzer` 的环境要求、安装方式、可运行能力、测试与质量门禁、配置档案、Git 工作流与常见问题。

> 基线：`0.1.0`（Alpha，阶段 17）。契约层、核心层、内置插件层（15 种格式、21 个频谱 / 时域特征 + 5 个感知维度、5 种报告器）、CLI（批量 / 目录输入、文件级并发、多格式输出、两级缓存、插件参数化、硬超时隔离）、profile 配置加载器与 26 特征金标语料基线可运行；GPU 相关配置与依赖已全部移除。

## 1. 环境要求

| 项目 | 要求 |
|---|---|
| Python | `>=3.12,<3.13`（CI 使用 3.12） |
| 依赖管理 | `uv`；`uv.lock` 是唯一依赖真相 |
| 操作系统 | Windows / Linux / macOS；CI 运行于 `ubuntu-latest` |
| 推荐终端 | PowerShell 7+ / bash |

工具链版本以 `uv.lock` 与 CI 为准；本地已验证环境为 Python 3.12.0、pytest 8.x、ruff、mypy strict。

## 2. 安装

```powershell
git clone https://github.com/SONGXINJIE/AUDIO-analyzer.git
cd AUDIO-analyzer

# 安装运行时依赖
uv sync

# 安装开发依赖（pytest / ruff / mypy 等）
uv sync --extra dev

# 可选：安装高级可选依赖
uv sync --extra optional
```

说明：

- `uv.lock` 已锁定依赖；CI 使用 `uv sync --frozen --extra dev`，要求锁文件与 `pyproject.toml` 一致。
- 项目仅提供 CPU 路径，不含 GPU extra 或 GPU profile。
- M4A / MP4 / AAC / MOV 解码由 PyAV 提供；PyAV 轮子自带 FFmpeg，无需系统安装 `ffmpeg` 可执行文件。发布二进制时需遵守 FFmpeg 的 LGPL/GPL 条款。
- 不要提交 `.venv/`、缓存目录、音频素材或 `.env`。

## 3. 当前可运行能力

### 3.1 导入验证

```powershell
uv run python -c "import audio_analyzer as aa; print(aa.__version__, aa.CONTRACT_VERSION, aa.SCHEMA_VERSION)"
```

预期输出：

```text
0.1.0 1 1
```

### 3.2 运行契约层、核心层与插件层示例

[api_reference.md](api_reference.md) 第 10 节提供了一个只依赖契约层的最小特征提取器示例；[core_api.md](core_api.md) 第 8 节提供了一个注册插件、构建上下文、执行编排并使用缓存的端到端示例；[plugins_api.md](plugins_api.md) 第 6 节提供了一个从 WAV 解码到特征输出的完整流程。把代码保存为临时 `.py` 文件后运行：

```powershell
uv run python scratch_example.py
```

三个示例都不依赖 CLI，可在当前阶段直接执行。

### 3.3 CLI 使用与限制

首版 CLI 已可用，支持单文件 / 批量输入与输出文件：

```powershell
# 安装 console script 后
audio-analyzer analyze test_audio.wav --profile test --config-dir configs
audio-analyzer analyze a.wav b.flac c.mp3 --plugin rms --plugin peak
audio-analyzer analyze audio-corpus/ --plugin rms --plugin peak --jobs 4
audio-analyzer analyze test_audio.wav --max-duration 600 --output report.json

# 未安装 console script 时
uv run python -m audio_analyzer analyze test_audio.wav --profile test --config-dir configs
```

当前仍**不存在**的能力：

- 表格 / HTML 报告。
- M4A 等更多格式；当前支持 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC。

CLI 详细选项、退出码与示例见 [cli.md](cli.md)。

## 4. 测试

### 4.1 常用命令

```powershell
# 全量测试（含覆盖率门槛）
uv run pytest -q

# 跳过慢速测试
uv run pytest -q -m "not slow"

# 只跑某个目录
uv run pytest tests/unit -q
uv run pytest tests/integration -q

# 跳过覆盖率统计，加快反馈
uv run pytest -q --no-cov
```

Windows 下也可以直接使用虚拟环境解释器：

```powershell
.venv\Scripts\python.exe -m pytest -q
```

### 4.2 当前实测结果

在仓库根目录运行 `pytest`：

```text
753 passed, 1 skipped
TOTAL 3628 statements, 133 missed, 96.33% coverage
Required test coverage of 70% reached. Total coverage: 96.33%
```

测试分布：

| 目录 | 内容 |
|---|---|
| `tests/unit/contracts/test_models.py` | JSON 值校验、数据模型正常 / 边界 / 非法输入、冻结性 |
| `tests/unit/contracts/test_metadata.py` | 插件名称 / 版本正则、契约版本、能力集合 |
| `tests/unit/contracts/test_errors.py` | 异常继承、消息格式、诊断字段 |
| `tests/unit/contracts/test_protocols.py` | 协议结构兼容性 |
| `tests/unit/core/test_registry.py` | 注册、重复名称 / 能力、冻结、依赖排序、缺失依赖、环检测 |
| `tests/unit/core/test_orchestrator.py` | 并行、缓存、降级、硬超时终止、隔离模式异常 / 提前退出、异常透传、非法返回值 |
| `tests/unit/core/test_cache.py` | 特征缓存键、原子读写、TTL、损坏条目、I/O 失败 |
| `tests/unit/core/test_result_cache.py` | 结果缓存键、往返、损坏 / 版本 / TTL、清理 |
| `tests/unit/core/test_result_cache_properties.py` | Hypothesis：缓存键顺序无关、任意 JSON 结果往返 |
| `tests/unit/core/test_isolation.py` | 隔离消息协议、超时 / drain / 提前退出、启动失败清理、终止升级 |
| `tests/unit/core/test_compute.py` | mono / resample / normalize、带限重采样、非法参数、非有限样本、只读结果 |
| `tests/unit/core/test_errors.py` | 三级分类、截断、降级结果 |
| `tests/unit/plugins/test_wav_codec.py` | WAV 解码、大小 / 时长限制、损坏文件、非有限样本、立体声 |
| `tests/unit/plugins/test_soundfile_codec.py` | 10 种格式解码、大小 / 时长限制、帧数一致性、损坏 / 截断文件 |
| `tests/unit/plugins/test_av_codec.py` | 真实 AAC/M4A 编解码、采样格式转换、参数突变、视频容器拒绝、解码上限 |
| `tests/unit/plugins/test_features.py` | 8 个基础与频谱特征的正常、静音与边界路径 |
| `tests/unit/plugins/test_spectral_advanced.py` | 13 个扩展特征的数值语义、共享分组、短信号 / 静音 / 混合信号与非法参数 |
| `tests/unit/plugins/test_reporters.py` | 5 种报告器的渲染、转义、批量形状 |
| `tests/unit/plugins/test_reporter_properties.py` | Hypothesis：NDJSON 往返、CSV 矩形性、HTML 转义 |
| `tests/unit/plugins/test_plugin_params.py` | `plugins.params` 注入、默认值与非法参数 |
| `tests/unit/plugins/test_loudness.py` | LUFS / LRA / True Peak / 动态范围 |
| `tests/unit/plugins/test_rhythm.py` | BPM、节拍、起音率、稳态与静音 |
| `tests/unit/plugins/test_tonality.py` | 调性、基频、浊音比例、谐波性 |
| `tests/unit/plugins/test_quality.py` | SNR、噪声底、削波、静音 |
| `tests/unit/plugins/test_stereo.py` | 宽度、相位、Mid/Side、声道平衡 |
| `tests/unit/plugins/test_builtin_plugins.py` | 内置插件协议、名称 / 能力唯一性、注册表发现 |
| `tests/integration/test_contract_boundaries.py` | 分层依赖、零第三方依赖、版本对齐 |
| `tests/integration/test_core_pipeline.py` | 预处理 → 注册表 → 编排 → 缓存端到端流程 |
| `tests/integration/test_builtin_pipeline.py` | WAV 解码 → 编排 → JSON / Markdown 报告 |
| `tests/integration/test_cli.py` | CLI 5 种输出格式、profile / 参数注入、两级缓存、目录扫描与跳过报告、批量 summary、`--fail-on-degraded`、列表命令、文件级并发、解码上限、退出码与错误映射 |
| `tests/unit/adapters/test_config.py` | Pydantic schema、inherit、白名单、路径安全、`plugins.params`、未知 profile 拒绝 |
| `tests/golden/test_golden_corpus.py` | 22 首 FLAC、26 个特征（含向量与感知维度对象）的金标基线回归（`slow`，默认跳过） |

### 4.3 金标语料回归

[`tests/golden/test_golden_corpus.py`](../tests/golden/test_golden_corpus.py) 使用 `audio-test/` 的 22 首 FLAC 检测特征数值漂移。该用例标记为 `slow`，且默认跳过：

```powershell
$env:AUDIO_ANALYZER_GOLDEN="1"
uv run pytest tests/golden -q --no-cov
```

- 基线文件：[`tests/golden/golden_features.json`](../tests/golden/golden_features.json)，固定 `profile="golden"`、`target_sr=22050` 与全部 26 个特征（标量存 number，向量存 number 数组，感知维度存 JSON 对象）。
- 容差：相对误差 `1e-9`。
- 语料只读；测试不会写入或覆写 `audio-test/`。
- 重新生成基线：

```powershell
$env:AUDIO_ANALYZER_GOLDEN="1"; $env:AUDIO_ANALYZER_UPDATE_GOLDEN="1"
uv run pytest tests/golden -q --no-cov
```

- `--no-cov` 避免只跑金标子集时触发全量覆盖率门槛。

### 4.4 pytest 配置要点

来自 [`pyproject.toml`](../pyproject.toml)：

- `testpaths = ["tests"]`
- `python_files = ["test_*.py"]`，`python_classes = ["Test*"]`，`python_functions = ["test_*"]`
- `addopts` 默认启用 `--cov=src/audio_analyzer`、`--cov-report=term-missing`、`--cov-fail-under=70`
- `filterwarnings = ["error", "ignore::DeprecationWarning", "ignore::numpy.exceptions.ComplexWarning"]`
- 自定义 marker：`slow`、`integration`；`--strict-markers` 要求 marker 必须已注册

注意：

- `filterwarnings = ["error"]` 会把未豁免的 warning 升级为异常。新增依赖若在测试中发 warning，需要明确评估是否豁免，不要直接关闭该配置。
- `ComplexWarning` 的豁免是 R5-05 修复的一部分，用于避免 `librosa.stft` 的数值精度噪音中断 cache miss 路径。
- 覆盖率门槛为 70%，当前为 96.33%。不要通过降低门槛解决覆盖率失败。

## 5. Lint、格式化与类型检查

```powershell
# Lint
uv run ruff check .

# 格式化检查（不修改文件）
uv run ruff format --check .

# 自动格式化
uv run ruff format .

# 类型检查
uv run mypy src
```

Windows 直接调用：

```powershell
.venv\Scripts\ruff.exe check .
.venv\Scripts\ruff.exe format --check .
.venv\Scripts\python.exe -m mypy src
```

配置要点：

- ruff：`target-version = "py312"`，`line-length = 120`，启用的规则集见 `pyproject.toml` 的 `[tool.ruff.lint]`。
- mypy：`strict = true`，`python_version = "3.12"`，`mypy_path = "src"`。
- mypy 对第三方库（`librosa`、`soundfile`、`scipy` 等）设置 `ignore_missing_imports = true`。
- `pyproject.toml` 的 ruff 已不再排除 `scripts/`；mypy 只保留项目实际使用的第三方库 override。
- 不要用 `# type: ignore` 或 `Any` 绕过类型问题；项目规则要求修复类型本身。

## 6. Pre-commit

```powershell
uv pip install pre-commit
pre-commit install
pre-commit run --all-files
```

[`.pre-commit-config.yaml`](../.pre-commit-config.yaml) 中的钩子全部为 `local`，直接调用 `uv run`：

| 钩子 | 命令 |
|---|---|
| `ruff-check` | `uv run ruff check --force-exclude` |
| `ruff-format` | `uv run ruff format --check` |
| `mypy` | `uv run mypy src` |
| `whitespace` | `git diff --cached --check` |

pre-commit 只是本地便捷检查；权威门禁是 GitHub Actions 的 CI。

## 7. CI

### 7.1 质量门禁

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) 在 `push` / `pull_request` 到 `main` 时触发，运行于 `ubuntu-latest`：

1. **仓库卫生检查**
   - 禁止提交 `.flac`、`.mp3`、`.ogg`、`.m4a`。
   - 只允许根目录的 `test_audio.wav` 与 `_test_meta.wav` 两个 WAV fixture。
   - 禁止大于 5 MiB 的文件（排除 `.git` 与 `.venv`）。
2. `actions/setup-python@v5`，Python 3.12。
3. 安装 `uv`。
4. `uv sync --frozen --extra dev`。
5. `uv run ruff check .`
6. `uv run ruff format --check .`
7. `uv run mypy src`
8. `uv run pytest -q`（仅当 `tests/**/*.py` 存在时执行）。

### 7.2 PR 标题校验

[`.github/workflows/conventional-commits.yml`](../.github/workflows/conventional-commits.yml) 校验 PR 标题：

```text
^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9._/-]+\))?(!)?: [a-z].{0,71}$
```

即 `type(scope)!: subject`，subject 小写开头、最长 72 字符。

### 7.3 依赖更新

[`.github/dependabot.yml`](../.github/dependabot.yml) 每周一检查 pip 与 GitHub Actions 更新，PR 前缀分别为 `chore(deps)` 与 `ci(deps)`。

## 8. 配置档案

### 8.1 Profile 一览

| Profile | 继承 | 插件数 | 预处理步骤 | 缓存 | workers |
|---|---|---|---|---|---|
| `default` | — | 8 | `mono / resample / normalize` | 关闭 | 3 |
| `fast` | `default.yaml` | 8 | `mono / normalize` | 开启 | 3 |
| `accurate` | `default.yaml` | 8 | 继承 default | 开启 | 3 |
| `dev` | `default.yaml` | 8 | 继承 default | 开启，TTL 1 天 | 3 |
| `prod` | `default.yaml` | 8 | 继承 default | 开启，TTL 30 天 | 3 |
| `test` | `default.yaml` | 8 | 继承 default | 关闭 | 1 |
| `spectral` | `default.yaml` | 21 | 继承 default | 开启 | 3 |

所有 profile 默认继承 `decode.max_bytes=536870912`、`decode.max_duration_s=3600` 与 `decode.max_decoded_bytes=2147483648`；CLI 的 `--max-bytes` / `--max-duration` / `--max-decoded-bytes` 优先。

### 8.2 加载方式

```powershell
audio-analyzer analyze test_audio.wav --profile test --config-dir configs
```

- 配置加载器位于 `adapters/cli/config.py`，使用 Pydantic `extra="forbid"` 校验。
- 支持 `inherit: default.yaml` 单继承与递归深合并；检测继承环。
- profile 名称与 `inherit` 文件名经过白名单校验，解析路径必须位于配置目录内。
- 未提供 `--profile` 时使用内置 `DEFAULT_PROFILE`；CLI 显式参数覆盖 profile。
- `target_sr` 仅在 profile 含 `resample` 步骤或显式传入 `--target-sr` 时生效。

## 9. Git 工作流

遵循 GitHub Flow：

- `main` 是唯一长期分支，受保护，禁止直接推送。
- 从 `main` 切出短生命周期分支：`feat/<slug>`、`fix/<slug>`、`docs/<slug>`、`chore/<slug>`。
- 通过 Pull Request 合并，采用 **squash merge**；PR 标题即最终提交信息。
- 合并后删除源分支；不设 `develop` / `release` 长期分支。

提交格式：

```text
<type>(<scope>): <subject>

<body>

<footer>
```

- `type`：`feat`、`fix`、`docs`、`style`、`refactor`、`perf`、`test`、`build`、`ci`、`chore`、`revert`。
- `scope` 可选，建议使用层名或模块名：`contracts`、`core`、`plugins`、`cli`、`deps`、`ci`。
- `!` 表示破坏性变更（pre-1.0 阶段同样标注）。
- subject 使用祈使句、小写开头、不加句号，最长 72 字符。
- 示例：`feat(contracts): add FeatureExtractor protocol`。

提交前至少运行：

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q
```

## 10. 版本与变更记录

- 包版本为 `0.1.0`，`audio_analyzer.__version__` 必须与 `pyproject.toml` 的 `[project].version` 一致；集成测试会强制校验。
- 当前没有 Git tag；首个可用里程碑达成后才创建首个 tag。
- 所有变更记录在 [`CHANGELOG.md`](../CHANGELOG.md) 的 `Unreleased` 段，格式遵循 Keep a Changelog。
- `CONTRACT_VERSION` 与 `SCHEMA_VERSION` 当前均为 `1`；修改契约模型或结果结构时必须评估版本递增。
- pre-1.0 阶段公开 API 仍可能变更，但必须记录并说明迁移方式。

## 11. 常见问题

### Q1：`pytest` 在配置解析阶段报 “No files were found in testpaths”

这是历史问题：`tests/` 目录建立前，`testpaths = ["tests"]` 与 `filterwarnings = ["error"]` 组合会把 `PytestConfigWarning` 升级为异常。当前 `tests/` 已存在（754 个用例），不应再出现。

### Q2：`uv sync` 失败或锁文件不一致

CI 使用 `uv sync --frozen --extra dev`，要求 `uv.lock` 与 `pyproject.toml` 一致。修改依赖后：

```powershell
uv lock
uv sync --extra dev
```

提交 `pyproject.toml` 与 `uv.lock` 的同步变更。

### Q3：mypy 报第三方库缺少类型信息

`pyproject.toml` 已为常用第三方库配置 `ignore_missing_imports = true`。不要用 `# type: ignore` 或 `Any` 绕过；若新增第三方库，按现有 override 结构补充模块配置并说明理由。

### Q4：测试出现 `ComplexWarning`

该 warning 来自 `librosa.stft` 的数值精度噪音，已被 pytest 配置显式忽略。不要删除该豁免；若要调整，先阅读 `pyproject.toml` 中的 R5-05 注释。

### Q5：项目是否支持 GPU？

不支持。项目仅保留 CPU 路径，不包含 GPU extra、GPU profile 或 GPU 测试 marker。

### Q6：为什么 `audio-test/` 不在仓库里？

`audio-test/` 含商业版权音源，已被 `.gitignore` 排除，不得提交或分发。仓库只跟踪两个程序生成的合成 WAV fixture：`test_audio.wav`、`_test_meta.wav`。本地回归请使用自备合法音源。

### Q7：`.workbuddy/` 是什么？

内部工作记录目录，已被 `.gitignore` 排除，不随开源仓库公开。不要把它作为项目文档或运行依赖。

### Q8：运行时提示缺少 `audio_analyzer.adapters`

当前阶段提供 `audio_analyzer.contracts`、`audio_analyzer.core`、`audio_analyzer.plugins`、`audio_analyzer.adapters.cli` 与 `audio_analyzer.composition`；CLI 与 profile 配置加载器均已实现。

### Q9：支持哪些音频格式？

当前支持 WAV、FLAC、OGG Vorbis、MP3 与 AIFF/AIF。M4A 等格式需要新增 `Codec` 插件并在注册表中注册；当前没有对应实现。

### Q10：`audio-analyzer` 命令找不到怎么办？

确认已执行 `uv sync --extra dev` 安装 console script；也可以使用模块入口：

```powershell
uv run python -m audio_analyzer analyze test_audio.wav
```

## 12. 相关文档

- [文档入口](README.md)
- [项目架构](architecture.md)
- [契约层 API](api_reference.md)
- [核心层 API](core_api.md)
- [内置插件 API](plugins_api.md)
- [CLI 使用指南](cli.md)
- [设计规格](superpowers/specs/2026-11-14-audio-analyzer-platform-design.md)
- [领域术语](../CONTEXT.md)
- [贡献指南](../CONTRIBUTING.md)
