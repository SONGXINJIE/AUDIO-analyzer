"""通用 soundfile 编解码器测试。"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from audio_analyzer.contracts import CONTRACT_VERSION, DecodeError, DecodeLimits
from audio_analyzer.plugins.codecs import SoundFileCodec

_SAMPLES = np.array([[0.1, -0.1], [0.2, -0.2], [0.3, -0.3]], dtype=np.float64)


def _limits(*, max_bytes: int = 10 * 1024 * 1024, max_duration_s: float = 600.0) -> DecodeLimits:
    return DecodeLimits(max_bytes=max_bytes, max_duration_s=max_duration_s)


def _write(tmp_path: Path, name: str, *, format_name: str, subtype: str) -> Path:
    path = tmp_path / name
    sf.write(path, _SAMPLES, 8000, format=format_name, subtype=subtype)
    return path


def test_meta_and_supports() -> None:
    codec = SoundFileCodec()
    assert codec.meta.name == "soundfile_codec"
    assert codec.meta.contract_version == CONTRACT_VERSION
    assert codec.meta.provides == frozenset({"codec.soundfile"})
    assert codec.supports(".flac") is True
    assert codec.supports(".OGG") is True
    assert codec.supports(".oga") is True
    assert codec.supports(".opus") is True
    assert codec.supports(".aiff") is True
    assert codec.supports(".aif") is True
    assert codec.supports(".mp3") is True
    assert codec.supports(".caf") is True
    assert codec.supports(".w64") is True
    assert codec.supports(".au") is True
    assert codec.supports(".snd") is True
    assert codec.supports(".voc") is True
    assert codec.supports(".wav") is False
    assert codec.supports(".m4a") is False


@pytest.mark.parametrize(
    ("name", "format_name", "subtype", "lossless"),
    [
        ("audio.flac", "FLAC", "PCM_16", True),
        ("audio.ogg", "OGG", "VORBIS", False),
        ("audio.oga", "OGG", "VORBIS", False),
        ("audio.opus", "OGG", "OPUS", False),
        ("audio.mp3", "MP3", "MPEG_LAYER_III", False),
        ("audio.aiff", "AIFF", "PCM_16", True),
        ("audio.caf", "CAF", "PCM_16", True),
        ("audio.w64", "W64", "PCM_16", True),
        ("audio.au", "AU", "PCM_16", True),
        ("audio.snd", "AU", "PCM_16", True),
        ("audio.voc", "VOC", "PCM_16", True),
    ],
)
def test_decode_supported_formats(
    tmp_path: Path,
    name: str,
    format_name: str,
    subtype: str,
    lossless: bool,
) -> None:
    path = _write(tmp_path, name, format_name=format_name, subtype=subtype)
    segment = SoundFileCodec().decode(str(path), _limits())
    assert segment.sample_rate == 8000
    assert segment.channels == 2
    assert len(segment.samples) == 6
    assert segment.duration_s == pytest.approx(3 / 8000)
    assert segment.source_hash == "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    assert np.asarray(segment.samples).flags.writeable is False
    if lossless:
        assert np.asarray(segment.samples).tolist() == pytest.approx(
            [0.1, -0.1, 0.2, -0.2, 0.3, -0.3],
            abs=1e-3,
        )
    else:
        # Vorbis 是有损格式，数值不保证与原始样本逐点一致。
        assert np.all(np.isfinite(np.asarray(segment.samples)))


def test_decode_rejects_wav_suffix(tmp_path: Path) -> None:
    path = tmp_path / "audio.wav"
    sf.write(path, _SAMPLES, 8000)
    with pytest.raises(DecodeError, match="unsupported audio suffix"):
        SoundFileCodec().decode(str(path), _limits())


def test_decode_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DecodeError, match="cannot read"):
        SoundFileCodec().decode(str(tmp_path / "missing.flac"), _limits())


def test_decode_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "broken.flac"
    path.write_bytes(b"not audio")
    with pytest.raises(DecodeError, match="cannot inspect"):
        SoundFileCodec().decode(str(path), _limits())


def test_decode_rejects_zero_frame_file(tmp_path: Path) -> None:
    # libsndfile 按内容而非后缀识别格式；零帧 WAV 头是合法容器但没有样本。
    header = (
        b"RIFF"
        + struct.pack("<I", 36)
        + b"WAVE"
        + b"fmt "
        + struct.pack("<I", 16)
        + struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
        + b"data"
        + struct.pack("<I", 0)
    )
    path = tmp_path / "empty.flac"
    path.write_bytes(header)
    with pytest.raises(DecodeError, match="no samples"):
        SoundFileCodec().decode(str(path), _limits())


def test_decode_rejects_truncated_mp3(tmp_path: Path) -> None:
    path = tmp_path / "truncated.mp3"
    samples = np.sin(2.0 * np.pi * 440.0 * np.arange(8000) / 8000)
    sf.write(path, samples, 8000, format="MP3", subtype="MPEG_LAYER_III")
    raw = path.read_bytes()
    path.write_bytes(raw[: len(raw) // 2])
    with pytest.raises(DecodeError, match=r"frame count mismatch|cannot"):
        SoundFileCodec().decode(str(path), _limits())


def test_decode_rejects_oversized_file(tmp_path: Path) -> None:
    path = _write(tmp_path, "audio.flac", format_name="FLAC", subtype="PCM_16")
    with pytest.raises(DecodeError, match="max_bytes"):
        SoundFileCodec().decode(str(path), _limits(max_bytes=1))


def test_decode_rejects_oversized_decoded_audio(tmp_path: Path) -> None:
    path = _write(tmp_path, "audio.flac", format_name="FLAC", subtype="PCM_16")
    limits = DecodeLimits(max_bytes=10 * 1024 * 1024, max_duration_s=600.0, max_decoded_bytes=1)
    with pytest.raises(DecodeError, match="max_decoded_bytes"):
        SoundFileCodec().decode(str(path), limits)


def test_decode_rejects_overlong_audio(tmp_path: Path) -> None:
    path = _write(tmp_path, "audio.flac", format_name="FLAC", subtype="PCM_16")
    with pytest.raises(DecodeError, match="max_duration_s"):
        SoundFileCodec().decode(str(path), _limits(max_duration_s=0.0001))
