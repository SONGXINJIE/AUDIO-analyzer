# 内置插件参考

本文档描述 `audio_analyzer.plugins` 的内置插件：多格式编解码器、基础与频谱特征提取器、报告器。

> 基线：`audio-analyzer 0.1.0`，`CONTRACT_VERSION = 1`。插件层（21 个频谱 / 时域特征、5 个感知维度、5 个报告器）、可配置构造参数、CLI（批量 / 多格式输出）、profile 配置加载器与 26 特征金标语料基线已实现。

## 1. 插件总览

| 插件类 | 类型 | 插件名 | 能力 | 单位 |
|---|---|---|---|---|
| `WavCodec` | `Codec` | `wav_codec` | `codec.wav` | — |
| `SoundFileCodec` | `Codec` | `soundfile_codec` | `codec.soundfile` | — |
| `AvCodec` | `Codec` | `av_codec` | `codec.av` | — |
| `RmsExtractor` | `FeatureExtractor` | `rms` | `loudness.rms` | `amplitude` |
| `PeakExtractor` | `FeatureExtractor` | `peak` | `loudness.peak` | `amplitude` |
| `ZeroCrossingRateExtractor` | `FeatureExtractor` | `zcr` | `temporal.zero_crossing_rate` | `ratio` |
| `CrestFactorExtractor` | `FeatureExtractor` | `crest_factor` | `dynamics.crest_factor` | `ratio` |
| `SpectralCentroidExtractor` | `FeatureExtractor` | `spectral_centroid` | `spectral.centroid` | `Hz` |
| `SpectralRolloffExtractor` | `FeatureExtractor` | `rolloff` | `spectral.rolloff` | `Hz` |
| `SpectralBandwidthExtractor` | `FeatureExtractor` | `bandwidth` | `spectral.bandwidth` | `Hz` |
| `SpectralFlatnessExtractor` | `FeatureExtractor` | `flatness` | `spectral.flatness` | `ratio` |
| `SpectralEntropyExtractor` | `FeatureExtractor` | `spectral_entropy` | `spectral.entropy` | `ratio` |
| `SpectralSlopeExtractor` | `FeatureExtractor` | `spectral_slope` | `spectral.slope` | `1/Hz` |
| `SpectralDecreaseExtractor` | `FeatureExtractor` | `spectral_decrease` | `spectral.decrease` | `ratio` |
| `SpectralCrestExtractor` | `FeatureExtractor` | `spectral_crest` | `spectral.crest` | `ratio` |
| `SpectralSkewnessExtractor` | `FeatureExtractor` | `spectral_skewness` | `spectral.skewness` | `ratio` |
| `SpectralKurtosisExtractor` | `FeatureExtractor` | `spectral_kurtosis` | `spectral.kurtosis` | `ratio` |
| `SpectralIrregularityExtractor` | `FeatureExtractor` | `spectral_irregularity` | `spectral.irregularity` | `ratio` |
| `SpectralBrightnessExtractor` | `FeatureExtractor` | `spectral_brightness` | `spectral.brightness` | `ratio` |
| `SpectralFluxExtractor` | `FeatureExtractor` | `spectral_flux` | `spectral.flux` | `ratio` |
| `SpectralContrastExtractor` | `FeatureExtractor` | `spectral_contrast` | `spectral.contrast` | `dB` |
| `MfccExtractor` | `FeatureExtractor` | `mfcc` | `cepstral.mfcc` | `coefficient` |
| `ChromaExtractor` | `FeatureExtractor` | `chroma` | `pitch.chroma` | `ratio` |
| `OctaveBandExtractor` | `FeatureExtractor` | `octave_bands` | `spectral.octave_bands` | `dB` |
| `LoudnessExtractor` | `FeatureExtractor` | `loudness` | `perceptual.loudness` | `mixed` |
| `RhythmExtractor` | `FeatureExtractor` | `rhythm` | `rhythm.tempo` | `mixed` |
| `TonalityExtractor` | `FeatureExtractor` | `tonality` | `pitch.tonality` | `mixed` |
| `QualityExtractor` | `FeatureExtractor` | `quality` | `quality.noise` | `mixed` |
| `StereoExtractor` | `FeatureExtractor` | `stereo` | `spatial.stereo` | `mixed` |
| `JsonReporter` | `Reporter` | `json_reporter` | `reporter.json` | — |
| `MarkdownReporter` | `Reporter` | `markdown_reporter` | `reporter.markdown` | — |
| `NdjsonReporter` | `BatchReporter` | `ndjson_reporter` | `reporter.ndjson` | — |
| `CsvReporter` | `BatchReporter` | `csv_reporter` | `reporter.csv` | — |
| `HtmlReporter` | `BatchReporter` | `html_reporter` | `reporter.html` | — |

全部插件版本为 `1.0.0`，契约版本为 `CONTRACT_VERSION`，插件之间不共享可变状态。

## 2. 发现源

```python
from audio_analyzer.plugins import builtin_plugins

plugins = builtin_plugins()
```

`builtin_plugins()` 返回 34 个新插件实例（3 个编解码器、26 个特征、5 个报告器），可直接作为核心层注册表的发现源：

```python
from audio_analyzer.core import PluginRegistry

registry = PluginRegistry()
registry.discover(builtin_plugins)
assert registry.is_frozen
```

可配置构造参数通过关键字传入；未知插件名或参数名抛 `ConfigError`：

```python
plugins = builtin_plugins(
    {
        "spectral": {"n_fft": 1024, "hop_length": 256, "brightness_cutoff_hz": 2000},
        "rolloff": {"roll_percent": 0.9},
        "spectral_contrast": {"bands": 4, "fmin_hz": 100, "quantile": 0.05},
        "mfcc": {"n_mels": 20, "n_mfcc": 5, "fmin_hz": 0, "fmax_hz": 8000},
        "chroma": {"fmin_hz": 100, "fmax_hz": 2000, "tuning_hz": 432},
    }
)
```

## 3. 编解码器

```python
class SoundFileCodec:
    @property
    def meta(self) -> PluginMeta: ...
    def supports(self, suffix: str) -> bool: ...
    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment: ...

class WavCodec(SoundFileCodec): ...

class AvCodec:
    @property
    def meta(self) -> PluginMeta: ...
    def supports(self, suffix: str) -> bool: ...
    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment: ...
```

`SoundFileCodec` 是基于 `soundfile` 的通用实现；`WavCodec` 继承它并把支持后缀收窄为 `.wav`；`AvCodec` 使用 PyAV（内置 FFmpeg 解码器）处理 MP4 / M4A / AAC 容器。

### 3.1 支持格式

| 编解码器 | 插件名 | 支持后缀 |
|---|---|---|
| `WavCodec` | `wav_codec` | `.wav` |
| `SoundFileCodec` | `soundfile_codec` | `.flac`、`.ogg`、`.oga`、`.opus`、`.mp3`、`.aiff`、`.aif`、`.caf`、`.w64`、`.au`、`.snd`、`.voc` |
| `AvCodec` | `av_codec` | `.m4a`、`.m4b`、`.mp4`、`.aac`、`.mov` |

后缀大小写不敏感。其他后缀返回 `supports=False`；直接调用 `decode` 时抛 `DecodeError`。

### 3.2 解码流程

1. 校验后缀。
2. 读取文件字节；失败抛 `DecodeError`。
3. 校验 `len(raw) <= limits.max_bytes`。
4. 计算 `source_hash = "sha256:" + sha256(raw)`。
5. 通过 `soundfile.info` 校验帧数、采样率、声道数与时长上限。
6. 通过 `soundfile.read` 解码为 `float64`，声道按交错序列展平。
7. 校验样本全部有限，且实际读取帧数与容器声明一致（截断文件会被拒绝）。
8. 返回只读样本数组与 `AudioSegment`。

### 3.3 错误条件

| 条件 | 异常 |
|---|---|
| 文件缺失 / 不可读 / 是目录 | `DecodeError` |
| 后缀不在编解码器支持列表 | `DecodeError` |
| 文件字节数超过 `max_bytes` | `DecodeError` |
| 文件损坏或不是合法音频 | `DecodeError` |
| 帧数、采样率或声道数非法 | `DecodeError` |
| 实际读取帧数与容器声明不一致（截断文件） | `DecodeError` |
| 时长超过 `max_duration_s` | `DecodeError` |
| 解码后 float64 样本超过 `max_decoded_bytes` | `DecodeError` |
| 样本含 NaN / Inf | `DecodeError` |
| PyAV 无法打开容器 / 解码音频流 | `DecodeError` |
| 容器没有音频流 | `DecodeError` |

`AvCodec` 把 PyAV / FFmpeg 的底层异常统一转换为 `DecodeError`，因此 CLI 仍按输入级错误返回退出码 2，不会泄漏 traceback。

### 3.4 示例

```python
from audio_analyzer.contracts import DecodeLimits
from audio_analyzer.plugins.codecs import SoundFileCodec, WavCodec

segment = WavCodec().decode(
    "test_audio.wav",
    DecodeLimits(max_bytes=10 * 1024 * 1024, max_duration_s=10.0),
)
flac_segment = SoundFileCodec().decode(
    "track.flac",
    DecodeLimits(max_bytes=10 * 1024 * 1024, max_duration_s=10.0),
)
av_segment = AvCodec().decode(
    "track.m4a",
    DecodeLimits(max_bytes=10 * 1024 * 1024, max_duration_s=10.0),
)
print(segment.sample_rate, flac_segment.channels, av_segment.duration_s)
```

### 3.5 `AvCodec`

- 只解码第一条音频流；MP4 中的视频 / 字幕流被忽略。
- 文件内容通过同一文件句柄分块计算 SHA-256，不把整个容器读入内存。
- 支持平面 / 打包的 float、double、s16、s32、s64、u8 采样格式，统一转换为交错 float64。
- 容器声明时长与实际解码时长可能因 AAC 编码器延迟 / 填充略有差异；`max_duration_s` 与 `max_decoded_bytes` 在解码过程中按实际样本持续校验。
- 依赖 PyAV 轮子自带的 FFmpeg，无需系统安装 `ffmpeg` 可执行文件。PyAV 为 BSD-3-Clause；其轮子捆绑的 FFmpeg 按 LGPL/GPL 分发，发布二进制时需遵守对应许可证。

## 4. 基础与频谱特征提取器

内置 26 个特征只读取 `AnalysisContext.preprocessed`，返回 `FeatureResult(status="ok")`。

频谱类特征共享同一套分帧 / 加窗 / rFFT 实现：默认 `n_fft=2048`、`hop_length=512`，Hann 窗；短于 `n_fft` 的信号零填充为单帧。分帧使用 `sliding_window_view` 视图，并按 1024 帧分块处理，长音频的峰值内存保持有界。

为控制成本，特征按计算方式分组，每组在单个 `AnalysisContext` 内只计算一次：

| 分组 | 覆盖特征 | 计算方式 |
|---|---|---|
| 基础频谱摘要 | `spectral_centroid` / `rolloff` / `bandwidth` / `flatness` | 聚合幅度谱（LTAS） |
| 高级分组（本次请求） | 9 个标量特征 + `spectral_contrast` + `mfcc` + `chroma` | 按 `AnalysisContext.feature_names` 只构造被请求的分组，共享**一次**帧遍历 |
| 直接调用插件 | 任一高级插件 | 上下文没有启用集合时只计算自身分组 |
| 自定义向量参数 | `spectral_contrast` / `mfcc` / `chroma` | 有效参数统一进入共享 plan，参与同一次遍历，不额外回退 |
| LTAS 派生 | `octave_bands` | 直接使用聚合幅度谱 |
| 感知五维 | `loudness` / `rhythm` / `tonality` / `quality` / `stereo` | 原始多声道样本或预处理样本的独立流式分析 |

全静音信号统一返回 `value=0.0`（向量特征为全零列表）、`confidence=0.0`、`diagnostics["silent"]="true"`。所有数值在写入 `FeatureResult` 前都经过分母保护，不会产生 `NaN` / `Inf`。

同一 `AnalysisContext` 内，4 个基础频谱特征共享一次频谱摘要：首个特征计算并缓存，其余特征直接复用。在 `audio-test/` 的 9,081,072 样本 FLAC 上实测，4 个频谱特征从 0.448s 降至 0.107s（约 4.17×）。频谱频率轴使用预处理后的有效采样率（`AnalysisContext.sample_rate`），重采样后 Hz 类特征不再按原始采样率解释；MFCC 与 chroma 的滤波器组按参数缓存，切换 `n_mels` / `n_mfcc` / `fmin_hz` / `fmax_hz` / `tuning_hz` 不会复用错误的滤波器组。高级分组由编排器注入的 `feature_names` 决定：只启用一个高级特征时仅计算其所属分组，不再陪跑其余默认组；多组（含自定义参数）共享**一次**帧遍历，所有组的有效参数由内置工厂写入同一份 plan，因此自定义参数既不会触发额外遍历，也不会污染其它组。全量高级特征在同一摘要上实测比逐组遍历约 1.8×。库用户直接构造插件、上下文没有 `feature_names` 时只计算自身分组。

### 4.1 `RmsExtractor`

- 算法：`sqrt(mean(samples²))`。
- 单位：`amplitude`。
- 诊断：`sample_count`。
- 全零信号返回 `0.0`。

### 4.2 `PeakExtractor`

- 算法：`max(abs(samples))`。
- 单位：`amplitude`。
- 诊断：`sample_count`。

### 4.3 `ZeroCrossingRateExtractor`

- 算法：相邻样本符号变化次数 / `(sample_count - 1)`。
- 单位：`ratio`，范围 `[0, 1]`。
- 单样本或全零信号返回 `0.0`。
- 诊断：`sample_count`。

### 4.4 `SpectralCentroidExtractor`

- 算法：Hann 窗 + NumPy rFFT；按所有帧幅度谱聚合后计算加权频率均值。
- 单位：`Hz`。
- 默认 `n_fft=2048`、`hop_length=512`，可通过构造参数覆盖。
- 短于 `n_fft` 的信号零填充为单帧。
- 全静音返回 `value=0.0`、`confidence=0.0`、`diagnostics["silent"]="true"`。
- 诊断：`n_fft`、`hop_length`、`frame_count`。
- 不依赖 librosa，不编写自定义 Numba JIT 内核。

```python
import numpy as np

from audio_analyzer.contracts import AnalysisContext, AudioSegment
from audio_analyzer.plugins.features import SpectralCentroidExtractor

sample_rate = 8000
times = np.arange(sample_rate, dtype=np.float64) / sample_rate
samples = np.sin(2.0 * np.pi * 440.0 * times)
segment = AudioSegment(
    samples=samples,
    sample_rate=sample_rate,
    channels=1,
    duration_s=1.0,
    source_hash="sha256:demo",
)
context = AnalysisContext(
    segment=segment,
    preprocessed=samples,
    params={},
    profile="test",
)
result = SpectralCentroidExtractor().compute(context)
print(result.value)  # 约 440 Hz
```

### 4.5 `CrestFactorExtractor`

- 算法：`max(abs(samples)) / sqrt(mean(samples²))`，恒 `>= 1`。
- 单位：`ratio`。
- 全零信号返回 `0.0`、`confidence=0.0`、`diagnostics["silent"]="true"`。
- 诊断：`sample_count`。

### 4.6 `SpectralRolloffExtractor`

- 算法：聚合幅度谱累计和首次达到总幅度 85% 的频率。
- 单位：`Hz`。
- 与质心共享 Hann 窗、rFFT、聚合逻辑与默认参数。
- 诊断：`n_fft`、`hop_length`、`frame_count`。

### 4.7 `SpectralBandwidthExtractor`

- 算法：`sqrt(sum((f - centroid)² * magnitude) / total_magnitude)`。
- 单位：`Hz`。
- 诊断：`n_fft`、`hop_length`、`frame_count`、`centroid_hz`。

### 4.8 `SpectralFlatnessExtractor`

- 算法：幅度谱几何均值 / 算术均值；为避免 `log(0)`，每个频点加最大幅度的 `1e-12`，保持尺度不变。
- 单位：`ratio`，范围 `[0, 1]`；纯音接近 `0`，白噪声接近 `1`。
- 诊断：`n_fft`、`hop_length`、`frame_count`。

```python
from audio_analyzer.plugins.features import (
    SpectralBandwidthExtractor,
    SpectralFlatnessExtractor,
    SpectralRolloffExtractor,
)

print(SpectralRolloffExtractor().compute(context).value)  # 85% 滚降频率
print(SpectralBandwidthExtractor().compute(context).value)  # 频谱带宽
print(SpectralFlatnessExtractor().compute(context).value)  # 平坦度
```

### 4.9 `SpectralEntropyExtractor`

- 算法：逐帧把幅度谱归一化为概率分布，计算 `-Σ p·log2(p) / log2(bins)`，再取帧均值。
- 单位：`ratio`，范围 `[0, 1]`；单音接近 `0`，白噪声接近 `1`。
- 诊断：`n_fft`、`hop_length`、`frame_count`、`aggregation="frame_mean"`。

### 4.10 `SpectralSlopeExtractor`

- 算法：逐帧对“幅度谱 vs 频率”做最小二乘线性回归，再除以该帧平均幅度归一化。
- 单位：`1/Hz`；负值表示能量偏向低频，正值表示偏向高频。
- 诊断：同上。

### 4.11 `SpectralDecreaseExtractor`

- 算法：MPEG-7 频谱下降
  `Σ_{k=1}^{K-1} (S[k]-S[0])/k / Σ_{k=1}^{K-1} S[k]`，取帧均值。
- 单位：`ratio`；低频占优时为负，高频占优时接近 `0` 或为正。
- 诊断：同上。

### 4.12 `SpectralCrestExtractor`

- 算法：逐帧 `max(S) / mean(S)`，取帧均值。
- 单位：`ratio`；窄带纯音远大于宽带噪声。
- 诊断：同上。

### 4.13 `SpectralSkewnessExtractor`

- 算法：逐帧频谱分布的三阶标准化矩，频率轴归一化到 `[0, 1]` 后计算，取帧均值。
- 单位：`ratio`；低频能量占优为正，高频占优为负。
- 诊断：同上。

### 4.14 `SpectralKurtosisExtractor`

- 算法：逐帧频谱分布的超额四阶标准化矩（减 3），取帧均值；零方差帧贡献 `0`。
- 单位：`ratio`；尖锐窄带谱为正，接近均匀分布时约为 `-1.2`。
- 诊断：同上。

### 4.15 `SpectralIrregularityExtractor`

- 算法：逐帧 `Σ |S[k]-S[k-1]| / Σ S[k]`，取帧均值。
- 单位：`ratio`；窄峰频谱因相邻频点落差大而数值较高。
- 诊断：同上。

### 4.16 `SpectralBrightnessExtractor`

- 算法：逐帧计算高于 1.5 kHz 的功率占总功率的比例，取帧均值。
- 单位：`ratio`，范围 `[0, 1]`。
- 诊断：同上。

### 4.17 `SpectralFluxExtractor`

- 算法：逐帧幅度谱按 L2 范数单位化，计算正半波差分 `max(0, S_t - S_{t-1})` 的 L2 范数，取帧均值；首帧无前驱，不参与统计。
- 单位：`ratio`；稳态信号接近 `0`，能量突变时显著升高。
- 诊断：同上。

### 4.18 `SpectralContrastExtractor`

- 算法：7 个八度带（`[0,200)`、`[200,400)`、…、`[6400,12800)` Hz），逐帧取每带 98% 分位与 2% 分位之比，转换为 dB 后取帧均值。
- 单位：`dB`；返回长度 7 的列表，范围 `[0, 120]`。
- 谷值相对峰值下限为 `1e-6`（等价 120 dB），避免 `log(0)`。
- 诊断：`n_fft`、`hop_length`、`frame_count`、`aggregation="frame_mean"`、`bands`、`fmin_hz`、`quantile`。

### 4.19 `MfccExtractor`

- 算法：26 个 HTK Mel 三角滤波器、功率谱、自然对数（下限 `1e-10`）、帧均值，再做正交归一 DCT-II，取前 13 个系数。
- 单位：`coefficient`；返回长度 13 的列表。
- 诊断：`n_fft`、`hop_length`、`frame_count`、`aggregation="mean_log_mel"`、`n_mels`、`n_mfcc`、`mel_scale="htk"`、`dct="II-ortho"`。

### 4.20 `ChromaExtractor`

- 算法：取 55 Hz–5 kHz 的频点，按 A440 固定调音映射到 12 个音级（C=0）；逐帧按 L∞ 归一化后取均值，最后按 L1 归一化。
- 单位：`ratio`；返回长度 12 的列表，元素和为 `1`（全静音除外）。
- 诊断：`n_fft`、`hop_length`、`frame_count`、`aggregation="frame_mean_l1"`、`bins`、`tuning_hz`、`fmin_hz`、`fmax_hz`。

### 4.21 `OctaveBandExtractor`

- 算法：基于聚合幅度谱计算 10 个倍频程带（31.5 Hz–16 kHz）的相对功率，转换为 dB。
- 单位：`dB`；返回长度 10 的列表，下限 `-120 dB`。
- 诊断：`n_fft`、`hop_length`、`frame_count`、`aggregation="ltas"`、`bands`、`edges_hz`。

向量特征（`spectral_contrast` / `mfcc` / `chroma` / `octave_bands`）的 `value` 是 JSON 数组；Markdown / CSV / HTML 报告器会把数组渲染为 JSON 文本。

### 4.22 特征参数

`builtin_plugins(params)` 支持的参数键如下；参数会写入插件 `diagnostics`，并参与特征缓存与结果缓存键：

| 参数组 | 参数 | 默认值 | 作用 |
|---|---|---|---|
| `spectral` | `n_fft` | `2048` | 全局 FFT 窗长 |
| `spectral` | `hop_length` | `512` | 全局帧移 |
| `spectral` | `brightness_cutoff_hz` | `1500` | 亮度特征的高低频分界 |
| `rolloff` | `roll_percent` | `0.85` | 频谱滚降百分比，取值 `(0, 1)` |
| `spectral_contrast` | `bands` | `7` | 对比度子带数 |
| `spectral_contrast` | `fmin_hz` | `200` | 最低子带边界 |
| `spectral_contrast` | `quantile` | `0.02` | 峰值 / 谷值分位数 |
| `mfcc` | `n_mels` | `26` | Mel 滤波器数 |
| `mfcc` | `n_mfcc` | `13` | 返回的倒谱系数数 |
| `mfcc` | `fmin_hz` / `fmax_hz` | `0` / 采样率一半 | Mel 频带范围 |
| `chroma` | `fmin_hz` / `fmax_hz` | `55` / `5000` | 音高分析频带 |
| `chroma` | `tuning_hz` | `440` | 参考音高 |
| `loudness` | `block_ms` / `hop_ms` | `400` / `100` | 积分响度块长 / 步长 |
| `loudness` | `short_term_s` / `short_term_hop_s` | `3` / `1` | 短时响度块长 / 步长 |
| `loudness` | `true_peak_oversample` | `4` | 真峰值过采样倍数 |
| `rhythm` | `n_fft` / `hop_length` | 全局值 | 节奏分析的 STFT 参数 |
| `rhythm` | `min_bpm` / `max_bpm` | `40` / `240` | 速度搜索范围 |
| `tonality` | `fmin_hz` / `fmax_hz` / `tuning_hz` | `55` / `5000` / `440` | 调性 chroma 参数 |
| `tonality` | `min_f0_hz` / `max_f0_hz` | `55` / `2000` | 基频搜索范围 |
| `tonality` | `voicing_threshold` | `0.3` | 自相关清浊判决阈值 |
| `tonality` | `n_fft` / `hop_length` | 全局值 | 基频分析 STFT 参数 |
| `quality` | `frame_ms` | `50` | 短时 RMS 帧长 |
| `quality` | `silence_threshold_dbfs` | `-60` | 静音帧阈值 |
| `quality` | `clipping_threshold` | `0.999` | 削波样本阈值 |
| `stereo` | `frame_ms` | `50` | 帧级相位相关帧长 |
| `stereo` | `phase_threshold` | `-0.2` | 反相帧判定阈值 |

`n_fft` / `hop_length` 变化会同时影响全部共享频谱摘要的特征；MFCC 与 chroma 的滤波器组按参数独立缓存，参数不同不会复用错误的滤波器组。

### 4.23 感知五维特征

`loudness` / `rhythm` / `tonality` / `quality` / `stereo` 的 `value` 是 JSON 对象，每个对象包含一组命名指标。它们使用不同的样本源：

- `loudness`、`quality`、`stereo` 使用解码后的**原始多声道样本**，避免峰值归一化掩盖削波、改变绝对响度或破坏立体声关系。
- `rhythm`、`tonality` 使用预处理后的单声道样本，并使用 `AnalysisContext.sample_rate`（重采样后的有效采样率）。

#### 4.23.1 `LoudnessExtractor`

| 指标 | 单位 | 说明 |
|---|---|---|
| `integrated_lufs` | LUFS | ITU-R BS.1770-4 积分响度，静音为 `null` |
| `loudness_range_lu` | LU | EBU R128 响度范围（3 s 短时窗，-20 LU 相对门限） |
| `momentary_lufs_max` | LUFS | 400 ms 块最大值 |
| `short_term_lufs_max` | LUFS | 3 s 块最大值 |
| `true_peak_dbtp` | dBTP | 4× 过采样真峰值 |
| `sample_peak_dbfs` | dBFS | 采样峰值 |
| `crest_factor_db` | dB | 采样峰值 / RMS |
| `dc_offset` | ratio | 全样本均值 |

K-weighting 系数按实际采样率由模拟原型双线性变换得到；积分响度使用 -70 LUFS 绝对门限与 -10 LU 相对门限。

#### 4.23.2 `RhythmExtractor`

| 指标 | 单位 | 说明 |
|---|---|---|
| `tempo_bpm` | BPM | 40–240 BPM 自相关主峰 |
| `beat_count` | count | 由速度与时长估算的节拍数 |
| `onset_count` | count | 检测到的起音数 |
| `onset_rate_per_s` | 1/s | 每秒起音数 |
| `onset_interval_median_s` | s | 起音间隔中位数 |
| `onset_interval_cv` | ratio | 起音间隔变异系数 |
| `tempo_stability` | ratio | `1 - min(1, onset_interval_cv)` |
| `pulse_clarity` | ratio | 自相关主峰归一化清晰度 |

谱通量按帧幅度和归一化，稳态正弦不会被误判为节拍；半周期校正避免 120 BPM 被误判为 60 BPM。

#### 4.23.3 `TonalityExtractor`

| 指标 | 单位 | 说明 |
|---|---|---|
| `key` | string / null | 例如 `C major`、`A minor` |
| `key_confidence` | ratio | 最优调性轮廓相关系数 |
| `f0_median_hz` | Hz | 浊音帧基频中位数 |
| `f0_std_hz` | Hz | 浊音帧基频标准差 |
| `voiced_ratio` | ratio | 通过清浊判决的帧比例 |
| `harmonic_ratio` | ratio | 谐波频带幅度占总幅度比例 |

调性使用 Krumhansl-Schmuckler 轮廓相关；基频使用归一化自相关 + 抛物线插值。多声部音乐中 `f0_median_hz` 表示显著周期性而非单一音符基频。

#### 4.23.4 `QualityExtractor`

| 指标 | 单位 | 说明 |
|---|---|---|
| `snr_db` | dB | 10% 分位帧 RMS 噪声底的时域 SNR；连续信号为 `null`，数字静音段上限 120 dB |
| `spectral_snr_db` | dB | 基于功率谱平坦度的 SNR，适合连续噪声场景 |
| `noise_floor_dbfs` | dBFS | 可分离的安静帧噪声底；连续信号为 `null` |
| `peak_dbfs` | dBFS | 采样峰值 |
| `rms_dbfs` | dBFS | 全样本 RMS |
| `clipping_ratio` | ratio | 达到削波阈值的样本比例 |
| `clipped_samples` | count | 削波样本数 |
| `silence_ratio` | ratio | 低于静音阈值的帧比例 |

#### 4.23.5 `StereoExtractor`

| 指标 | 单位 | 说明 |
|---|---|---|
| `channels` | count | 实际声道数 |
| `stereo_width` | ratio | `side_rms / (mid_rms + side_rms)` |
| `phase_correlation` | ratio | 全曲 L/R 相关系数，`[-1, 1]` |
| `negative_correlation_ratio` | ratio | 反相帧比例 |
| `mid_side_ratio_db` | dB | Mid / Side RMS 比 |
| `channel_balance_db` | dB | L / R RMS 比 |
| `mid_rms_dbfs` | dBFS | Mid 通道 RMS |
| `side_rms_dbfs` | dBFS | Side 通道 RMS |

单声道输入返回 `stereo_width=0.0`、其余空间指标为 `null`、`confidence=0.0`；多声道输入分析前两个声道并在诊断中记录总声道数。

感知维度对长音频按块流式处理：响度 K-weighting、真峰值、音质帧统计与立体声帧统计都不会为每个声道创建完整副本，峰值内存与音频长度基本无关。参考耗时（Windows，29 分钟 / 44.1 kHz 立体声 M4A，单 job）：五个维度完整分析约 73 秒。

```python
from audio_analyzer.plugins.features import (
    ChromaExtractor,
    MfccExtractor,
    SpectralContrastExtractor,
    SpectralEntropyExtractor,
)

print(SpectralEntropyExtractor().compute(context).value)   # 归一化熵
print(SpectralContrastExtractor().compute(context).value)  # 7 个八度带 dB
print(MfccExtractor().compute(context).value)              # 13 维 MFCC
print(ChromaExtractor().compute(context).value)            # 12 维 chroma
```

## 5. 报告器

### 5.1 `JsonReporter`

把 `AnalysisResult` 渲染为缩进 JSON：

```python
import json

from audio_analyzer.plugins.reporters import JsonReporter

payload = json.loads(JsonReporter().render(result))
```

- 使用 `dataclasses.asdict` + `json.dumps`。
- `ensure_ascii=False`、`indent=2`、`sort_keys=True`。
- `warnings` 元组序列化为 JSON 数组。

### 5.2 `MarkdownReporter`

输出 Markdown 标题、元信息表格与 warnings 列表：

```markdown
# Analysis: test_audio.wav

- Profile: `test`
- Contract version: `1`
- Schema version: `1`

| Feature | Value | Unit | Confidence | Status |
|---|---|---|---|---|
| peak | 1.0 | amplitude | 1.000 | ok |
```

- 表格单元格中的 `|` 与换行会被转义。
- 结构化值（dict / list）以 JSON 文本显示。
- 空 `unit` 显示为 `-`。
- 没有 warnings 时省略 `## Warnings` 段。

### 5.3 `NdjsonReporter`

每个结果一行紧凑 JSON，适合流式写入与日志管道：

```python
from audio_analyzer.plugins.reporters import NdjsonReporter

line = NdjsonReporter().render(result)
batch = NdjsonReporter().render_many(results)  # 每结果一行
```

- 使用 `dataclasses.asdict` + `json.dumps`，`sort_keys=True`，`separators=(",", ":")`。
- `render` 的返回值不包含换行；`render_many` 使用 `\n` 连接。
- 非有限浮点会触发 `ValueError`，与缓存 / 序列化契约一致。

### 5.4 `CsvReporter`

一行一个文件，列由本批次出现的特征并集决定：

```python
from audio_analyzer.plugins.reporters import CsvReporter

text = CsvReporter().render_many(results)
```

- 固定前置列：`source`、`profile`、`contract_version`、`schema_version`、`warnings`。
- 特征列按名称排序；缺失特征留空。
- 向量 / 结构化值以紧凑 JSON 文本写入单元格；布尔写 `true` / `false`，`None` 留空。
- 遵循 RFC 4180，使用 `\r\n` 行终止符；含换行的字段会被正确引用。

### 5.5 `HtmlReporter`

生成自包含、无外部资源的 HTML 报告：

```python
from audio_analyzer.plugins.reporters import HtmlReporter

document = HtmlReporter().render_many(results)
```

- 每个结果一个 `<section>`，包含来源、profile、版本、warnings 与特征表。
- 来源、特征名、单位、warnings 全部经过 `html.escape`。
- 降级特征使用 `status-degraded` 样式标记。
- 内置最小 CSS，支持浅色 / 深色配色。

`NdjsonReporter` / `CsvReporter` / `HtmlReporter` 实现 `BatchReporter` 协议（在 `Reporter` 之上增加 `render_many`），CLI 批量输出时优先调用 `render_many`。

## 6. 端到端示例

以下示例从仓库根目录运行，使用 `test_audio.wav`：

```python
from __future__ import annotations

import tempfile
from pathlib import Path

from audio_analyzer.contracts import DecodeLimits
from audio_analyzer.core import (
    AnalysisOrchestrator,
    FeatureCache,
    OrchestratorSettings,
    PluginRegistry,
    build_context,
)
from audio_analyzer.plugins import builtin_plugins
from audio_analyzer.plugins.codecs import WavCodec

segment = WavCodec().decode(
    "test_audio.wav",
    DecodeLimits(max_bytes=10 * 1024 * 1024, max_duration_s=10.0),
)
context = build_context(
    segment,
    profile="test",
    params={"target_sr": segment.sample_rate, "mono": True, "normalize": True},
)

registry = PluginRegistry()
registry.discover(builtin_plugins)

with tempfile.TemporaryDirectory() as tmp:
    orchestrator = AnalysisOrchestrator(
        registry,
        cache=FeatureCache(Path(tmp)),
        settings=OrchestratorSettings(max_workers=4),
    )
    result = orchestrator.analyze(
        context,
        source="test_audio.wav",
        plugins=[
            "rms",
            "peak",
            "zcr",
            "crest_factor",
            "spectral_centroid",
            "rolloff",
            "bandwidth",
            "flatness",
        ],
    )

for name, feature in result.features.items():
    print(name, round(float(feature.value), 4), feature.unit)
```

预期输出（数值来自合成 440 Hz 测试音频，归一化后）：

```text
bandwidth 124.2001 Hz
crest_factor 1.4142 ratio
flatness 0.0005 ratio
peak 1.0 amplitude
rms 0.7071 amplitude
rolloff 452.1973 Hz
spectral_centroid 442.4076 Hz
zcr 0.0399 ratio
```

## 7. 已知限制

1. 支持 WAV / FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 / AU / VOC / M4A / M4B / MP4 / AAC / MOV。
2. 提供 26 个特征：21 个频谱 / 时域特征（4 个时域 / 响度、8 个基础频谱、9 个帧级标量、4 个向量特征）与 5 个感知维度（响度动态、节奏节拍、音高调性、音质噪声、立体声空间）；CQT / CENS / Tonnetz / HPCP、节拍网格对齐等尚未实现。
3. 报告器提供 JSON、Markdown、NDJSON、CSV、HTML 五种格式；PDF / Excel 等尚未实现。
4. 插件层已由组合根 `audio_analyzer.composition` 接入 CLI；配置通过 `adapters/cli/config.py` 加载。
5. 所有频谱类特征对短信号零填充会引入宽带泄漏，短信号结果不保证等于主频。

## 8. 相关文档

- [项目架构](architecture.md)
- [核心层 API](core_api.md)
- [契约层 API](api_reference.md)
- [开发与运行](development.md)
