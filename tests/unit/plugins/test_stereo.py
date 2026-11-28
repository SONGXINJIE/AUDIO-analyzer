"""立体声与空间维度测试。"""

from __future__ import annotations

from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import FeatureResult
from audio_analyzer.plugins.features.stereo import StereoExtractor

from ._perceptual_utils import make_context, sine_wave, stereo_pair


def _value(result: FeatureResult) -> dict[str, object]:
    value = result.value
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def test_stereo_meta() -> None:
    extractor = StereoExtractor()
    assert extractor.meta.name == "stereo"
    assert extractor.meta.provides == frozenset({"spatial.stereo"})


def test_stereo_mono_is_not_applicable() -> None:
    result = StereoExtractor().compute(make_context(sine_wave(440.0)))
    values = _value(result)
    assert values["channels"] == 1
    assert values["stereo_width"] == 0.0
    assert values["phase_correlation"] is None
    assert values["negative_correlation_ratio"] is None
    assert result.confidence == 0.0


def test_stereo_identical_channels_are_narrow_and_in_phase() -> None:
    tone = sine_wave(440.0, duration_s=1.0)
    values = _value(StereoExtractor().compute(make_context(stereo_pair(tone, tone), channels=2)))
    assert values["channels"] == 2
    assert values["stereo_width"] == pytest.approx(0.0, abs=1e-9)
    assert values["phase_correlation"] == pytest.approx(1.0)
    assert values["channel_balance_db"] == pytest.approx(0.0)
    assert values["negative_correlation_ratio"] is None
    assert values["mid_side_ratio_db"] is None


def test_stereo_inverted_channels_are_out_of_phase() -> None:
    tone = sine_wave(440.0, duration_s=1.0)
    values = _value(StereoExtractor().compute(make_context(stereo_pair(tone, -tone), channels=2)))
    assert values["stereo_width"] == pytest.approx(1.0)
    assert values["phase_correlation"] == pytest.approx(-1.0)
    assert values["negative_correlation_ratio"] == pytest.approx(1.0)
    assert values["mid_side_ratio_db"] is None


def test_stereo_left_only_is_half_width() -> None:
    tone = sine_wave(440.0, duration_s=1.0)
    values = _value(StereoExtractor().compute(make_context(stereo_pair(tone, np.zeros_like(tone)), channels=2)))
    assert values["stereo_width"] == pytest.approx(0.5)
    assert values["phase_correlation"] is None
    assert values["channel_balance_db"] is None


def test_stereo_uncorrelated_noise_has_low_correlation() -> None:
    rng = np.random.default_rng(11)
    left = rng.standard_normal(22050) * 0.1
    right = rng.standard_normal(22050) * 0.1
    values = _value(StereoExtractor().compute(make_context(stereo_pair(left, right), channels=2)))
    correlation = values["phase_correlation"]
    assert isinstance(correlation, float)
    assert abs(correlation) < 0.1
    width = values["stereo_width"]
    assert isinstance(width, float)
    assert 0.0 < width < 1.0


def test_stereo_rejects_invalid_params() -> None:
    with pytest.raises(ValueError, match="frame_ms"):
        StereoExtractor(frame_ms=0.0)
    with pytest.raises(ValueError, match="phase_threshold"):
        StereoExtractor(phase_threshold=-2.0)
    with pytest.raises(ValueError, match="phase_threshold"):
        StereoExtractor(phase_threshold=1.5)
