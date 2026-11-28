"""WAV 编解码器测试。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from audio_analyzer.contracts import CONTRACT_VERSION, DecodeError, DecodeLimits
from audio_analyzer.plugins.codecs import WavCodec

ROOT = Path(__file__).resolve().parents[3]
TEST_AUDIO = ROOT / "test_audio.wav"


def _limits(*, max_bytes: int = 10 * 1024 * 1024, max_duration_s: float = 600.0) -> DecodeLimits:
    return DecodeLimits(max_bytes=max_bytes, max_duration_s=max_duration_s)


def test_meta_and_supports() -> None:
    codec = WavCodec()
    assert codec.meta.name == "wav_codec"
    assert codec.meta.contract_version == CONTRACT_VERSION
    assert codec.meta.provides == frozenset({"codec.wav"})
    assert codec.supports(".wav") is True
    assert codec.supports(".WAV") is True
    assert codec.supports(".mp3") is False
    assert codec.supports("") is False


def test_decode_fixture() -> None:
    segment = WavCodec().decode(str(TEST_AUDIO), _limits())
    expected_hash = "sha256:" + hashlib.sha256(TEST_AUDIO.read_bytes()).hexdigest()
    assert segment.sample_rate == 22050
    assert segment.channels == 1
    assert segment.duration_s == pytest.approx(2.0)
    assert len(segment.samples) == 44100
    assert segment.source_hash == expected_hash
    assert all(np.isfinite(np.asarray(segment.samples, dtype=np.float64)))
    assert np.asarray(segment.samples).flags.writeable is False


def test_decode_is_deterministic() -> None:
    codec = WavCodec()
    first = codec.decode(str(TEST_AUDIO), _limits())
    second = codec.decode(str(TEST_AUDIO), _limits())
    assert first.source_hash == second.source_hash
    assert tuple(first.samples) == tuple(second.samples)


def test_decode_stereo_fixture(tmp_path: Path) -> None:
    path = tmp_path / "stereo.wav"
    data = np.array([[0.1, -0.1], [0.2, -0.2], [0.3, -0.3]], dtype=np.float64)
    sf.write(path, data, 8000)
    segment = WavCodec().decode(str(path), _limits())
    assert segment.sample_rate == 8000
    assert segment.channels == 2
    assert len(segment.samples) == 6
    assert np.asarray(segment.samples).tolist() == pytest.approx([0.1, -0.1, 0.2, -0.2, 0.3, -0.3], abs=1e-4)


def test_decode_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DecodeError, match="cannot read"):
        WavCodec().decode(str(tmp_path / "missing.wav"), _limits())


def test_decode_unsupported_suffix(tmp_path: Path) -> None:
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"not audio")
    with pytest.raises(DecodeError, match="unsupported"):
        WavCodec().decode(str(path), _limits())


def test_decode_rejects_oversized_file() -> None:
    with pytest.raises(DecodeError, match="max_bytes"):
        WavCodec().decode(str(TEST_AUDIO), _limits(max_bytes=1))


def test_decode_rejects_overlong_audio() -> None:
    with pytest.raises(DecodeError, match="max_duration_s"):
        WavCodec().decode(str(TEST_AUDIO), _limits(max_duration_s=0.5))


def test_decode_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "broken.wav"
    path.write_bytes(b"not a wav file")
    with pytest.raises(DecodeError, match="cannot inspect"):
        WavCodec().decode(str(path), _limits())


def test_decode_directory_path(tmp_path: Path) -> None:
    path = tmp_path / "directory.wav"
    path.mkdir()
    with pytest.raises(DecodeError, match="cannot read"):
        WavCodec().decode(str(path), _limits())


def test_decode_rejects_non_finite_samples(tmp_path: Path) -> None:
    path = tmp_path / "nan.wav"
    sf.write(path, np.array([0.0, np.nan, 0.5], dtype=np.float64), 8000, subtype="FLOAT")
    with pytest.raises(DecodeError, match="non-finite"):
        WavCodec().decode(str(path), _limits())
