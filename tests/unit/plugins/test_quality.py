"""音质与噪声维度测试。"""

from __future__ import annotations

from typing import cast

import numpy as np
import pytest

from audio_analyzer.contracts import FeatureResult
from audio_analyzer.plugins.features.quality import QualityExtractor

from ._perceptual_utils import SAMPLE_RATE, make_context, sine_wave


def _value(result: FeatureResult) -> dict[str, object]:
    value = result.value
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def test_quality_meta() -> None:
    extractor = QualityExtractor()
    assert extractor.meta.name == "quality"
    assert extractor.meta.provides == frozenset({"quality.noise"})


def test_quality_pure_tone_has_high_spectral_snr() -> None:
    result = QualityExtractor().compute(make_context(sine_wave(440.0, duration_s=2.0)))
    values = _value(result)
    spectral_snr = values["spectral_snr_db"]
    assert isinstance(spectral_snr, float)
    assert spectral_snr > 60.0
    # 连续稳态信号没有可分离的噪声帧，时域 SNR 与噪声底应返回 None。
    assert values["snr_db"] is None
    assert values["noise_floor_dbfs"] is None
    assert values["clipping_ratio"] == 0.0
    assert values["silence_ratio"] == 0.0
    assert result.confidence == 1.0


def test_quality_tone_with_noise_has_lower_spectral_snr() -> None:
    rng = np.random.default_rng(0)
    noisy = sine_wave(440.0, duration_s=2.0) + 0.01 * rng.standard_normal(SAMPLE_RATE * 2)
    values = _value(QualityExtractor().compute(make_context(noisy)))
    spectral_snr = values["spectral_snr_db"]
    assert isinstance(spectral_snr, float)
    assert 20.0 < spectral_snr < 60.0


def test_quality_detects_noise_floor_with_quiet_tail() -> None:
    signal = np.concatenate(
        [
            sine_wave(440.0, duration_s=1.0, amplitude=0.5),
            np.zeros(SAMPLE_RATE),
        ]
    )
    values = _value(QualityExtractor().compute(make_context(signal)))
    noise_floor = values["noise_floor_dbfs"]
    assert isinstance(noise_floor, float)
    assert noise_floor < -60.0
    snr = values["snr_db"]
    assert isinstance(snr, float)
    assert snr >= 100.0
    silence_ratio = values["silence_ratio"]
    assert isinstance(silence_ratio, float)
    assert silence_ratio == pytest.approx(0.5, abs=0.1)


def test_quality_detects_clipping() -> None:
    tone = sine_wave(220.0, duration_s=1.0, amplitude=0.2)
    clipped = np.tile(np.asarray([1.0, -1.0]), SAMPLE_RATE // 2)
    signal = np.concatenate([clipped, tone])
    values = _value(QualityExtractor().compute(make_context(signal)))
    ratio = values["clipping_ratio"]
    assert isinstance(ratio, float)
    assert ratio == pytest.approx(0.5, abs=0.05)
    clipped_samples = values["clipped_samples"]
    assert isinstance(clipped_samples, int)
    assert clipped_samples > 0


def test_quality_silence_is_unmeasured() -> None:
    result = QualityExtractor().compute(make_context(np.zeros(SAMPLE_RATE * 2)))
    values = _value(result)
    assert values["snr_db"] is None
    assert values["spectral_snr_db"] is None
    assert values["noise_floor_dbfs"] == pytest.approx(-120.0)
    assert values["clipping_ratio"] == 0.0
    assert values["silence_ratio"] == pytest.approx(1.0)
    assert result.confidence == 0.0


def test_quality_white_noise_has_zero_spectral_snr() -> None:
    rng = np.random.default_rng(3)
    noise = rng.standard_normal(SAMPLE_RATE * 2)
    values = _value(QualityExtractor().compute(make_context(noise)))
    spectral_snr = values["spectral_snr_db"]
    assert isinstance(spectral_snr, float)
    assert spectral_snr < 10.0


def test_quality_rejects_invalid_params() -> None:
    with pytest.raises(ValueError, match="frame_ms"):
        QualityExtractor(frame_ms=0.0)
    with pytest.raises(ValueError, match="silence_threshold_dbfs"):
        QualityExtractor(silence_threshold_dbfs=1.0)
    with pytest.raises(ValueError, match="silence_threshold_dbfs"):
        QualityExtractor(silence_threshold_dbfs=-121.0)
    with pytest.raises(ValueError, match="clipping_threshold"):
        QualityExtractor(clipping_threshold=0.0)
    with pytest.raises(ValueError, match="clipping_threshold"):
        QualityExtractor(clipping_threshold=1.1)
