"""基础特征提取器测试。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

import numpy as np
import pytest
from pytest_mock import MockerFixture

from audio_analyzer.contracts import CONTRACT_VERSION, AnalysisContext, AudioSegment, FeatureExtractor
from audio_analyzer.plugins.features import (
    CrestFactorExtractor,
    PeakExtractor,
    RmsExtractor,
    SpectralBandwidthExtractor,
    SpectralCentroidExtractor,
    SpectralFlatnessExtractor,
    SpectralRolloffExtractor,
    ZeroCrossingRateExtractor,
)
from audio_analyzer.plugins.features import basic as basic_module


def _context(samples: Sequence[float], *, sample_rate: int = 8000) -> AnalysisContext:
    values = np.asarray(samples, dtype=np.float64)
    values.setflags(write=False)
    segment = AudioSegment(
        samples=cast("Sequence[float]", values),
        sample_rate=sample_rate,
        channels=1,
        duration_s=values.size / sample_rate,
        source_hash="sha256:test",
    )
    return AnalysisContext(
        segment=segment,
        preprocessed=cast("Sequence[float]", values),
        params={},
        profile="test",
    )


def test_rms_meta_and_value() -> None:
    extractor = RmsExtractor()
    assert extractor.meta.name == "rms"
    assert extractor.meta.contract_version == CONTRACT_VERSION
    assert extractor.meta.provides == frozenset({"loudness.rms"})
    result = extractor.compute(_context([0.5, -0.5, 0.5, -0.5]))
    assert result.name == "rms"
    assert result.value == pytest.approx(0.5)
    assert result.unit == "amplitude"
    assert result.status == "ok"


def test_peak_meta_and_value() -> None:
    extractor = PeakExtractor()
    assert extractor.meta.name == "peak"
    assert extractor.meta.provides == frozenset({"loudness.peak"})
    result = extractor.compute(_context([0.25, -0.75, 0.5]))
    assert result.value == pytest.approx(0.75)
    assert result.unit == "amplitude"


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        ([1.0, -1.0, 1.0, -1.0], 1.0),
        ([1.0, 1.0, -1.0, -1.0], 1 / 3),
        ([0.0, 0.0, 0.0], 0.0),
        ([0.5], 0.0),
    ],
)
def test_zero_crossing_rate(samples: list[float], expected: float) -> None:
    result = ZeroCrossingRateExtractor().compute(_context(samples))
    assert result.name == "zcr"
    assert result.value == pytest.approx(expected)
    assert result.unit == "ratio"


def test_spectral_centroid_of_sine_wave() -> None:
    sample_rate = 8000
    frequency = 440.0
    times = np.arange(sample_rate, dtype=np.float64) / sample_rate
    samples = np.sin(2.0 * np.pi * frequency * times)
    result = SpectralCentroidExtractor().compute(_context(samples, sample_rate=sample_rate))
    assert result.name == "spectral_centroid"
    assert result.value == pytest.approx(frequency, abs=10.0)
    assert result.unit == "Hz"
    assert result.confidence == 1.0
    assert int(result.diagnostics["frame_count"]) > 0


def test_spectral_centroid_of_silence() -> None:
    result = SpectralCentroidExtractor().compute(_context([0.0] * 4096))
    assert result.value == 0.0
    assert result.confidence == 0.0
    assert result.diagnostics["silent"] == "true"


def test_spectral_centroid_short_signal_is_padded() -> None:
    sample_rate = 8000
    times = np.arange(100, dtype=np.float64) / sample_rate
    samples = np.sin(2.0 * np.pi * 440.0 * times)
    result = SpectralCentroidExtractor().compute(_context(samples, sample_rate=sample_rate))
    # 零填充会在截断处引入宽带泄漏，短信号质心不保证等于正弦频率；
    # 这里只验证 padded 路径产出了有限且位于 Nyquist 以下的质心。
    assert 0.0 < result.value < sample_rate / 2
    assert result.diagnostics["frame_count"] == "1"


@pytest.mark.parametrize("n_fft", [0, -1, True])
def test_invalid_n_fft_is_rejected(n_fft: int) -> None:
    with pytest.raises(ValueError, match="n_fft"):
        SpectralCentroidExtractor(n_fft=n_fft)


@pytest.mark.parametrize("hop_length", [0, -1, True])
def test_invalid_hop_length_is_rejected(hop_length: int) -> None:
    with pytest.raises(ValueError, match="hop_length"):
        SpectralCentroidExtractor(hop_length=hop_length)


def _sine(frequency: float, *, sample_rate: int = 8000, duration_s: float = 1.0) -> np.ndarray:
    times = np.arange(int(sample_rate * duration_s), dtype=np.float64) / sample_rate
    return np.sin(2.0 * np.pi * frequency * times)


def _noise(*, size: int = 8000) -> np.ndarray:
    generator = np.random.default_rng(20261115)
    return generator.standard_normal(size) * 0.1


def _as_float(value: object) -> float:
    assert isinstance(value, float)
    return value


@pytest.mark.parametrize(
    ("extractor", "name", "capability", "unit"),
    [
        (SpectralRolloffExtractor(), "rolloff", "spectral.rolloff", "Hz"),
        (SpectralBandwidthExtractor(), "bandwidth", "spectral.bandwidth", "Hz"),
        (SpectralFlatnessExtractor(), "flatness", "spectral.flatness", "ratio"),
        (CrestFactorExtractor(), "crest_factor", "dynamics.crest_factor", "ratio"),
    ],
)
def test_new_feature_meta(
    extractor: object,
    name: str,
    capability: str,
    unit: str,
) -> None:
    plugin = cast("FeatureExtractor", extractor)
    assert plugin.meta.name == name
    assert plugin.meta.provides == frozenset({capability})
    assert plugin.meta.contract_version == CONTRACT_VERSION
    result = plugin.compute(_context(_sine(440.0)))
    assert result.name == name
    assert result.unit == unit
    assert result.status == "ok"


def test_spectral_rolloff_of_sine_wave() -> None:
    result = SpectralRolloffExtractor().compute(_context(_sine(440.0)))
    assert result.value == pytest.approx(440.0, abs=80.0)
    assert 0.0 < result.value < 4000.0
    assert result.confidence == 1.0


def test_spectral_rolloff_tracks_high_frequency_content() -> None:
    low = SpectralRolloffExtractor().compute(_context(_sine(200.0))).value
    high = SpectralRolloffExtractor().compute(_context(_sine(2000.0))).value
    assert _as_float(high) > _as_float(low)


def test_spectral_rolloff_of_silence() -> None:
    result = SpectralRolloffExtractor().compute(_context([0.0] * 4096))
    assert result.value == 0.0
    assert result.confidence == 0.0
    assert result.diagnostics["silent"] == "true"


def test_spectral_bandwidth_sine_is_narrower_than_noise() -> None:
    sine = SpectralBandwidthExtractor().compute(_context(_sine(440.0))).value
    noise = SpectralBandwidthExtractor().compute(_context(_noise())).value
    assert 0.0 <= _as_float(sine) < _as_float(noise)


def test_spectral_bandwidth_of_silence() -> None:
    result = SpectralBandwidthExtractor().compute(_context([0.0] * 4096))
    assert result.value == 0.0
    assert result.confidence == 0.0
    assert result.diagnostics["silent"] == "true"


def test_spectral_flatness_of_impulse_is_one() -> None:
    samples = np.zeros(2048, dtype=np.float64)
    samples[1024] = 1.0
    result = SpectralFlatnessExtractor().compute(_context(samples))
    assert result.value == pytest.approx(1.0)
    assert result.unit == "ratio"


def test_spectral_flatness_of_sine_is_low() -> None:
    result = SpectralFlatnessExtractor().compute(_context(_sine(440.0)))
    assert 0.0 <= _as_float(result.value) < 0.1


def test_spectral_flatness_of_noise_is_high() -> None:
    result = SpectralFlatnessExtractor().compute(_context(_noise()))
    assert _as_float(result.value) > 0.5


def test_spectral_flatness_is_scale_invariant() -> None:
    loud = SpectralFlatnessExtractor().compute(_context(_sine(440.0)))
    quiet = SpectralFlatnessExtractor().compute(_context(_sine(440.0) * 1e-6))
    assert _as_float(quiet.value) == pytest.approx(_as_float(loud.value), rel=1e-9)


def test_spectral_flatness_of_silence() -> None:
    result = SpectralFlatnessExtractor().compute(_context([0.0] * 4096))
    assert result.value == 0.0
    assert result.confidence == 0.0
    assert result.diagnostics["silent"] == "true"


def test_crest_factor_of_sine_wave() -> None:
    result = CrestFactorExtractor().compute(_context(_sine(440.0)))
    assert result.value == pytest.approx(np.sqrt(2.0), abs=0.02)


def test_crest_factor_of_square_wave_is_one() -> None:
    samples = [1.0, -1.0] * 2000
    result = CrestFactorExtractor().compute(_context(samples))
    assert result.value == pytest.approx(1.0)


def test_crest_factor_of_silence() -> None:
    result = CrestFactorExtractor().compute(_context([0.0] * 100))
    assert result.value == 0.0
    assert result.confidence == 0.0
    assert result.diagnostics["silent"] == "true"


def test_spectral_features_share_one_fft_pass(mocker: MockerFixture) -> None:
    rfft = mocker.spy(basic_module, "rfft")
    context = _context(_sine(440.0))
    extractors = (
        SpectralCentroidExtractor(),
        SpectralRolloffExtractor(),
        SpectralBandwidthExtractor(),
        SpectralFlatnessExtractor(),
    )
    for extractor in extractors:
        extractor.compute(context)
    assert rfft.call_count == 1


def test_spectral_summary_is_not_shared_across_contexts(mocker: MockerFixture) -> None:
    rfft = mocker.spy(basic_module, "rfft")
    samples = _sine(440.0)
    SpectralCentroidExtractor().compute(_context(samples))
    SpectralCentroidExtractor().compute(_context(samples))
    assert rfft.call_count == 2


def test_shared_spectral_summary_preserves_values() -> None:
    samples = _sine(440.0)
    extractors = (
        SpectralCentroidExtractor(),
        SpectralRolloffExtractor(),
        SpectralBandwidthExtractor(),
        SpectralFlatnessExtractor(),
    )
    shared_context = _context(samples)
    shared = [extractor.compute(shared_context).value for extractor in extractors]
    isolated = [extractor.compute(_context(samples)).value for extractor in extractors]
    assert shared == isolated


@pytest.mark.parametrize(
    "extractor_type",
    [SpectralRolloffExtractor, SpectralBandwidthExtractor, SpectralFlatnessExtractor],
)
@pytest.mark.parametrize(("kwargs", "match"), [({"n_fft": 0}, "n_fft"), ({"hop_length": True}, "hop_length")])
def test_new_spectral_extractors_reject_invalid_window(
    extractor_type: type[SpectralRolloffExtractor],
    kwargs: dict[str, object],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        extractor_type(**cast("dict[str, int]", kwargs))
