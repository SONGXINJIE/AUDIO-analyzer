"""音高与调性维度测试。"""

from __future__ import annotations

from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import FeatureResult
from audio_analyzer.plugins.features.tonality import TonalityExtractor

from ._perceptual_utils import SAMPLE_RATE, make_context, sine_wave


def _value(result: FeatureResult) -> dict[str, object]:
    value = result.value
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _chord(*frequencies: float, duration_s: float = 2.0) -> np.ndarray:
    return np.sum([sine_wave(f, duration_s=duration_s, amplitude=0.2) for f in frequencies], axis=0)


def test_tonality_meta() -> None:
    extractor = TonalityExtractor()
    assert extractor.meta.name == "tonality"
    assert extractor.meta.provides == frozenset({"pitch.tonality"})


def test_tonality_estimates_sine_f0() -> None:
    result = TonalityExtractor().compute(make_context(sine_wave(440.0, duration_s=2.0)))
    values = _value(result)
    f0 = values["f0_median_hz"]
    assert isinstance(f0, float)
    assert f0 == pytest.approx(440.0, abs=2.0)
    f0_std = values["f0_std_hz"]
    assert isinstance(f0_std, float)
    assert f0_std < 1.0
    voiced_ratio = values["voiced_ratio"]
    assert isinstance(voiced_ratio, float)
    assert voiced_ratio > 0.9
    harmonic_ratio = values["harmonic_ratio"]
    assert isinstance(harmonic_ratio, float)
    assert harmonic_ratio > 0.3
    assert result.confidence == 1.0


def test_tonality_detects_c_major_chord() -> None:
    chord = _chord(261.625565, 329.627557, 391.995436)
    values = _value(TonalityExtractor().compute(make_context(chord)))
    assert values["key"] == "C major"
    confidence = values["key_confidence"]
    assert isinstance(confidence, float)
    assert confidence > 0.5


def test_tonality_silence_is_unmeasured() -> None:
    result = TonalityExtractor().compute(make_context(np.zeros(SAMPLE_RATE * 2)))
    values = _value(result)
    assert values["key"] is None
    assert values["key_confidence"] is None
    assert values["f0_median_hz"] is None
    assert values["voiced_ratio"] == 0.0
    assert values["harmonic_ratio"] is None
    assert result.confidence == 0.0


def test_tonality_white_noise_returns_finite_metrics() -> None:
    rng = np.random.default_rng(7)
    noise = rng.standard_normal(SAMPLE_RATE * 2) * 0.1
    values = _value(TonalityExtractor().compute(make_context(noise)))
    f0 = values["f0_median_hz"]
    assert f0 is None or isinstance(f0, float)
    key = values["key"]
    assert key is None or isinstance(key, str)


def test_tonality_rejects_invalid_params() -> None:
    with pytest.raises(ValueError, match="fmin_hz"):
        TonalityExtractor(fmin_hz=-1.0)
    with pytest.raises(ValueError, match="fmax_hz"):
        TonalityExtractor(fmin_hz=100.0, fmax_hz=100.0)
    with pytest.raises(ValueError, match="tuning_hz"):
        TonalityExtractor(tuning_hz=0.0)
    with pytest.raises(ValueError, match="min_f0_hz"):
        TonalityExtractor(min_f0_hz=0.0)
    with pytest.raises(ValueError, match="min_f0_hz"):
        TonalityExtractor(min_f0_hz=500.0, max_f0_hz=100.0)
    with pytest.raises(ValueError, match="voicing_threshold"):
        TonalityExtractor(voicing_threshold=1.0)
