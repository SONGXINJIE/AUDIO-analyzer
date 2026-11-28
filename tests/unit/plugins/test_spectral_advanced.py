"""扩展频谱特征测试：数值语义、共享计算与边界输入。"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import cast
from unittest.mock import MagicMock

import numpy as np
import pytest
from pytest_mock import MockerFixture

from audio_analyzer.contracts import CONTRACT_VERSION, AnalysisContext, AudioSegment, FeatureExtractor
from audio_analyzer.plugins.features import (
    ChromaExtractor,
    MfccExtractor,
    OctaveBandExtractor,
    SpectralBrightnessExtractor,
    SpectralContrastExtractor,
    SpectralCrestExtractor,
    SpectralDecreaseExtractor,
    SpectralEntropyExtractor,
    SpectralFluxExtractor,
    SpectralIrregularityExtractor,
    SpectralKurtosisExtractor,
    SpectralSkewnessExtractor,
    SpectralSlopeExtractor,
)
from audio_analyzer.plugins.features import basic as basic_module
from audio_analyzer.plugins.features import spectral_advanced as advanced_module
from audio_analyzer.plugins.features.spectral_advanced import _SpectralAnalysisPlan

_SAMPLE_RATE = 8000


def _context(
    samples: Sequence[float],
    *,
    sample_rate: int = _SAMPLE_RATE,
    feature_names: frozenset[str] = frozenset(),
) -> AnalysisContext:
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
        feature_names=feature_names,
    )


def _sine(frequency: float, *, duration_s: float = 1.0, sample_rate: int = _SAMPLE_RATE) -> np.ndarray:
    times = np.arange(int(sample_rate * duration_s), dtype=np.float64) / sample_rate
    return np.sin(2.0 * np.pi * frequency * times)


def _noise(*, size: int = _SAMPLE_RATE, seed: int = 20261115) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(size) * 0.1


def _normalized(values: np.ndarray) -> np.ndarray:
    peak = float(np.max(np.abs(values)))
    return values / peak if peak > 0.0 else values


def _lowpass_noise() -> np.ndarray:
    return _normalized(np.cumsum(_noise()))


def _highpass_noise() -> np.ndarray:
    return _normalized(np.diff(_noise(), prepend=0.0))


def _scalar(result_value: object) -> float:
    assert isinstance(result_value, float)
    return result_value


def _vector(result_value: object) -> list[float]:
    assert isinstance(result_value, list)
    return [float(item) for item in result_value]


_ADVANCED: tuple[tuple[FeatureExtractor, str, str, str], ...] = (
    (SpectralEntropyExtractor(), "spectral_entropy", "spectral.entropy", "ratio"),
    (SpectralSlopeExtractor(), "spectral_slope", "spectral.slope", "1/Hz"),
    (SpectralDecreaseExtractor(), "spectral_decrease", "spectral.decrease", "ratio"),
    (SpectralCrestExtractor(), "spectral_crest", "spectral.crest", "ratio"),
    (SpectralSkewnessExtractor(), "spectral_skewness", "spectral.skewness", "ratio"),
    (SpectralKurtosisExtractor(), "spectral_kurtosis", "spectral.kurtosis", "ratio"),
    (SpectralIrregularityExtractor(), "spectral_irregularity", "spectral.irregularity", "ratio"),
    (SpectralBrightnessExtractor(), "spectral_brightness", "spectral.brightness", "ratio"),
    (SpectralFluxExtractor(), "spectral_flux", "spectral.flux", "ratio"),
    (SpectralContrastExtractor(), "spectral_contrast", "spectral.contrast", "dB"),
    (MfccExtractor(), "mfcc", "cepstral.mfcc", "coefficient"),
    (ChromaExtractor(), "chroma", "pitch.chroma", "ratio"),
    (OctaveBandExtractor(), "octave_bands", "spectral.octave_bands", "dB"),
)


@pytest.mark.parametrize(("extractor", "name", "capability", "unit"), _ADVANCED)
def test_advanced_feature_meta(extractor: FeatureExtractor, name: str, capability: str, unit: str) -> None:
    assert extractor.meta.name == name
    assert extractor.meta.provides == frozenset({capability})
    assert extractor.meta.contract_version == CONTRACT_VERSION
    result = extractor.compute(_context(_sine(440.0)))
    assert result.name == name
    assert result.unit == unit
    assert result.status == "ok"
    assert result.confidence == 1.0


@pytest.mark.parametrize(("extractor", "name", "capability", "unit"), _ADVANCED)
def test_advanced_feature_silence(extractor: FeatureExtractor, name: str, capability: str, unit: str) -> None:
    del name, capability, unit
    result = extractor.compute(_context(np.zeros(4096, dtype=np.float64)))
    assert result.confidence == 0.0
    assert result.diagnostics["silent"] == "true"
    if isinstance(result.value, list):
        assert result.value == [0.0] * len(result.value)
    else:
        assert result.value == 0.0


def test_entropy_noise_is_higher_than_sine() -> None:
    sine = _scalar(SpectralEntropyExtractor().compute(_context(_sine(440.0))).value)
    noise = _scalar(SpectralEntropyExtractor().compute(_context(_noise())).value)
    assert 0.0 <= sine < noise <= 1.0


def test_flux_detects_energy_step() -> None:
    steady = _sine(440.0)
    stepped = steady.copy()
    stepped[_SAMPLE_RATE // 2 :] = 0.0
    steady_flux = _scalar(SpectralFluxExtractor().compute(_context(steady)).value)
    stepped_flux = _scalar(SpectralFluxExtractor().compute(_context(stepped)).value)
    assert 0.0 <= steady_flux < 1e-3
    assert stepped_flux > 10.0 * max(steady_flux, 1e-9)


def test_slope_and_decrease_separate_low_and_high_noise() -> None:
    low = _context(_lowpass_noise())
    high = _context(_highpass_noise())
    low_slope = _scalar(SpectralSlopeExtractor().compute(low).value)
    high_slope = _scalar(SpectralSlopeExtractor().compute(high).value)
    low_decrease = _scalar(SpectralDecreaseExtractor().compute(low).value)
    high_decrease = _scalar(SpectralDecreaseExtractor().compute(high).value)
    assert low_slope < high_slope
    assert low_decrease < high_decrease


def test_skewness_is_positive_for_low_frequency_energy() -> None:
    low = _scalar(SpectralSkewnessExtractor().compute(_context(_lowpass_noise())).value)
    high = _scalar(SpectralSkewnessExtractor().compute(_context(_highpass_noise())).value)
    assert low > 0.0 > high


def test_crest_and_kurtosis_are_higher_for_sine_than_noise() -> None:
    sine_context = _context(_sine(440.0))
    noise_context = _context(_noise())
    assert _scalar(SpectralCrestExtractor().compute(sine_context).value) > _scalar(
        SpectralCrestExtractor().compute(noise_context).value
    )
    assert _scalar(SpectralKurtosisExtractor().compute(sine_context).value) > _scalar(
        SpectralKurtosisExtractor().compute(noise_context).value
    )


def test_irregularity_is_non_negative_and_peak_dominated() -> None:
    sine = _scalar(SpectralIrregularityExtractor().compute(_context(_sine(440.0))).value)
    noise = _scalar(SpectralIrregularityExtractor().compute(_context(_noise())).value)
    # 纯音的窄峰在相邻频点间形成更大的绝对差，因此不规则度高于宽带噪声。
    assert 0.0 <= noise < sine < 2.0


def test_brightness_tracks_high_frequency_content() -> None:
    low = _scalar(SpectralBrightnessExtractor().compute(_context(_sine(440.0))).value)
    high = _scalar(SpectralBrightnessExtractor().compute(_context(_sine(3000.0))).value)
    assert low == pytest.approx(0.0, abs=1e-3)
    assert high == pytest.approx(1.0, abs=1e-3)


def test_scalar_features_are_scale_invariant() -> None:
    base_context = _context(_sine(440.0))
    quiet_context = _context(_sine(440.0) * 1e-3)
    for extractor, _, _, _ in _ADVANCED[:9]:
        base = _scalar(extractor.compute(base_context).value)
        quiet = _scalar(extractor.compute(quiet_context).value)
        assert quiet == pytest.approx(base, rel=1e-9, abs=1e-12)


def test_contrast_tracks_sine_band() -> None:
    result = SpectralContrastExtractor().compute(_context(_sine(1000.0)))
    values = _vector(result.value)
    assert len(values) == 7
    assert all(math.isfinite(value) and 0.0 <= value <= 120.0 for value in values)
    assert int(np.argmax(values)) == 3


def test_mfcc_length_and_loudness_scaling() -> None:
    samples = _noise()
    base = _vector(MfccExtractor().compute(_context(samples)).value)
    doubled = _vector(MfccExtractor().compute(_context(samples * 2.0)).value)
    assert len(base) == 13
    assert all(math.isfinite(value) for value in base)
    assert doubled[0] - base[0] == pytest.approx(math.sqrt(26.0) * math.log(4.0), rel=1e-9)
    assert doubled[1:] == pytest.approx(base[1:], abs=1e-9)


@pytest.mark.parametrize(("frequency", "expected_index"), [(440.0, 9), (261.63, 0)])
def test_chroma_maps_pitch_class(frequency: float, expected_index: int) -> None:
    values = _vector(ChromaExtractor().compute(_context(_sine(frequency))).value)
    assert len(values) == 12
    assert int(np.argmax(values)) == expected_index
    assert sum(values) == pytest.approx(1.0)


@pytest.mark.parametrize(("frequency", "expected_index"), [(440.0, 3), (1000.0, 5), (3000.0, 6)])
def test_octave_bands_pick_expected_band(frequency: float, expected_index: int) -> None:
    values = _vector(OctaveBandExtractor().compute(_context(_sine(frequency))).value)
    assert len(values) == 10
    assert int(np.argmax(values)) == expected_index
    assert max(values) == pytest.approx(0.0, abs=3.0)


def test_short_signal_is_padded_for_vector_features() -> None:
    samples = _sine(440.0, duration_s=100 / _SAMPLE_RATE)
    for extractor, _, _, _ in _ADVANCED:
        result = extractor.compute(_context(samples))
        assert result.diagnostics["frame_count"] == "1"
        if isinstance(result.value, list):
            assert all(math.isfinite(value) for value in result.value)
        else:
            assert math.isfinite(result.value)


def test_scalar_features_share_one_frame_pass(mocker: MockerFixture) -> None:
    rfft = mocker.spy(basic_module, "rfft")
    context = _context(_sine(440.0))
    scalar_extractors = [extractor for extractor, _, _, _ in _ADVANCED[:9]]
    for extractor in scalar_extractors:
        extractor.compute(context)
    assert rfft.call_count == 2
    for extractor in scalar_extractors:
        extractor.compute(context)
    assert rfft.call_count == 2


def test_advanced_features_share_one_frame_pass(mocker: MockerFixture) -> None:
    rfft = mocker.spy(basic_module, "rfft")
    advanced_names = frozenset(name for _, name, _, _ in _ADVANCED)
    context = _context(_sine(440.0), feature_names=advanced_names)
    extractors = [extractor for extractor, _, _, _ in _ADVANCED]
    for extractor in extractors:
        extractor.compute(context)
    # 一次聚合频谱摘要 + 一次高级分组共享遍历。
    assert rfft.call_count == 2
    for extractor in extractors:
        extractor.compute(context)
    assert rfft.call_count == 2


def _spy_accumulators(mocker: MockerFixture) -> dict[str, MagicMock]:
    return {
        name: mocker.spy(advanced_module, name)
        for name in ("_MomentsAccumulator", "_ContrastAccumulator", "_MfccAccumulator", "_ChromaAccumulator")
    }


def test_mfcc_only_request_skips_other_groups(mocker: MockerFixture) -> None:
    spies = _spy_accumulators(mocker)
    result = MfccExtractor().compute(_context(_noise(), feature_names=frozenset({"mfcc"})))
    assert result.status == "ok"
    assert spies["_MfccAccumulator"].call_count == 1
    for name in ("_MomentsAccumulator", "_ContrastAccumulator", "_ChromaAccumulator"):
        assert spies[name].call_count == 0


def test_scalar_only_request_skips_vector_groups(mocker: MockerFixture) -> None:
    spies = _spy_accumulators(mocker)
    result = SpectralEntropyExtractor().compute(_context(_noise(), feature_names=frozenset({"spectral_entropy"})))
    assert result.status == "ok"
    assert spies["_MomentsAccumulator"].call_count == 1
    for name in ("_ContrastAccumulator", "_MfccAccumulator", "_ChromaAccumulator"):
        assert spies[name].call_count == 0


def test_empty_feature_names_falls_back_to_own_group(mocker: MockerFixture) -> None:
    """直接调用插件（库用户）时上下文没有启用集合，只计算本组。"""

    spies = _spy_accumulators(mocker)
    result = ChromaExtractor().compute(_context(_sine(440.0)))
    assert result.status == "ok"
    assert spies["_ChromaAccumulator"].call_count == 1
    for name in ("_MomentsAccumulator", "_ContrastAccumulator", "_MfccAccumulator"):
        assert spies[name].call_count == 0


def _custom_plan() -> _SpectralAnalysisPlan:
    return _SpectralAnalysisPlan(
        brightness_cutoff_hz=1000.0,
        contrast_bands=6,
        contrast_fmin_hz=100.0,
        contrast_quantile=0.05,
        mfcc_n_mels=20,
        mfcc_n_mfcc=10,
        mfcc_fmin_hz=50.0,
        mfcc_fmax_hz=3500.0,
        chroma_fmin_hz=60.0,
        chroma_fmax_hz=4000.0,
        chroma_tuning_hz=442.0,
    )


def _custom_extractors(plan: _SpectralAnalysisPlan) -> tuple[FeatureExtractor, ...]:
    return (
        SpectralContrastExtractor(
            bands=plan.contrast_bands,
            fmin_hz=plan.contrast_fmin_hz,
            quantile=plan.contrast_quantile,
            _plan=plan,
        ),
        MfccExtractor(
            n_mels=plan.mfcc_n_mels,
            n_mfcc=plan.mfcc_n_mfcc,
            fmin_hz=plan.mfcc_fmin_hz,
            fmax_hz=plan.mfcc_fmax_hz,
            _plan=plan,
        ),
        ChromaExtractor(
            fmin_hz=plan.chroma_fmin_hz,
            fmax_hz=plan.chroma_fmax_hz,
            tuning_hz=plan.chroma_tuning_hz,
            _plan=plan,
        ),
    )


_CUSTOM_NAMES = frozenset({"spectral_contrast", "mfcc", "chroma"})


def test_custom_params_share_one_frame_pass(mocker: MockerFixture) -> None:
    rfft = mocker.spy(basic_module, "rfft")
    context = _context(_noise(), feature_names=_CUSTOM_NAMES)
    for extractor in _custom_extractors(_custom_plan()):
        assert extractor.compute(context).status == "ok"
    assert rfft.call_count == 2


def test_custom_params_match_single_group_values() -> None:
    plan = _custom_plan()
    extractors = _custom_extractors(plan)
    multi_context = _context(_noise(), feature_names=_CUSTOM_NAMES)
    multi_values = [extractor.compute(multi_context).value for extractor in extractors]
    for extractor, expected in zip(extractors, multi_values, strict=True):
        single_context = _context(_noise(), feature_names=frozenset({extractor.meta.name}))
        assert extractor.compute(single_context).value == pytest.approx(expected)


def test_different_mfcc_params_do_not_share_cached_group() -> None:
    context = _context(_noise())
    default_values = _vector(MfccExtractor().compute(context).value)
    custom_values = _vector(MfccExtractor(n_mels=20, n_mfcc=8).compute(context).value)
    assert len(default_values) == 13
    assert len(custom_values) == 8
    assert custom_values != default_values[:8]


@pytest.mark.parametrize(
    ("factory", "match"),
    [
        (
            lambda: SpectralEntropyExtractor(brightness_cutoff_hz=1000.0, _plan=_SpectralAnalysisPlan()),
            "brightness_cutoff_hz",
        ),
        (lambda: SpectralContrastExtractor(bands=8, _plan=_SpectralAnalysisPlan()), "contrast_bands"),
        (lambda: MfccExtractor(n_mfcc=20, _plan=_SpectralAnalysisPlan()), "mfcc_n_mfcc"),
        (lambda: ChromaExtractor(tuning_hz=442.0, _plan=_SpectralAnalysisPlan()), "chroma_tuning_hz"),
    ],
)
def test_plan_mismatch_is_rejected(factory: Callable[[], FeatureExtractor], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        factory()


def test_all_advanced_features_are_finite_on_mixed_signal() -> None:
    mixed = np.concatenate([_sine(440.0, duration_s=0.3), _noise(size=2400), np.zeros(2400)])
    context = _context(mixed)
    for extractor, _, _, _ in _ADVANCED:
        result = extractor.compute(context)
        if isinstance(result.value, list):
            assert all(math.isfinite(value) for value in result.value)
        else:
            assert math.isfinite(result.value)


@pytest.mark.parametrize("extractor", [extractor for extractor, _, _, _ in _ADVANCED])
@pytest.mark.parametrize(("kwargs", "match"), [({"n_fft": 0}, "n_fft"), ({"hop_length": True}, "hop_length")])
def test_advanced_extractors_reject_invalid_window(
    extractor: FeatureExtractor,
    kwargs: dict[str, object],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        type(extractor)(**cast("dict[str, int]", kwargs))
