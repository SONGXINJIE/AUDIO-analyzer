"""音高与调性维度：调性识别、基频与谐波性。

调性使用共享 chroma 摘要与 Krumhansl-Schmuckler 调性轮廓相关；基频使用
归一化自相关（ACF）逐帧估计，并以帧 RMS 与自相关峰值做清浊判决。谐波性
定义为谐波频带幅度占总幅度的比例。所有帧级处理按 256 帧分块，峰值内存有界。
"""

from __future__ import annotations

import math

import numpy as np
from scipy.fft import irfft, rfft

from ...contracts import CONTRACT_VERSION, AnalysisContext, FeatureResult, JsonValue, PluginMeta
from .basic import DEFAULT_HOP_LENGTH, DEFAULT_N_FFT, _SpectralExtractor, _SpectralSummary
from .spectral_advanced import (
    _CHROMA_BINS,
    DEFAULT_CHROMA_FMAX_HZ,
    DEFAULT_CHROMA_FMIN_HZ,
    DEFAULT_CHROMA_TUNING_HZ,
    _compute_chroma,
)

_PLUGIN_VERSION = "1.0.0"
_EPS = 1e-12
_FRAME_BLOCK = 256
_SILENCE_RMS = 1e-3
DEFAULT_MIN_F0_HZ = 55.0
DEFAULT_MAX_F0_HZ = 2000.0
DEFAULT_VOICING_THRESHOLD = 0.3

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_MAJOR_PROFILE = np.asarray(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
_MINOR_PROFILE = np.asarray(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)


class TonalityExtractor(_SpectralExtractor):
    """调性、基频与谐波性。"""

    def __init__(
        self,
        *,
        fmin_hz: float = DEFAULT_CHROMA_FMIN_HZ,
        fmax_hz: float = DEFAULT_CHROMA_FMAX_HZ,
        tuning_hz: float = DEFAULT_CHROMA_TUNING_HZ,
        min_f0_hz: float = DEFAULT_MIN_F0_HZ,
        max_f0_hz: float = DEFAULT_MAX_F0_HZ,
        voicing_threshold: float = DEFAULT_VOICING_THRESHOLD,
        n_fft: int = DEFAULT_N_FFT,
        hop_length: int = DEFAULT_HOP_LENGTH,
    ) -> None:
        super().__init__(n_fft=n_fft, hop_length=hop_length)
        if not math.isfinite(fmin_hz) or fmin_hz < 0.0:
            raise ValueError("fmin_hz must be a non-negative finite number")
        if not math.isfinite(fmax_hz) or fmax_hz <= fmin_hz:
            raise ValueError("fmax_hz must be greater than fmin_hz")
        if not math.isfinite(tuning_hz) or tuning_hz <= 0.0:
            raise ValueError("tuning_hz must be a positive finite number")
        if not math.isfinite(min_f0_hz) or not math.isfinite(max_f0_hz) or not 0.0 < min_f0_hz < max_f0_hz:
            raise ValueError("min_f0_hz and max_f0_hz must satisfy 0 < min_f0_hz < max_f0_hz")
        if not math.isfinite(voicing_threshold) or not 0.0 < voicing_threshold < 1.0:
            raise ValueError("voicing_threshold must be in (0, 1)")
        self._fmin_hz = fmin_hz
        self._fmax_hz = fmax_hz
        self._tuning_hz = tuning_hz
        self._min_f0_hz = min_f0_hz
        self._max_f0_hz = max_f0_hz
        self._voicing_threshold = voicing_threshold

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="tonality",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"pitch.tonality"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        summary = self._summary(ctx)
        diagnostics = self._diagnostics(summary.frame_count)
        diagnostics.update(
            {
                "algorithm": "chroma_krumhansl+acf_f0",
                "tuning_hz": f"{self._tuning_hz:g}",
                "fmin_hz": f"{self._fmin_hz:g}",
                "fmax_hz": f"{min(self._fmax_hz, summary.sample_rate / 2.0):g}",
                "min_f0_hz": f"{self._min_f0_hz:g}",
                "max_f0_hz": f"{self._max_f0_hz:g}",
                "voicing_threshold": f"{self._voicing_threshold:g}",
            }
        )
        if summary.total <= 0.0:
            diagnostics["silent"] = "true"
            return self._result_dict(
                key=None,
                key_confidence=None,
                f0_median=None,
                f0_std=None,
                voiced_ratio=0.0,
                harmonic_ratio=None,
                confidence=0.0,
                diagnostics=diagnostics,
            )

        chroma_key = f"chroma:{self._fmin_hz:.12g}:{self._fmax_hz:.12g}:{self._tuning_hz:.12g}"
        chroma = np.asarray(
            summary.group(
                chroma_key,
                lambda: _compute_chroma(summary, self._fmin_hz, self._fmax_hz, self._tuning_hz),
            ),
            dtype=np.float64,
        )
        key, key_confidence = _estimate_key(chroma)
        f0_median, f0_std, voiced_ratio, harmonic_ratio = _estimate_pitch(
            summary,
            self._min_f0_hz,
            self._max_f0_hz,
            self._voicing_threshold,
        )
        if key is not None and f0_median is not None:
            confidence = 1.0
        elif key is not None or f0_median is not None:
            confidence = 0.6
        else:
            confidence = 0.0
        return self._result_dict(
            key=key,
            key_confidence=key_confidence,
            f0_median=f0_median,
            f0_std=f0_std,
            voiced_ratio=voiced_ratio,
            harmonic_ratio=harmonic_ratio,
            confidence=confidence,
            diagnostics=diagnostics,
        )

    def _result_dict(
        self,
        *,
        key: str | None,
        key_confidence: float | None,
        f0_median: float | None,
        f0_std: float | None,
        voiced_ratio: float,
        harmonic_ratio: float | None,
        confidence: float,
        diagnostics: dict[str, str],
    ) -> FeatureResult:
        value: dict[str, JsonValue] = {
            "key": key,
            "key_confidence": key_confidence,
            "f0_median_hz": f0_median,
            "f0_std_hz": f0_std,
            "voiced_ratio": voiced_ratio,
            "harmonic_ratio": harmonic_ratio,
        }
        return FeatureResult(
            name=self.meta.name,
            plugin_version=self.meta.version,
            value=value,
            unit="mixed",
            confidence=confidence,
            diagnostics=diagnostics,
        )


def _estimate_key(chroma: np.ndarray) -> tuple[str | None, float | None]:
    if chroma.size != _CHROMA_BINS:
        return None, None
    total = float(np.sum(chroma))
    if total <= _EPS or float(np.std(chroma)) <= _EPS:
        return None, None
    centered = chroma - float(np.mean(chroma))
    norm = float(np.linalg.norm(centered))
    if norm <= _EPS:
        return None, None
    best_label: str | None = None
    best_correlation = -math.inf
    for root in range(_CHROMA_BINS):
        for mode, profile in (("major", _MAJOR_PROFILE), ("minor", _MINOR_PROFILE)):
            rotated = np.roll(profile, root)
            rotated_centered = rotated - float(np.mean(rotated))
            denominator = norm * float(np.linalg.norm(rotated_centered))
            if denominator <= _EPS:
                continue
            correlation = float(np.dot(centered, rotated_centered) / denominator)
            if correlation > best_correlation:
                best_correlation = correlation
                best_label = f"{_NOTE_NAMES[root]} {mode}"
    if best_label is None or not math.isfinite(best_correlation):
        return None, None
    return best_label, max(0.0, min(1.0, best_correlation))


def _estimate_pitch(
    summary: _SpectralSummary,
    min_f0_hz: float,
    max_f0_hz: float,
    voicing_threshold: float,
) -> tuple[float | None, float | None, float, float | None]:
    sample_rate = summary.sample_rate
    n_fft = summary.n_fft
    hop_length = summary.hop_length
    lag_min = max(1, round(sample_rate / max_f0_hz))
    lag_max = min(n_fft - 1, round(sample_rate / min_f0_hz))
    if lag_max <= lag_min:
        return None, None, 0.0, None

    samples = summary.samples
    if samples.size < n_fft:
        frames = np.zeros((1, n_fft), dtype=np.float64)
        frames[0, : samples.size] = samples
    else:
        frames = np.lib.stride_tricks.sliding_window_view(samples, n_fft)[::hop_length]
    frame_count = int(frames.shape[0])
    if frame_count == 0:
        return None, None, 0.0, None

    window = summary.window
    f0_values: list[float] = []
    harmonic_ratios: list[float] = []
    for start in range(0, frame_count, _FRAME_BLOCK):
        block = frames[start : start + _FRAME_BLOCK]
        windowed = np.asarray(block, dtype=np.float64) * window
        spectrum = rfft(windowed, n=2 * n_fft, axis=1)
        power = np.abs(spectrum) ** 2
        autocorrelation = irfft(power, n=2 * n_fft, axis=1)[:, :n_fft]
        magnitudes = np.abs(spectrum)
        block_rms = np.sqrt(np.mean(windowed * windowed, axis=1))
        for index in range(windowed.shape[0]):
            if block_rms[index] < _SILENCE_RMS or autocorrelation[index, 0] <= _EPS:
                continue
            normalized = autocorrelation[index] / autocorrelation[index, 0]
            region = normalized[lag_min : lag_max + 1]
            relative = int(np.argmax(region))
            peak = float(region[relative])
            if peak < voicing_threshold:
                continue
            lag = lag_min + relative
            refined_lag = float(lag)
            if 0 < lag < n_fft - 1:
                left, center, right = normalized[lag - 1], normalized[lag], normalized[lag + 1]
                denominator = left - 2.0 * center + right
                if abs(denominator) > _EPS:
                    refined_lag = lag + 0.5 * (left - right) / denominator
            if refined_lag <= 0.0:
                continue
            f0 = sample_rate / refined_lag
            if not (min_f0_hz <= f0 <= max_f0_hz) or not math.isfinite(f0):
                continue
            f0_values.append(float(f0))
            harmonic_ratios.append(_harmonic_ratio(magnitudes[index], f0, sample_rate, 2 * n_fft))

    if not f0_values:
        return None, None, 0.0, None
    values = np.asarray(f0_values, dtype=np.float64)
    harmonic = float(np.mean(harmonic_ratios)) if harmonic_ratios else None
    return (
        float(np.median(values)),
        float(np.std(values)),
        float(values.size / frame_count),
        harmonic,
    )


def _harmonic_ratio(magnitudes: np.ndarray, f0_hz: float, sample_rate: int, fft_size: int) -> float:
    total = float(np.sum(magnitudes))
    if total <= _EPS:
        return 0.0
    bin_width = sample_rate / fft_size
    if f0_hz <= 0.0 or bin_width <= 0.0:
        return 0.0
    max_harmonic = int((sample_rate / 2.0) / f0_hz)
    if max_harmonic <= 0:
        return 0.0
    harmonic_energy = 0.0
    for harmonic in range(1, max_harmonic + 1):
        center = round(harmonic * f0_hz / bin_width)
        if center >= magnitudes.size:
            break
        low = max(0, center - 1)
        high = min(magnitudes.size, center + 2)
        harmonic_energy += float(np.sum(magnitudes[low:high]))
    return max(0.0, min(1.0, harmonic_energy / total))


__all__ = [
    "DEFAULT_MAX_F0_HZ",
    "DEFAULT_MIN_F0_HZ",
    "DEFAULT_VOICING_THRESHOLD",
    "TonalityExtractor",
]
