"""响度与动态维度测试。"""

from __future__ import annotations

from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import FeatureResult
from audio_analyzer.plugins.features.loudness import LoudnessExtractor

from ._perceptual_utils import SAMPLE_RATE, make_context, sine_wave, stereo_pair


def _value(result: FeatureResult) -> dict[str, object]:
    value = result.value
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def test_loudness_meta() -> None:
    extractor = LoudnessExtractor()
    assert extractor.meta.name == "loudness"
    assert extractor.meta.provides == frozenset({"perceptual.loudness"})


def test_loudness_sine_is_in_expected_range() -> None:
    result = LoudnessExtractor().compute(make_context(sine_wave(440.0, duration_s=2.0)))
    values = _value(result)
    integrated = values["integrated_lufs"]
    assert isinstance(integrated, float)
    assert -12.0 < integrated < -8.0
    assert values["loudness_range_lu"] == pytest.approx(0.0)
    assert values["sample_peak_dbfs"] == pytest.approx(-6.02, abs=0.05)
    assert isinstance(values["crest_factor_db"], float)
    assert values["crest_factor_db"] == pytest.approx(3.01, abs=0.05)
    assert values["dc_offset"] == pytest.approx(0.0, abs=1e-9)
    assert result.confidence == 1.0


def test_loudness_true_peak_exceeds_sample_peak() -> None:
    # fs/4 正弦在 45° 相位下采样点避开真正峰值，4× 过采样应恢复。
    samples = sine_wave(SAMPLE_RATE / 4.0, duration_s=1.0, amplitude=0.9, phase=np.pi / 4.0)
    values = _value(LoudnessExtractor().compute(make_context(samples)))
    sample_peak = values["sample_peak_dbfs"]
    true_peak = values["true_peak_dbtp"]
    assert isinstance(sample_peak, float)
    assert isinstance(true_peak, float)
    assert true_peak > sample_peak + 1.0


def test_loudness_silence_returns_unmeasured_fields() -> None:
    result = LoudnessExtractor().compute(make_context(np.zeros(SAMPLE_RATE)))
    values = _value(result)
    assert values["integrated_lufs"] is None
    assert values["momentary_lufs_max"] is None
    assert values["true_peak_dbtp"] == pytest.approx(-120.0)
    assert values["crest_factor_db"] is None
    assert result.confidence == 0.0


def test_loudness_range_tracks_dynamic_change() -> None:
    loud = sine_wave(440.0, duration_s=4.0, amplitude=0.5)
    quiet = sine_wave(440.0, duration_s=4.0, amplitude=0.08)
    values = _value(LoudnessExtractor().compute(make_context(np.concatenate([loud, quiet]))))
    loudness_range = values["loudness_range_lu"]
    assert isinstance(loudness_range, float)
    assert loudness_range > 5.0


def test_loudness_stereo_dual_mono_is_three_db_louder() -> None:
    mono = sine_wave(440.0, duration_s=2.0, amplitude=0.5)
    stereo = stereo_pair(mono, mono)
    mono_values = _value(LoudnessExtractor().compute(make_context(mono)))
    stereo_values = _value(LoudnessExtractor().compute(make_context(stereo, channels=2)))
    mono_lufs = mono_values["integrated_lufs"]
    stereo_lufs = stereo_values["integrated_lufs"]
    assert isinstance(mono_lufs, float)
    assert isinstance(stereo_lufs, float)
    assert stereo_lufs - mono_lufs == pytest.approx(3.01, abs=0.2)


def test_loudness_rejects_invalid_params() -> None:
    with pytest.raises(ValueError, match="block_ms"):
        LoudnessExtractor(block_ms=0.0)
    with pytest.raises(ValueError, match="hop_ms"):
        LoudnessExtractor(hop_ms=-1.0)
    with pytest.raises(ValueError, match="short_term_s"):
        LoudnessExtractor(short_term_s=0.0)
    with pytest.raises(ValueError, match="true_peak_oversample"):
        LoudnessExtractor(true_peak_oversample=0)
    with pytest.raises(ValueError, match="true_peak_oversample"):
        LoudnessExtractor(true_peak_oversample=17)
