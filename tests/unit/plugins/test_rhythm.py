"""节奏与节拍维度测试。"""

from __future__ import annotations

from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import FeatureResult
from audio_analyzer.plugins.features.rhythm import RhythmExtractor

from ._perceptual_utils import SAMPLE_RATE, click_track, make_context, sine_wave


def _value(result: FeatureResult) -> dict[str, object]:
    value = result.value
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def test_rhythm_meta() -> None:
    extractor = RhythmExtractor()
    assert extractor.meta.name == "rhythm"
    assert extractor.meta.provides == frozenset({"rhythm.tempo"})


def test_rhythm_detects_120_bpm_click_track() -> None:
    result = RhythmExtractor().compute(make_context(click_track(120.0, duration_s=4.0)))
    values = _value(result)
    tempo = values["tempo_bpm"]
    assert isinstance(tempo, float)
    assert tempo == pytest.approx(120.0, abs=2.0)
    assert values["beat_count"] == 8
    assert values["onset_count"] == 8
    onset_rate = values["onset_rate_per_s"]
    assert isinstance(onset_rate, float)
    assert onset_rate == pytest.approx(2.0, abs=0.2)
    interval = values["onset_interval_median_s"]
    assert isinstance(interval, float)
    assert interval == pytest.approx(0.5, abs=0.02)
    stability = values["tempo_stability"]
    assert isinstance(stability, float)
    assert stability > 0.8
    assert result.confidence > 0.5


def test_rhythm_detects_90_bpm_click_track() -> None:
    values = _value(RhythmExtractor().compute(make_context(click_track(90.0, duration_s=6.0))))
    tempo = values["tempo_bpm"]
    assert isinstance(tempo, float)
    assert tempo == pytest.approx(90.0, abs=2.5)


def test_rhythm_steady_tone_has_no_tempo() -> None:
    result = RhythmExtractor().compute(make_context(sine_wave(440.0, duration_s=2.0)))
    values = _value(result)
    assert values["tempo_bpm"] is None
    assert values["beat_count"] == 0
    assert values["onset_count"] == 0
    assert values["onset_rate_per_s"] == 0.0
    assert values["pulse_clarity"] == 0.0
    assert result.confidence == 0.0


def test_rhythm_silence_has_no_tempo() -> None:
    values = _value(RhythmExtractor().compute(make_context(np.zeros(SAMPLE_RATE * 2))))
    assert values["tempo_bpm"] is None
    assert values["beat_count"] == 0
    assert values["onset_count"] == 0
    assert values["onset_interval_median_s"] is None
    assert values["onset_interval_cv"] is None


def test_rhythm_short_signal_has_no_tempo() -> None:
    values = _value(RhythmExtractor().compute(make_context(np.ones(256) * 0.1)))
    assert values["tempo_bpm"] is None
    assert values["beat_count"] == 0
    assert values["onset_count"] == 0


def test_rhythm_rejects_invalid_params() -> None:
    with pytest.raises(ValueError, match="n_fft"):
        RhythmExtractor(n_fft=0)
    with pytest.raises(ValueError, match="hop_length"):
        RhythmExtractor(hop_length=0)
    with pytest.raises(ValueError, match="min_bpm"):
        RhythmExtractor(min_bpm=0.0)
    with pytest.raises(ValueError, match="min_bpm"):
        RhythmExtractor(min_bpm=200.0, max_bpm=100.0)
