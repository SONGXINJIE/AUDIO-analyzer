"""内置插件发现源测试。"""

from __future__ import annotations

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    Codec,
    FeatureExtractor,
    Reporter,
)
from audio_analyzer.core.registry import PluginRegistry
from audio_analyzer.plugins import builtin_plugins


def test_builtin_plugins_cover_all_protocols() -> None:
    plugins = builtin_plugins()
    assert len(plugins) == 34
    assert sum(isinstance(plugin, Codec) for plugin in plugins) == 3
    assert sum(isinstance(plugin, FeatureExtractor) for plugin in plugins) == 26
    assert sum(isinstance(plugin, Reporter) for plugin in plugins) == 5


def test_builtin_plugins_have_unique_names_and_capabilities() -> None:
    plugins = builtin_plugins()
    names = [plugin.meta.name for plugin in plugins]
    capabilities = [capability for plugin in plugins for capability in plugin.meta.provides]
    assert len(names) == len(set(names))
    assert len(capabilities) == len(set(capabilities))
    assert all(plugin.meta.contract_version == CONTRACT_VERSION for plugin in plugins)


def test_registry_discovers_builtin_plugins() -> None:
    registry = PluginRegistry()
    records = registry.discover(builtin_plugins)
    assert registry.is_frozen is True
    assert {record.meta.name for record in records} == {
        "wav_codec",
        "soundfile_codec",
        "av_codec",
        "rms",
        "peak",
        "zcr",
        "crest_factor",
        "spectral_centroid",
        "rolloff",
        "bandwidth",
        "flatness",
        "spectral_entropy",
        "spectral_slope",
        "spectral_decrease",
        "spectral_crest",
        "spectral_skewness",
        "spectral_kurtosis",
        "spectral_irregularity",
        "spectral_brightness",
        "spectral_flux",
        "spectral_contrast",
        "mfcc",
        "chroma",
        "octave_bands",
        "loudness",
        "rhythm",
        "tonality",
        "quality",
        "stereo",
        "json_reporter",
        "markdown_reporter",
        "ndjson_reporter",
        "csv_reporter",
        "html_reporter",
    }
    assert {record.meta.name for record in registry.feature_extractors()} == {
        "rms",
        "peak",
        "zcr",
        "crest_factor",
        "spectral_centroid",
        "rolloff",
        "bandwidth",
        "flatness",
        "spectral_entropy",
        "spectral_slope",
        "spectral_decrease",
        "spectral_crest",
        "spectral_skewness",
        "spectral_kurtosis",
        "spectral_irregularity",
        "spectral_brightness",
        "spectral_flux",
        "spectral_contrast",
        "mfcc",
        "chroma",
        "octave_bands",
        "loudness",
        "rhythm",
        "tonality",
        "quality",
        "stereo",
    }
    assert {record.meta.name for record in registry.codecs()} == {"wav_codec", "soundfile_codec", "av_codec"}
    assert {record.meta.name for record in registry.reporters()} == {
        "json_reporter",
        "markdown_reporter",
        "ndjson_reporter",
        "csv_reporter",
        "html_reporter",
    }


def test_builtin_features_have_no_dependencies() -> None:
    registry = PluginRegistry()
    registry.discover(builtin_plugins)
    order = registry.resolve_order(["spectral_centroid"])
    assert [record.meta.name for record in order] == ["spectral_centroid"]
