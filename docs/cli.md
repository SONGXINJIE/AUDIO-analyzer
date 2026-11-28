# CLI 使用指南

`audio-analyzer` CLI 提供 `analyze`、`plugins`、`profiles` 三个命令：解码受支持格式的音频、构建共享上下文、调用特征插件、可选使用特征级与结果级缓存，并输出 JSON / Markdown / NDJSON / CSV / HTML。`analyze` 支持一次分析一个或多个文件，并可通过 `--output` 写入文件；NDJSON 在写文件时流式落盘。

> CLI 支持 `--profile` 加载 `configs/*.yaml`；显式参数优先于 profile。未提供 `--profile` 时使用内置 `DEFAULT_PROFILE`。

## 1. 安装与入口

```powershell
uv sync --extra dev
```

安装后可使用控制台入口：

```powershell
audio-analyzer --help
audio-analyzer --version
```

未安装 console script 时，也可以使用模块入口：

```powershell
uv run python -m audio_analyzer --help
```

## 2. 基本用法

```text
audio-analyzer analyze PATH... [OPTIONS]
```

`PATH...` 至少包含一个文件或目录路径，按给定顺序分析。目录会递归扫描，并按已注册编解码器的 `supports` 能力过滤受支持的文件。

### 2.1 使用 profile

```powershell
audio-analyzer analyze test_audio.wav --profile test --config-dir configs
```

- `test` profile 禁用缓存并使用单 worker，适合确定性验证。
- `spectral` profile 启用全部 21 个频谱 / 时域特征（含 MFCC / chroma / contrast），适合离线全量分析。
- `perceptual` profile 启用 5 个感知维度：`loudness`、`rhythm`、`tonality`、`quality`、`stereo`。
- `full` profile 同时启用 26 个特征（21 个频谱 / 时域 + 5 个感知维度）。
- 未提供 `--profile` 时使用内置默认 profile。
- CLI 显式参数（`--target-sr`、`--no-normalize`、`--cache` 等）覆盖 profile。

### 2.2 输出 JSON

```powershell
audio-analyzer analyze test_audio.wav
```

- 单个输入：输出单个 JSON 对象，包含 `source`、`profile`、`contract_version`、`features`、`timings` 与 `warnings`。
- 多个输入：输出 JSON 数组，元素顺序与成功输入的顺序一致。

### 2.3 输出 Markdown

```powershell
audio-analyzer analyze test_audio.wav --format markdown
```

多个输入时，各文件的报告以 `---` 分隔。

### 2.4 输出 NDJSON / CSV / HTML

```powershell
# 每个结果一行紧凑 JSON，适合日志管道
audio-analyzer analyze a.wav b.flac --format ndjson

# 批量 CSV：首行为表头，向量特征以 JSON 文本写入单元格
audio-analyzer analyze audio-corpus/ --format csv --output report.csv

# 自包含 HTML 报告（无外部资源，自动转义文本）
audio-analyzer analyze audio-corpus/ --format html --output report.html
```

- NDJSON 写入 `--output` 时先写同目录临时文件，完成后原子替换目标文件；中途失败不会留下半个报告。
- NDJSON 的单文件输出为单行 JSON；批量输出为每结果一行，行间不插入空行。
- CSV 遵循 RFC 4180，使用 `\r\n` 行终止符；表格列由本批次出现的特征并集决定，缺失特征留空。
- HTML 报告包含每个文件的元信息、特征表与 warnings，文本内容统一转义。

### 2.5 批量分析

```powershell
audio-analyzer analyze a.wav b.flac c.mp3 --plugin rms --plugin peak
```

- 注册表、编排器与缓存在该次调用内复用；每个文件独立解码、预处理与分析。
- 允许混合格式，编解码器按每个文件的后缀选择。
- 目录输入递归扫描，按编解码器能力过滤；结果按路径排序，同一文件通过目录与显式路径重复给出时只分析一次。
- 显式文件即使后缀不受支持也会保留，以便返回明确的输入级错误。
- 输入级错误（文件缺失、损坏、后缀不支持等）按文件隔离：错误写入 stderr，其余文件继续分析；只要存在失败文件，最终退出码为 2。
- 输出形状由展开后的输入数量决定，而不是成功数量：批量输入即使只有部分文件成功，JSON 仍为数组。
- `--jobs N` 开启文件级并发，结果仍按输入顺序输出；每个任务内部继续使用 `--max-workers` 的插件并行度。
- 文件级并发会成倍增加线程数与峰值内存（约 `jobs × 单文件音频大小`），默认 `jobs=1` 最省资源。
- 插件选择在读取任何输入前统一校验，未知插件或非特征插件只报一次。
- 所有输入都失败时不产生标准输出；配合 `--output` 时也不会创建文件。
- 目录扫描会跳过不支持但属于音频类后缀的文件（如 `.wma`），并在 stderr 输出按后缀聚合的 warning；显式文件仍按输入级错误处理。
- 批量输入（或存在跳过文件）时，stderr 末尾输出一行 `summary:`，包含文件数、成功 / 失败 / 降级 / 结果缓存命中数与总耗时。
- `--fail-on-degraded` 在任一特征降级时返回退出码 1；输入级错误（退出码 2）优先。

```powershell
# 4 个文件并发分析，每个文件内部 2 个插件线程
audio-analyzer analyze audio-corpus/ --jobs 4 --max-workers 2 --output report.json
```

### 2.6 写入输出文件

```powershell
# 单文件报告写入文件
audio-analyzer analyze test_audio.wav --output report.json

# 批量报告写入文件（JSON 数组）
audio-analyzer analyze a.wav b.flac --output report.json
```

- 省略 `--output` 时写入 stdout。
- 输出文件使用 UTF-8，并以单个换行结尾。
- 父目录不存在或无写入权限时按输入级错误返回 2。
- 批量中部分文件失败时，成功结果仍会写入文件，退出码为 2。

### 2.7 调整解码上限

```powershell
# 限制单文件最大 64 MiB、最长 600 秒
audio-analyzer analyze test_audio.wav --max-bytes 67108864 --max-duration 600
```

- 默认值来自 profile 的 `decode` 段：512 MiB 文件、3600 秒、2 GiB 解码后 float64 样本。
- CLI 显式参数覆盖 profile。
- 超过上限的文件按输入级错误处理，退出码 2。

### 2.8 选择特征插件

```powershell
audio-analyzer analyze test_audio.wav --plugin rms --plugin peak
```

`--plugin` 可重复；不传时使用 profile 的 `plugins.enabled`。

### 2.9 调整预处理

```powershell
# 重采样到 8000 Hz
audio-analyzer analyze test_audio.wav --target-sr 8000

# 关闭峰值归一化
audio-analyzer analyze test_audio.wav --no-normalize
```

> 首版内置特征按单声道序列计算，CLI 始终执行 mono 下混；原始多声道布局未暴露为选项。重采样使用 scipy 多相滤波的带限实现。

### 2.10 使用缓存

```powershell
audio-analyzer analyze test_audio.wav --cache --cache-dir .cache/audio --cache-ttl 604800
```

缓存分两级，共享同一目录：

- 特征级缓存（`<cache-dir>/*.json`）：键由 `source_hash + 插件名 + 插件版本 + 契约版本 + 管线版本 + 参数摘要` 计算；只缓存 `status="ok"` 的 `FeatureResult`。
- 结果级缓存（`<cache-dir>/results/*.json`）：缓存完整 `AnalysisResult`；命中时连解码与预处理都跳过，`timings.result_cache_hit` 为 `1.0`，`decode` / `preprocess` / `analysis` 为 `0.0`。
- 结果级缓存键额外包含 profile、预处理参数、插件名与版本、解码上限、契约 / 管线 / schema 版本；任一变化都会产生新键。
- 缓存文件使用原子写入；损坏、过期或版本不匹配的条目视为未命中，不影响正常分析。

### 2.11 特征参数化

profile 的 `plugins.params` 可以把构造参数注入内置特征插件：

```yaml
plugins:
  enabled: [mfcc, chroma, spectral_contrast, rolloff, spectral_centroid]
  params:
    spectral:            # 全局频谱参数
      n_fft: 1024
      hop_length: 256
      brightness_cutoff_hz: 2000
    rolloff:
      roll_percent: 0.9
    spectral_contrast:
      bands: 4
      fmin_hz: 100
      quantile: 0.05
    mfcc:
      n_mels: 20
      n_mfcc: 5
      fmin_hz: 0
      fmax_hz: 8000
    chroma:
      fmin_hz: 100
      fmax_hz: 2000
      tuning_hz: 432
```

- `spectral` 是保留的全局参数组，作用于全部基于共享频谱摘要的特征。
- 其余键为插件名；未知插件名或未知参数名直接报错（退出码 2），避免拼写错误静默生效。
- 参数会扁平化为 `plugin.<name>.<key>` 写入分析参数，因此会改变特征缓存与结果缓存键。

### 2.12 查看插件与 profile

```powershell
# 列出内置插件的名称、类型、版本与能力
audio-analyzer plugins

# 列出 configs/ 下的 profile 名称与描述
audio-analyzer profiles --config-dir configs
```

`profiles` 遇到非法 profile 时会输出 `invalid` 行并返回退出码 2。

### 2.13 感知五维输出

```powershell
audio-analyzer analyze audio.wav --profile perceptual --config-dir configs
```

`loudness` / `rhythm` / `tonality` / `quality` / `stereo` 的 `value` 是 JSON 对象：

- `loudness`：`integrated_lufs`、`loudness_range_lu`、`true_peak_dbtp`、`sample_peak_dbfs`、`crest_factor_db`、`dc_offset`、`momentary_lufs_max`、`short_term_lufs_max`。
- `rhythm`：`tempo_bpm`、`beat_count`、`onset_count`、`onset_rate_per_s`、`onset_interval_median_s`、`onset_interval_cv`、`tempo_stability`、`pulse_clarity`。
- `tonality`：`key`、`key_confidence`、`f0_median_hz`、`f0_std_hz`、`voiced_ratio`、`harmonic_ratio`。
- `quality`：`snr_db`、`spectral_snr_db`、`noise_floor_dbfs`、`peak_dbfs`、`rms_dbfs`、`clipping_ratio`、`clipped_samples`、`silence_ratio`。
- `stereo`：`channels`、`stereo_width`、`phase_correlation`、`negative_correlation_ratio`、`mid_side_ratio_db`、`channel_balance_db`、`mid_rms_dbfs`、`side_rms_dbfs`。

`loudness` / `quality` / `stereo` 使用解码后的原始多声道样本；`rhythm` / `tonality` 使用预处理后的单声道样本。单声道输入时 `stereo` 返回 `confidence=0.0`，空间指标为 `null`。

## 3. 选项

| 选项 | 默认 | 说明 |
|---|---|---|
| `--format [json\|markdown\|ndjson\|csv\|html]` | `json` | 输出格式 |
| `--output PATH` | stdout | 把渲染结果写入文件；NDJSON 流式写入 |
| `--fail-on-degraded` | 关闭 | 任一特征降级时返回退出码 1 |
| `--max-bytes N` | profile（512 MiB） | 单文件解码字节上限 |
| `--max-duration SECONDS` | profile（3600） | 单文件解码时长上限 |
| `--max-decoded-bytes N` | profile（2 GiB） | 单文件解码后 float64 样本字节上限 |
| `--profile NAME` | 内置 default | `configs/<profile>.yaml` 中的 profile 名称 |
| `--config-dir PATH` | `configs` | profile 配置目录 |
| `--plugin NAME` | profile 列表 | 启用的特征插件名，可重复；覆盖 profile |
| `--target-sr N` | profile / 保持原采样率 | 目标采样率；显式传入时覆盖 profile |
| `--normalize / --no-normalize` | profile | 峰值归一化；显式传入时覆盖 profile |
| `--max-workers N` | profile（默认 3） | 同层插件并行线程上限 |
| `--jobs N` | `1` | 批量输入的文件级并发数；结果顺序不变 |
| `--timeout SECONDS` | profile | 单层插件硬超时；设置后启用子进程隔离，超时强制终止 |
| `--cache / --no-cache` | profile | 启用内容寻址缓存 |
| `--cache-dir PATH` | profile | 缓存目录 |
| `--cache-ttl SECONDS` | profile | 缓存 TTL |

解码上限默认 512 MiB / 3600 秒 / 2 GiB 解码后样本，可通过 profile 的 `decode` 段或 CLI 的 `--max-bytes` / `--max-duration` / `--max-decoded-bytes` 调整。

`--timeout` 未设置时插件在线程池内执行；设置后每层插件改由 `spawn` 子进程执行，到达时限即强制终止，因此超时任务不会继续占用 CPU / 内存。代价是每次分析多一次子进程启动与依赖导入（Windows 上含 SciPy 时实测约 1.4 秒）；缓存命中时不会启动子进程。隔离模式要求插件实例可 pickle，插件内也不能再创建子进程。

## 4. 退出码

| 退出码 | 场景 |
|---|---|
| `0` | 全部输入分析完成；未启用 `--fail-on-degraded` 时，插件级降级也会返回 0，并在 `warnings` 留痕 |
| `1` | `MemoryError`、其他未预期运行时错误，或启用 `--fail-on-degraded` 且至少一个特征降级 |
| `2` | 输入级错误：文件缺失、损坏、后缀不支持、非法参数、未知插件、输出写入失败；批量中至少一个文件失败 |
| `130` | `KeyboardInterrupt`（Ctrl+C） |

## 5. 架构说明

- CLI 位于 `audio_analyzer.adapters.cli`，只依赖 `contracts` 与 `core`。
- profile 加载位于 `adapters/cli/config.py`，使用 Pydantic + PyYAML，支持 `inherit` 与安全路径校验。
- 具体插件通过组合根 [`audio_analyzer.composition`](../src/audio_analyzer/composition.py) 注入，CLI 不 import `plugins`。
- 编解码器与报告器均从注册表按协议 / 能力选择，不硬编码具体类。
- 批量输入共享一次调用内的注册表、编排器与缓存；输入级错误逐文件捕获，系统级异常立即向上抛出。
- 文件级并发使用线程池，结果按输入顺序聚合；插件级并行度仍由 `--max-workers` 控制。
- 插件级异常由核心层降级为 `FeatureResult(status="degraded")`，CLI 仍返回 0。
- 输入级与系统级异常由 CLI 映射为退出码。

## 6. 当前限制

1. 支持 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV；M4A / MP4 / AAC / MOV 由 PyAV 解码。
2. 内置 26 个特征：21 个频谱 / 时域特征（RMS、Peak、ZCR、Crest Factor、Spectral Centroid / Rolloff / Bandwidth / Flatness、Entropy / Slope / Decrease / Crest / Skewness / Kurtosis / Irregularity / Brightness / Flux、Spectral Contrast、MFCC、Chroma、Octave Bands）与 5 个感知维度（响度动态、节奏节拍、音高调性、音质噪声、立体声空间）。
3. 内置 5 种输出格式：JSON、Markdown、NDJSON、CSV、HTML。
4. profile schema 已包含 `plugins.params`（含感知维度参数）；输出格式、批量、输出路径与文件级并发仍只由 CLI 选项控制。

## 7. 相关文档

- [项目架构](architecture.md)
- [核心层 API](core_api.md)
- [内置插件参考](plugins_api.md)
- [开发与运行](development.md)
