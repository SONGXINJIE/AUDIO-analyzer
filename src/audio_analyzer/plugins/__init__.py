"""内置插件。

``builtin_plugins`` 是核心层 ``PluginRegistry.discover`` 的内置发现源：
返回 15 种格式的编解码器、26 个基础、频谱与感知特征提取器与 5 个报告器。
插件层只依赖 ``contracts`` 与各自的计算库，不感知 ``core`` 或 ``adapters``。

可配置插件通过 ``plugins.params`` 注入构造参数；``spectral`` 是保留的全局
频谱参数组（``n_fft``、``hop_length``、``brightness_cutoff_hz``），其余键为
插件名。未知插件名或未知参数名一律抛 ``ConfigError``，避免拼写错误静默生效。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Protocol

from ..contracts import Codec, ConfigError, FeatureExtractor, JsonScalar, Reporter
from .codecs import AvCodec, SoundFileCodec, WavCodec
from .features import (
    ChromaExtractor,
    CrestFactorExtractor,
    LoudnessExtractor,
    MfccExtractor,
    OctaveBandExtractor,
    PeakExtractor,
    QualityExtractor,
    RhythmExtractor,
    RmsExtractor,
    SpectralBandwidthExtractor,
    SpectralBrightnessExtractor,
    SpectralCentroidExtractor,
    SpectralContrastExtractor,
    SpectralCrestExtractor,
    SpectralDecreaseExtractor,
    SpectralEntropyExtractor,
    SpectralFlatnessExtractor,
    SpectralFluxExtractor,
    SpectralIrregularityExtractor,
    SpectralKurtosisExtractor,
    SpectralRolloffExtractor,
    SpectralSkewnessExtractor,
    SpectralSlopeExtractor,
    StereoExtractor,
    TonalityExtractor,
    ZeroCrossingRateExtractor,
)
from .features.basic import DEFAULT_HOP_LENGTH, DEFAULT_N_FFT, DEFAULT_ROLLOFF_PERCENT
from .features.loudness import (
    DEFAULT_BLOCK_MS,
    DEFAULT_HOP_MS,
    DEFAULT_SHORT_TERM_HOP_S,
    DEFAULT_SHORT_TERM_S,
    DEFAULT_TRUE_PEAK_OVERSAMPLE,
)
from .features.quality import (
    DEFAULT_CLIPPING_THRESHOLD,
    DEFAULT_SILENCE_THRESHOLD_DBFS,
)
from .features.quality import (
    DEFAULT_FRAME_MS as QUALITY_FRAME_MS,
)
from .features.rhythm import DEFAULT_MAX_BPM, DEFAULT_MIN_BPM
from .features.spectral_advanced import (
    DEFAULT_BRIGHTNESS_CUTOFF_HZ,
    DEFAULT_CHROMA_FMAX_HZ,
    DEFAULT_CHROMA_FMIN_HZ,
    DEFAULT_CHROMA_TUNING_HZ,
    DEFAULT_CONTRAST_BANDS,
    DEFAULT_CONTRAST_FMIN_HZ,
    DEFAULT_CONTRAST_QUANTILE,
    DEFAULT_MFCC_COEFFICIENTS,
    DEFAULT_MFCC_MELS,
    _SpectralAnalysisPlan,
)
from .features.stereo import DEFAULT_FRAME_MS as STEREO_FRAME_MS
from .features.stereo import DEFAULT_PHASE_THRESHOLD
from .features.tonality import (
    DEFAULT_MAX_F0_HZ,
    DEFAULT_MIN_F0_HZ,
    DEFAULT_VOICING_THRESHOLD,
)
from .reporters import CsvReporter, HtmlReporter, JsonReporter, MarkdownReporter, NdjsonReporter

type BuiltinPlugin = Codec | FeatureExtractor | Reporter
type PluginParams = Mapping[str, Mapping[str, JsonScalar]]

_SPECTRAL_PARAMS = frozenset({"n_fft", "hop_length", "brightness_cutoff_hz"})
_ROLLOFF_PARAMS = frozenset({"roll_percent"})
_CONTRAST_PARAMS = frozenset({"bands", "fmin_hz", "quantile"})
_MFCC_PARAMS = frozenset({"n_mels", "n_mfcc", "fmin_hz", "fmax_hz"})
_CHROMA_PARAMS = frozenset({"fmin_hz", "fmax_hz", "tuning_hz"})
_LOUDNESS_PARAMS = frozenset({"block_ms", "hop_ms", "short_term_s", "short_term_hop_s", "true_peak_oversample"})
_RHYTHM_PARAMS = frozenset({"n_fft", "hop_length", "min_bpm", "max_bpm"})
_TONALITY_PARAMS = frozenset(
    {
        "n_fft",
        "hop_length",
        "fmin_hz",
        "fmax_hz",
        "tuning_hz",
        "min_f0_hz",
        "max_f0_hz",
        "voicing_threshold",
    }
)
_QUALITY_PARAMS = frozenset({"frame_ms", "silence_threshold_dbfs", "clipping_threshold"})
_STEREO_PARAMS = frozenset({"frame_ms", "phase_threshold"})


class _SpectralFactory(Protocol):
    def __call__(self, *, n_fft: int, hop_length: int) -> FeatureExtractor: ...


class _ScalarFactory(Protocol):
    def __call__(
        self,
        *,
        n_fft: int,
        hop_length: int,
        brightness_cutoff_hz: float,
        _plan: _SpectralAnalysisPlan | None = None,
    ) -> FeatureExtractor: ...


def builtin_plugins(params: PluginParams | None = None) -> tuple[BuiltinPlugin, ...]:
    """返回全部内置插件实例，可注入特征参数。

    Args:
        params: ``{插件名: {参数名: JSON 标量}}``；``spectral`` 为全局频谱参数。

    Raises:
        ConfigError: 未知插件名、未知参数名或参数类型非法。
    """

    config: dict[str, Mapping[str, JsonScalar]] = dict(params or {})
    spectral = _take(config, "spectral")
    _reject_unknown("spectral", spectral, _SPECTRAL_PARAMS)
    n_fft = _int_param(spectral, "n_fft", DEFAULT_N_FFT)
    hop_length = _int_param(spectral, "hop_length", DEFAULT_HOP_LENGTH)
    cutoff_hz = _float_param(spectral, "brightness_cutoff_hz", DEFAULT_BRIGHTNESS_CUTOFF_HZ)

    rolloff = _take(config, "rolloff")
    _reject_unknown("rolloff", rolloff, _ROLLOFF_PARAMS)
    roll_percent = _float_param(rolloff, "roll_percent", DEFAULT_ROLLOFF_PERCENT)

    contrast = _take(config, "spectral_contrast")
    _reject_unknown("spectral_contrast", contrast, _CONTRAST_PARAMS)

    mfcc = _take(config, "mfcc")
    _reject_unknown("mfcc", mfcc, _MFCC_PARAMS)

    chroma = _take(config, "chroma")
    _reject_unknown("chroma", chroma, _CHROMA_PARAMS)
    contrast_bands = _int_param(contrast, "bands", DEFAULT_CONTRAST_BANDS)
    contrast_fmin_hz = _float_param(contrast, "fmin_hz", DEFAULT_CONTRAST_FMIN_HZ)
    contrast_quantile = _float_param(contrast, "quantile", DEFAULT_CONTRAST_QUANTILE)
    mfcc_n_mels = _int_param(mfcc, "n_mels", DEFAULT_MFCC_MELS)
    mfcc_n_mfcc = _int_param(mfcc, "n_mfcc", DEFAULT_MFCC_COEFFICIENTS)
    mfcc_fmin_hz = _float_param(mfcc, "fmin_hz", 0.0)
    mfcc_fmax_hz = _optional_float_param(mfcc, "fmax_hz")
    chroma_fmin_hz = _float_param(chroma, "fmin_hz", DEFAULT_CHROMA_FMIN_HZ)
    chroma_fmax_hz = _float_param(chroma, "fmax_hz", DEFAULT_CHROMA_FMAX_HZ)
    chroma_tuning_hz = _float_param(chroma, "tuning_hz", DEFAULT_CHROMA_TUNING_HZ)

    spectral_plan = _SpectralAnalysisPlan(
        brightness_cutoff_hz=cutoff_hz,
        contrast_bands=contrast_bands,
        contrast_fmin_hz=contrast_fmin_hz,
        contrast_quantile=contrast_quantile,
        mfcc_n_mels=mfcc_n_mels,
        mfcc_n_mfcc=mfcc_n_mfcc,
        mfcc_fmin_hz=mfcc_fmin_hz,
        mfcc_fmax_hz=mfcc_fmax_hz,
        chroma_fmin_hz=chroma_fmin_hz,
        chroma_fmax_hz=chroma_fmax_hz,
        chroma_tuning_hz=chroma_tuning_hz,
    )

    loudness = _take(config, "loudness")
    _reject_unknown("loudness", loudness, _LOUDNESS_PARAMS)

    rhythm = _take(config, "rhythm")
    _reject_unknown("rhythm", rhythm, _RHYTHM_PARAMS)

    tonality = _take(config, "tonality")
    _reject_unknown("tonality", tonality, _TONALITY_PARAMS)

    quality = _take(config, "quality")
    _reject_unknown("quality", quality, _QUALITY_PARAMS)

    stereo = _take(config, "stereo")
    _reject_unknown("stereo", stereo, _STEREO_PARAMS)

    plugins: tuple[BuiltinPlugin, ...]
    try:
        plugins = (
            WavCodec(),
            SoundFileCodec(),
            AvCodec(),
            _plain(config, "rms", RmsExtractor),
            _plain(config, "peak", PeakExtractor),
            _plain(config, "zcr", ZeroCrossingRateExtractor),
            _plain(config, "crest_factor", CrestFactorExtractor),
            _spectral(config, "spectral_centroid", SpectralCentroidExtractor, n_fft, hop_length),
            SpectralRolloffExtractor(roll_percent=roll_percent, n_fft=n_fft, hop_length=hop_length),
            _spectral(config, "bandwidth", SpectralBandwidthExtractor, n_fft, hop_length),
            _spectral(config, "flatness", SpectralFlatnessExtractor, n_fft, hop_length),
            _scalar(config, "spectral_entropy", SpectralEntropyExtractor, n_fft, hop_length, cutoff_hz, spectral_plan),
            _scalar(config, "spectral_slope", SpectralSlopeExtractor, n_fft, hop_length, cutoff_hz, spectral_plan),
            _scalar(
                config,
                "spectral_decrease",
                SpectralDecreaseExtractor,
                n_fft,
                hop_length,
                cutoff_hz,
                spectral_plan,
            ),
            _scalar(config, "spectral_crest", SpectralCrestExtractor, n_fft, hop_length, cutoff_hz, spectral_plan),
            _scalar(
                config,
                "spectral_skewness",
                SpectralSkewnessExtractor,
                n_fft,
                hop_length,
                cutoff_hz,
                spectral_plan,
            ),
            _scalar(
                config,
                "spectral_kurtosis",
                SpectralKurtosisExtractor,
                n_fft,
                hop_length,
                cutoff_hz,
                spectral_plan,
            ),
            _scalar(
                config,
                "spectral_irregularity",
                SpectralIrregularityExtractor,
                n_fft,
                hop_length,
                cutoff_hz,
                spectral_plan,
            ),
            _scalar(
                config,
                "spectral_brightness",
                SpectralBrightnessExtractor,
                n_fft,
                hop_length,
                cutoff_hz,
                spectral_plan,
            ),
            _scalar(config, "spectral_flux", SpectralFluxExtractor, n_fft, hop_length, cutoff_hz, spectral_plan),
            SpectralContrastExtractor(
                bands=contrast_bands,
                fmin_hz=contrast_fmin_hz,
                quantile=contrast_quantile,
                n_fft=n_fft,
                hop_length=hop_length,
                _plan=spectral_plan,
            ),
            MfccExtractor(
                n_mels=mfcc_n_mels,
                n_mfcc=mfcc_n_mfcc,
                fmin_hz=mfcc_fmin_hz,
                fmax_hz=mfcc_fmax_hz,
                n_fft=n_fft,
                hop_length=hop_length,
                _plan=spectral_plan,
            ),
            ChromaExtractor(
                fmin_hz=chroma_fmin_hz,
                fmax_hz=chroma_fmax_hz,
                tuning_hz=chroma_tuning_hz,
                n_fft=n_fft,
                hop_length=hop_length,
                _plan=spectral_plan,
            ),
            _spectral(config, "octave_bands", OctaveBandExtractor, n_fft, hop_length),
            LoudnessExtractor(
                block_ms=_float_param(loudness, "block_ms", DEFAULT_BLOCK_MS),
                hop_ms=_float_param(loudness, "hop_ms", DEFAULT_HOP_MS),
                short_term_s=_float_param(loudness, "short_term_s", DEFAULT_SHORT_TERM_S),
                short_term_hop_s=_float_param(
                    loudness,
                    "short_term_hop_s",
                    DEFAULT_SHORT_TERM_HOP_S,
                ),
                true_peak_oversample=_int_param(
                    loudness,
                    "true_peak_oversample",
                    DEFAULT_TRUE_PEAK_OVERSAMPLE,
                ),
            ),
            RhythmExtractor(
                n_fft=_int_param(rhythm, "n_fft", n_fft),
                hop_length=_int_param(rhythm, "hop_length", hop_length),
                min_bpm=_float_param(rhythm, "min_bpm", DEFAULT_MIN_BPM),
                max_bpm=_float_param(rhythm, "max_bpm", DEFAULT_MAX_BPM),
            ),
            TonalityExtractor(
                fmin_hz=_float_param(tonality, "fmin_hz", DEFAULT_CHROMA_FMIN_HZ),
                fmax_hz=_float_param(tonality, "fmax_hz", DEFAULT_CHROMA_FMAX_HZ),
                tuning_hz=_float_param(tonality, "tuning_hz", DEFAULT_CHROMA_TUNING_HZ),
                min_f0_hz=_float_param(tonality, "min_f0_hz", DEFAULT_MIN_F0_HZ),
                max_f0_hz=_float_param(tonality, "max_f0_hz", DEFAULT_MAX_F0_HZ),
                voicing_threshold=_float_param(
                    tonality,
                    "voicing_threshold",
                    DEFAULT_VOICING_THRESHOLD,
                ),
                n_fft=_int_param(tonality, "n_fft", n_fft),
                hop_length=_int_param(tonality, "hop_length", hop_length),
            ),
            QualityExtractor(
                frame_ms=_float_param(quality, "frame_ms", QUALITY_FRAME_MS),
                silence_threshold_dbfs=_float_param(
                    quality,
                    "silence_threshold_dbfs",
                    DEFAULT_SILENCE_THRESHOLD_DBFS,
                ),
                clipping_threshold=_float_param(
                    quality,
                    "clipping_threshold",
                    DEFAULT_CLIPPING_THRESHOLD,
                ),
            ),
            StereoExtractor(
                frame_ms=_float_param(stereo, "frame_ms", STEREO_FRAME_MS),
                phase_threshold=_float_param(stereo, "phase_threshold", DEFAULT_PHASE_THRESHOLD),
            ),
            JsonReporter(),
            MarkdownReporter(),
            NdjsonReporter(),
            CsvReporter(),
            HtmlReporter(),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid plugin params: {exc}") from exc
    if config:
        raise ConfigError(f"unknown plugin params for: {', '.join(sorted(config))}")
    return plugins


def _take(config: dict[str, Mapping[str, JsonScalar]], name: str) -> Mapping[str, JsonScalar]:
    value = config.pop(name, {})
    if not isinstance(value, Mapping):
        raise ConfigError(f"params for plugin {name!r} must be a mapping")
    return value


def _reject_unknown(name: str, values: Mapping[str, JsonScalar], allowed: frozenset[str]) -> None:
    unknown = set(values) - allowed
    if unknown:
        raise ConfigError(f"unknown params for plugin {name!r}: {', '.join(sorted(unknown))}")


def _int_param(values: Mapping[str, JsonScalar], key: str, default: int) -> int:
    raw = values.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ConfigError(f"plugin parameter {key!r} must be an integer")
    return raw


def _float_param(values: Mapping[str, JsonScalar], key: str, default: float) -> float:
    raw = values.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ConfigError(f"plugin parameter {key!r} must be a number")
    if not math.isfinite(float(raw)):
        raise ConfigError(f"plugin parameter {key!r} must be finite")
    return float(raw)


def _optional_float_param(values: Mapping[str, JsonScalar], key: str) -> float | None:
    if values.get(key) is None:
        return None
    return _float_param(values, key, 0.0)


def _plain(
    config: dict[str, Mapping[str, JsonScalar]], name: str, plugin_type: Callable[[], BuiltinPlugin]
) -> BuiltinPlugin:
    _reject_unknown(name, _take(config, name), frozenset())
    return plugin_type()


def _spectral(
    config: dict[str, Mapping[str, JsonScalar]],
    name: str,
    plugin_type: _SpectralFactory,
    n_fft: int,
    hop_length: int,
) -> FeatureExtractor:
    _reject_unknown(name, _take(config, name), frozenset())
    return plugin_type(n_fft=n_fft, hop_length=hop_length)


def _scalar(
    config: dict[str, Mapping[str, JsonScalar]],
    name: str,
    plugin_type: _ScalarFactory,
    n_fft: int,
    hop_length: int,
    brightness_cutoff_hz: float,
    plan: _SpectralAnalysisPlan,
) -> FeatureExtractor:
    _reject_unknown(name, _take(config, name), frozenset())
    return plugin_type(
        n_fft=n_fft,
        hop_length=hop_length,
        brightness_cutoff_hz=brightness_cutoff_hz,
        _plan=plan,
    )


__all__ = [
    "AvCodec",
    "BuiltinPlugin",
    "ChromaExtractor",
    "CrestFactorExtractor",
    "CsvReporter",
    "HtmlReporter",
    "JsonReporter",
    "LoudnessExtractor",
    "MarkdownReporter",
    "MfccExtractor",
    "NdjsonReporter",
    "OctaveBandExtractor",
    "PeakExtractor",
    "PluginParams",
    "QualityExtractor",
    "RhythmExtractor",
    "RmsExtractor",
    "SoundFileCodec",
    "SpectralBandwidthExtractor",
    "SpectralBrightnessExtractor",
    "SpectralCentroidExtractor",
    "SpectralContrastExtractor",
    "SpectralCrestExtractor",
    "SpectralDecreaseExtractor",
    "SpectralEntropyExtractor",
    "SpectralFlatnessExtractor",
    "SpectralFluxExtractor",
    "SpectralIrregularityExtractor",
    "SpectralKurtosisExtractor",
    "SpectralRolloffExtractor",
    "SpectralSkewnessExtractor",
    "SpectralSlopeExtractor",
    "StereoExtractor",
    "TonalityExtractor",
    "WavCodec",
    "ZeroCrossingRateExtractor",
    "builtin_plugins",
]
