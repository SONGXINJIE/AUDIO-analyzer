"""感知维度测试共享的信号与上下文构造器。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from audio_analyzer.contracts import AnalysisContext, AudioSegment, JsonScalar

SAMPLE_RATE = 22050


def make_segment(
    samples: Sequence[float] | np.ndarray,
    *,
    channels: int = 1,
    sample_rate: int = SAMPLE_RATE,
) -> AudioSegment:
    values = np.asarray(samples, dtype=np.float64).reshape(-1)
    return AudioSegment(
        samples=values,
        sample_rate=sample_rate,
        channels=channels,
        duration_s=values.size / sample_rate / channels,
        source_hash="sha256:test",
    )


def make_context(
    samples: Sequence[float] | np.ndarray,
    *,
    channels: int = 1,
    sample_rate: int = SAMPLE_RATE,
    preprocessed: Sequence[float] | np.ndarray | None = None,
    params: Mapping[str, JsonScalar] | None = None,
) -> AnalysisContext:
    segment = make_segment(samples, channels=channels, sample_rate=sample_rate)
    if preprocessed is not None:
        processed = preprocessed
    elif channels == 1:
        processed = segment.samples
    else:
        matrix = np.asarray(segment.samples, dtype=np.float64).reshape(-1, channels)
        processed = matrix.mean(axis=1)
    merged: dict[str, JsonScalar] = {
        "target_sr": sample_rate,
        "mono": True,
        "normalize": False,
    }
    if params is not None:
        merged.update(params)
    return AnalysisContext(
        segment=segment,
        preprocessed=processed,
        params=merged,
        profile="test",
    )


def sine_wave(
    frequency_hz: float = 440.0,
    *,
    duration_s: float = 2.0,
    amplitude: float = 0.5,
    sample_rate: int = SAMPLE_RATE,
    phase: float = 0.0,
) -> np.ndarray:
    times = np.arange(int(duration_s * sample_rate), dtype=np.float64) / sample_rate
    return amplitude * np.sin(2.0 * np.pi * frequency_hz * times + phase)


def click_track(
    bpm: float = 120.0,
    *,
    duration_s: float = 2.0,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    samples = np.zeros(int(duration_s * sample_rate), dtype=np.float64)
    interval = 60.0 / bpm
    index = 0
    while index * interval < duration_s:
        start = round(index * interval * sample_rate)
        samples[start : start + 64] = 1.0
        index += 1
    return samples


def stereo_pair(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    return np.stack([left, right], axis=1).reshape(-1)


__all__ = [
    "SAMPLE_RATE",
    "click_track",
    "make_context",
    "make_segment",
    "sine_wave",
    "stereo_pair",
]
