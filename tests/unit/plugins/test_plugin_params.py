"""内置插件参数化测试：工厂注入、诊断字段与错误处理。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import (
    AnalysisContext,
    AudioSegment,
    ConfigError,
    FeatureExtractor,
    JsonScalar,
)
from audio_analyzer.plugins import builtin_plugins

_SAMPLE_RATE = 8000


def _context(samples: Sequence[float]) -> AnalysisContext:
    values = np.asarray(samples, dtype=np.float64)
    values.setflags(write=False)
    segment = AudioSegment(
        samples=cast("Sequence[float]", values),
        sample_rate=_SAMPLE_RATE,
        channels=1,
        duration_s=values.size / _SAMPLE_RATE,
        source_hash="sha256:params",
    )
    return AnalysisContext(
        segment=segment,
        preprocessed=cast("Sequence[float]", values),
        params={},
        profile="test",
    )


def _sine(frequency: float, *, duration_s: float = 1.0) -> np.ndarray:
    times = np.arange(int(_SAMPLE_RATE * duration_s), dtype=np.float64) / _SAMPLE_RATE
    return np.sin(2.0 * np.pi * frequency * times)


def _find(params: dict[str, dict[str, object]], name: str) -> FeatureExtractor:
    plugins = builtin_plugins(cast("dict[str, dict[str, JsonScalar]]", params))
    for plugin in plugins:
        if isinstance(plugin, FeatureExtractor) and plugin.meta.name == name:
            return plugin
    raise AssertionError(f"plugin {name!r} not found")


def test_default_plugin_params_are_unchanged() -> None:
    mfcc = _find({}, "mfcc").compute(_context(_sine(440.0)))
    assert len(cast("list[float]", mfcc.value)) == 13
    assert mfcc.diagnostics["n_mels"] == "26"
    assert mfcc.diagnostics["n_mfcc"] == "13"

    chroma = _find({}, "chroma").compute(_context(_sine(440.0)))
    assert len(cast("list[float]", chroma.value)) == 12
    assert chroma.diagnostics["tuning_hz"] == "440"

    contrast = _find({}, "spectral_contrast").compute(_context(_sine(1000.0)))
    assert len(cast("list[float]", contrast.value)) == 7
    assert contrast.diagnostics["bands"] == "7"


def test_mfcc_params_change_dimensions_and_diagnostics() -> None:
    result = _find({"mfcc": {"n_mels": 20, "n_mfcc": 5}}, "mfcc").compute(_context(_sine(440.0)))
    assert len(cast("list[float]", result.value)) == 5
    assert result.diagnostics["n_mels"] == "20"
    assert result.diagnostics["n_mfcc"] == "5"


def test_chroma_params_change_range_and_tuning() -> None:
    result = _find(
        {"chroma": {"fmin_hz": 100.0, "fmax_hz": 2000.0, "tuning_hz": 432.0}},
        "chroma",
    ).compute(_context(_sine(440.0)))
    assert result.diagnostics["fmin_hz"] == "100"
    assert result.diagnostics["fmax_hz"] == "2000"
    assert result.diagnostics["tuning_hz"] == "432"


def test_contrast_params_change_band_count() -> None:
    result = _find(
        {"spectral_contrast": {"bands": 4, "fmin_hz": 100.0, "quantile": 0.05}},
        "spectral_contrast",
    ).compute(_context(_sine(1000.0)))
    assert len(cast("list[float]", result.value)) == 4
    assert result.diagnostics["bands"] == "4"
    assert result.diagnostics["fmin_hz"] == "100"
    assert result.diagnostics["quantile"] == "0.05"


def test_rolloff_percent_changes_value() -> None:
    samples = np.random.default_rng(7).standard_normal(8000) * 0.1
    default = _find({}, "rolloff").compute(_context(samples))
    early = _find({"rolloff": {"roll_percent": 0.5}}, "rolloff").compute(_context(samples))
    assert early.diagnostics["roll_percent"] == "0.5"
    assert float(early.value) < float(default.value)


def test_brightness_cutoff_is_global_spectral_param() -> None:
    samples = _sine(1000.0)
    default = _find({}, "spectral_brightness").compute(_context(samples))
    custom = _find({"spectral": {"brightness_cutoff_hz": 500.0}}, "spectral_brightness").compute(_context(samples))
    assert custom.diagnostics["brightness_cutoff_hz"] == "500"
    assert float(custom.value) > float(default.value)


def test_global_fft_params_reach_all_spectral_features() -> None:
    result = _find({"spectral": {"n_fft": 1024, "hop_length": 256}}, "spectral_centroid").compute(
        _context(_sine(440.0))
    )
    assert result.diagnostics["n_fft"] == "1024"
    assert result.diagnostics["hop_length"] == "256"


def test_perceptual_plugin_params_reach_diagnostics() -> None:
    loudness = _find(
        {"loudness": {"block_ms": 800, "hop_ms": 200, "true_peak_oversample": 2}},
        "loudness",
    ).compute(_context(_sine(440.0)))
    assert loudness.diagnostics["block_ms"] == "800"
    assert loudness.diagnostics["hop_ms"] == "200"
    assert loudness.diagnostics["true_peak_oversample"] == "2"

    rhythm = _find(
        {"rhythm": {"n_fft": 1024, "hop_length": 256, "min_bpm": 60.0, "max_bpm": 200.0}},
        "rhythm",
    ).compute(_context(_sine(440.0)))
    assert rhythm.diagnostics["n_fft"] == "1024"
    assert rhythm.diagnostics["hop_length"] == "256"
    assert rhythm.diagnostics["min_bpm"] == "60"
    assert rhythm.diagnostics["max_bpm"] == "200"

    tonality = _find(
        {"tonality": {"tuning_hz": 432.0, "min_f0_hz": 80.0, "max_f0_hz": 1000.0}},
        "tonality",
    ).compute(_context(_sine(440.0)))
    assert tonality.diagnostics["tuning_hz"] == "432"
    assert tonality.diagnostics["min_f0_hz"] == "80"
    assert tonality.diagnostics["max_f0_hz"] == "1000"

    quality = _find(
        {"quality": {"frame_ms": 25.0, "silence_threshold_dbfs": -50.0, "clipping_threshold": 0.99}},
        "quality",
    ).compute(_context(_sine(440.0)))
    assert quality.diagnostics["frame_ms"] == "25"
    assert quality.diagnostics["silence_threshold_dbfs"] == "-50"
    assert quality.diagnostics["clipping_threshold"] == "0.99"

    stereo = _find(
        {"stereo": {"frame_ms": 25.0, "phase_threshold": -0.1}},
        "stereo",
    ).compute(_context(_sine(440.0)))
    assert stereo.diagnostics["frame_ms"] == "25"
    assert stereo.diagnostics["phase_threshold"] == "-0.1"


@pytest.mark.parametrize(
    "params",
    [
        {"unknown_plugin": {"value": 1}},
        {"mfcc": {"unknown_param": 1}},
        {"rms": {"n_fft": 1024}},
        {"mfcc": {"n_mels": 20, "n_mfcc": 21}},
        {"spectral_contrast": {"bands": 1}},
        {"chroma": {"fmin_hz": -1.0}},
        {"spectral": {"n_fft": 0}},
        {"mfcc": {"n_mels": True}},
        {"loudness": {"block_ms": 0}},
        {"rhythm": {"min_bpm": 300}},
        {"tonality": {"voicing_threshold": 2.0}},
        {"quality": {"clipping_threshold": 2.0}},
        {"stereo": {"phase_threshold": 2.0}},
        {"loudness": {"unknown_param": 1}},
    ],
)
def test_invalid_params_raise_config_error(params: dict[str, dict[str, object]]) -> None:
    with pytest.raises(ConfigError):
        builtin_plugins(cast("dict[str, dict[str, JsonScalar]]", params))
