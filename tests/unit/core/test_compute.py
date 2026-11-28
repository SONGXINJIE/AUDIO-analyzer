"""共享数值上下文与预处理测试。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import AnalysisContext, AudioSegment, ConfigError
from audio_analyzer.core.compute import PreprocessSettings, build_context, preprocess


def _segment(
    samples: Sequence[float],
    *,
    sample_rate: int = 4,
    channels: int = 1,
    duration_s: float | None = None,
) -> AudioSegment:
    sample_count = len(samples)
    return AudioSegment(
        samples=samples,
        sample_rate=sample_rate,
        channels=channels,
        duration_s=duration_s if duration_s is not None else sample_count / sample_rate,
        source_hash="sha256:test",
    )


def test_default_settings() -> None:
    settings = PreprocessSettings()
    assert settings.target_sr is None
    assert settings.mono is True
    assert settings.normalize is True


@pytest.mark.parametrize("target_sr", [0, -1, True, 1.5, "22050"])
def test_invalid_target_sr_is_rejected(target_sr: object) -> None:
    with pytest.raises(ValueError, match="target_sr"):
        PreprocessSettings(target_sr=cast("int", target_sr))


@pytest.mark.parametrize("mono", [0, 1, "yes"])
def test_invalid_mono_is_rejected(mono: object) -> None:
    with pytest.raises(ValueError, match="mono"):
        PreprocessSettings(mono=cast("bool", mono))


@pytest.mark.parametrize("normalize", [0, 1, "yes"])
def test_invalid_normalize_is_rejected(normalize: object) -> None:
    with pytest.raises(ValueError, match="normalize"):
        PreprocessSettings(normalize=cast("bool", normalize))


def test_from_params_reads_values() -> None:
    settings = PreprocessSettings.from_params({"target_sr": 22050, "mono": False, "normalize": False})
    assert settings == PreprocessSettings(target_sr=22050, mono=False, normalize=False)


def test_from_params_defaults() -> None:
    assert PreprocessSettings.from_params({}) == PreprocessSettings()


@pytest.mark.parametrize("target_sr", [0, -1, True, 1.5, "22050"])
def test_from_params_rejects_invalid_target_sr(target_sr: object) -> None:
    with pytest.raises(ConfigError, match="target_sr"):
        PreprocessSettings.from_params({"target_sr": cast("int", target_sr)})


@pytest.mark.parametrize("mono", [0, 1, "yes"])
def test_from_params_rejects_invalid_mono(mono: object) -> None:
    with pytest.raises(ConfigError, match="mono"):
        PreprocessSettings.from_params({"mono": cast("bool", mono)})


@pytest.mark.parametrize("normalize", [0, 1, "yes"])
def test_from_params_rejects_invalid_normalize(normalize: object) -> None:
    with pytest.raises(ConfigError, match="normalize"):
        PreprocessSettings.from_params({"normalize": cast("bool", normalize)})


def test_mono_downmix() -> None:
    segment = _segment([1.0, 3.0, -1.0, -3.0], channels=2)
    result = preprocess(segment, PreprocessSettings(mono=True, normalize=False))
    assert result.tolist() == [2.0, -2.0]


def test_mono_false_keeps_interleaved_samples() -> None:
    segment = _segment([1.0, 3.0, -1.0, -3.0], channels=2)
    result = preprocess(segment, PreprocessSettings(mono=False, normalize=False))
    assert result.tolist() == [1.0, 3.0, -1.0, -3.0]


def test_normalize_peak() -> None:
    segment = _segment([0.5, -0.25])
    result = preprocess(segment, PreprocessSettings(normalize=True))
    assert result.tolist() == [1.0, -0.5]


def test_normalize_silence_is_stable() -> None:
    segment = _segment([0.0, 0.0])
    result = preprocess(segment, PreprocessSettings(normalize=True))
    assert result.tolist() == [0.0, 0.0]


def test_resample_downsample_output_length() -> None:
    segment = _segment([0.0, 1.0, 2.0, 3.0], sample_rate=4)
    result = preprocess(segment, PreprocessSettings(target_sr=2, normalize=False))
    assert result.size == 2
    assert np.all(np.isfinite(result))


def test_resample_preserves_sine_energy() -> None:
    sample_rate = 8000
    times = np.arange(sample_rate, dtype=np.float64) / sample_rate
    samples = np.sin(2.0 * np.pi * 1000.0 * times)
    segment = _segment(samples, sample_rate=sample_rate)
    result = preprocess(segment, PreprocessSettings(target_sr=4000, normalize=False))
    assert result.size == 4000
    interior_rms = float(np.sqrt(np.mean(np.square(result[100:-100]))))
    assert interior_rms == pytest.approx(1.0 / np.sqrt(2.0), abs=0.01)


def test_resample_attenuates_out_of_band_tone() -> None:
    sample_rate = 8000
    times = np.arange(sample_rate, dtype=np.float64) / sample_rate
    samples = np.sin(2.0 * np.pi * 3000.0 * times)
    segment = _segment(samples, sample_rate=sample_rate)
    result = preprocess(segment, PreprocessSettings(target_sr=4000, normalize=False))
    interior_rms = float(np.sqrt(np.mean(np.square(result[100:-100]))))
    # 3000 Hz 高于目标 Nyquist 2000 Hz，带限滤波应显著衰减而不是混叠成 1000 Hz。
    assert interior_rms < 0.1


def test_resample_single_sample() -> None:
    segment = _segment([0.5], sample_rate=4)
    result = preprocess(segment, PreprocessSettings(target_sr=8, normalize=False))
    assert result.tolist() == [0.5, 0.5]


def test_same_sample_rate_is_not_resampled() -> None:
    segment = _segment([0.25, -0.25], sample_rate=4)
    result = preprocess(segment, PreprocessSettings(target_sr=4, normalize=False))
    assert result.tolist() == [0.25, -0.25]


def test_stereo_resample_preserves_interleaving() -> None:
    sample_rate = 8000
    frame_count = sample_rate
    interleaved = np.empty(frame_count * 2, dtype=np.float64)
    interleaved[0::2] = 1.0
    interleaved[1::2] = 2.0
    segment = _segment(interleaved, sample_rate=sample_rate, channels=2)
    result = preprocess(segment, PreprocessSettings(target_sr=4000, mono=False, normalize=False))
    assert result.size == frame_count
    matrix = result.reshape(-1, 2)
    interior = matrix[100:-100]
    assert np.allclose(interior[:, 0], 1.0, atol=0.01)
    assert np.allclose(interior[:, 1], 2.0, atol=0.01)


def test_non_finite_samples_are_rejected() -> None:
    segment = _segment([0.0, math.nan])
    with pytest.raises(ValueError, match="non-finite"):
        preprocess(segment, PreprocessSettings())


def test_mutated_empty_samples_are_rejected() -> None:
    mutable: list[float] = [0.5]
    segment = _segment(mutable)
    mutable.clear()
    with pytest.raises(ValueError, match="must not be empty"):
        preprocess(segment, PreprocessSettings())


def test_sample_count_must_be_divisible_by_channels() -> None:
    segment = _segment([1.0, 2.0, 3.0], channels=2)
    with pytest.raises(ValueError, match="divisible"):
        preprocess(segment, PreprocessSettings())


def test_two_dimensional_samples_are_flattened() -> None:
    segment = _segment(np.array([[0.0, 1.0]]))
    result = preprocess(segment, PreprocessSettings(normalize=False))
    assert result.tolist() == [0.0, 1.0]


def test_result_is_read_only() -> None:
    segment = _segment([0.5, -0.5])
    result = preprocess(segment, PreprocessSettings())
    assert result.flags.writeable is False


def test_build_context_uses_params() -> None:
    segment = _segment([0.5, -0.5], sample_rate=4)
    context = build_context(
        segment,
        profile="fast",
        params={"target_sr": 4, "mono": True, "normalize": False},
    )
    assert context.profile == "fast"
    assert context.params == {"target_sr": 4, "mono": True, "normalize": False}
    assert list(context.preprocessed) == [0.5, -0.5]


def test_build_context_accepts_explicit_settings() -> None:
    segment = _segment([0.5, -0.5])
    context = build_context(
        segment,
        profile="fast",
        params={"target_sr": 8},
        settings=PreprocessSettings(target_sr=4, normalize=False),
    )
    assert list(context.preprocessed) == [0.5, -0.5]
    assert context.sample_rate == 4
    assert context.params["target_sr"] == 4


def test_context_sample_rate_defaults_to_segment_rate() -> None:
    context = build_context(_segment([0.5, -0.5], sample_rate=16000), profile="test", params={})
    assert context.sample_rate == 16000


def test_context_sample_rate_falls_back_for_invalid_param() -> None:
    segment = _segment([0.5, -0.5], sample_rate=16000)
    context = AnalysisContext(
        segment=segment,
        preprocessed=segment.samples,
        params={"target_sr": 0},
        profile="test",
    )
    assert context.sample_rate == 16000


def test_build_context_rejects_empty_profile() -> None:
    segment = _segment([0.5])
    with pytest.raises(ValueError, match="profile"):
        build_context(segment, profile="")
