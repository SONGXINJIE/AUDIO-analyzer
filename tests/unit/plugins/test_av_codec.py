"""PyAV 容器解码器测试：真实 AAC 编码 / 解码、格式转换与上限校验。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np
import pytest

from audio_analyzer.contracts import DecodeError, DecodeLimits
from audio_analyzer.plugins.codecs import AV_SUFFIXES, AvCodec
from audio_analyzer.plugins.codecs.avcodec import (
    _declared_duration,
    _decode_container,
    _frame_to_interleaved,
)

_SAMPLE_RATE = 8000


def _encode_m4a(path: Path, samples: np.ndarray, *, sample_rate: int = _SAMPLE_RATE) -> None:
    channels = samples.shape[0]
    layout = "mono" if channels == 1 else "stereo"
    with av.open(str(path), mode="w", format="mp4") as container:
        stream = container.add_stream("aac", rate=sample_rate)
        stream.layout = layout
        frame = av.AudioFrame.from_ndarray(
            np.ascontiguousarray(samples, dtype=np.float32),
            format="fltp",
            layout=layout,
        )
        frame.sample_rate = sample_rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _sine(*, duration_s: float = 1.0, channels: int = 1) -> np.ndarray:
    times = np.arange(int(_SAMPLE_RATE * duration_s), dtype=np.float32) / _SAMPLE_RATE
    mono = (0.5 * np.sin(2.0 * np.pi * 440.0 * times)).astype(np.float32)
    return np.tile(mono, (channels, 1))


def _limits(
    *,
    max_bytes: int = 10 * 1024 * 1024,
    max_duration_s: float = 60.0,
    max_decoded_bytes: int | None = 100 * 1024 * 1024,
) -> DecodeLimits:
    return DecodeLimits(
        max_bytes=max_bytes,
        max_duration_s=max_duration_s,
        max_decoded_bytes=max_decoded_bytes,
    )


def test_av_suffixes_and_meta() -> None:
    codec = AvCodec()
    assert codec.meta.name == "av_codec"
    assert codec.meta.provides == frozenset({"codec.av"})
    assert codec.meta.version == "1.0.0"
    for suffix in AV_SUFFIXES:
        assert codec.supports(suffix.upper())
    assert not codec.supports(".mp3")
    assert not codec.supports(".flac")


def test_decode_m4a_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "tone.m4a"
    _encode_m4a(path, _sine(duration_s=1.0))
    segment = AvCodec().decode(str(path), _limits())
    assert segment.sample_rate == _SAMPLE_RATE
    assert segment.channels == 1
    assert 0.9 <= segment.duration_s <= 1.3
    assert len(segment.samples) > 0
    assert np.all(np.isfinite(np.asarray(segment.samples)))
    assert segment.source_hash == f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def test_decode_stereo_m4a(tmp_path: Path) -> None:
    path = tmp_path / "stereo.m4a"
    _encode_m4a(path, _sine(duration_s=1.0, channels=2))
    segment = AvCodec().decode(str(path), _limits())
    assert segment.sample_rate == _SAMPLE_RATE
    assert segment.channels == 2
    assert len(segment.samples) % 2 == 0


def test_decode_rejects_unsupported_suffix(tmp_path: Path) -> None:
    path = tmp_path / "tone.mp3"
    path.write_bytes(b"not really an mp3")
    with pytest.raises(DecodeError, match="unsupported audio suffix"):
        AvCodec().decode(str(path), _limits())


def test_decode_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DecodeError, match="cannot read audio file"):
        AvCodec().decode(str(tmp_path / "missing.m4a"), _limits())


def test_decode_rejects_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "empty.m4a"
    path.write_bytes(b"")
    with pytest.raises(DecodeError, match="empty"):
        AvCodec().decode(str(path), _limits())


def test_decode_rejects_corrupt_container(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.m4a"
    path.write_bytes(b"this is not an mp4 container")
    with pytest.raises(DecodeError, match="cannot open audio container"):
        AvCodec().decode(str(path), _limits())


def test_decode_enforces_max_bytes(tmp_path: Path) -> None:
    path = tmp_path / "tone.m4a"
    _encode_m4a(path, _sine())
    with pytest.raises(DecodeError, match="max_bytes"):
        AvCodec().decode(str(path), _limits(max_bytes=16))


def test_decode_enforces_max_duration(tmp_path: Path) -> None:
    path = tmp_path / "tone.m4a"
    _encode_m4a(path, _sine())
    with pytest.raises(DecodeError, match="max_duration_s"):
        AvCodec().decode(str(path), _limits(max_duration_s=0.1))


def test_decode_enforces_max_decoded_bytes(tmp_path: Path) -> None:
    path = tmp_path / "tone.m4a"
    _encode_m4a(path, _sine())
    with pytest.raises(DecodeError, match="max_decoded_bytes"):
        AvCodec().decode(str(path), _limits(max_decoded_bytes=1024))


def test_decode_rejects_video_only_container(tmp_path: Path) -> None:
    path = tmp_path / "video.mp4"
    with av.open(str(path), mode="w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=1)
        stream.width = 16
        stream.height = 16
        stream.pix_fmt = "yuv420p"
        frame = av.VideoFrame(16, 16, "yuv420p")
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    with pytest.raises(DecodeError, match="no audio stream"):
        AvCodec().decode(str(path), _limits())


def test_frame_conversion_planar_float() -> None:
    planar = np.asarray([[0.5, -0.5, 0.25], [0.1, -0.1, 0.2]], dtype=np.float32)
    frame = av.AudioFrame.from_ndarray(planar, format="fltp", layout="stereo")
    values = _frame_to_interleaved(frame)
    assert values.tolist() == pytest.approx([0.5, 0.1, -0.5, -0.1, 0.25, 0.2])


def test_frame_conversion_packed_s16() -> None:
    packed = np.asarray([[16384, -16384, 8192, -8192]], dtype=np.int16)
    frame = av.AudioFrame.from_ndarray(packed, format="s16", layout="stereo")
    values = _frame_to_interleaved(frame)
    assert values.tolist() == pytest.approx([0.5, -0.5, 0.25, -0.25])


class _FakeFormat:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeLayout:
    def __init__(self, channels: int) -> None:
        self.channels = ["channel"] * channels


class _FakeFrame:
    """仅实现 ``_frame_to_interleaved`` 与参数校验所需的最小接口。"""

    def __init__(
        self,
        array: np.ndarray,
        *,
        format_name: str = "flt",
        sample_rate: int = _SAMPLE_RATE,
        channels: int = 1,
    ) -> None:
        self._array = array
        self.format = _FakeFormat(format_name)
        self.sample_rate = sample_rate
        self.layout = _FakeLayout(channels)

    def to_ndarray(self) -> np.ndarray:
        return self._array


class _FakeStream:
    def __init__(self, *, sample_rate: int = _SAMPLE_RATE, channels: int = 1) -> None:
        self.codec_context = SimpleNamespace(sample_rate=sample_rate, channels=channels)
        self.duration: int | None = None
        self.time_base: object | None = None


class _FakeContainer:
    def __init__(self, stream: _FakeStream | None, frames: list[_FakeFrame]) -> None:
        self.streams = SimpleNamespace(audio=[] if stream is None else [stream])
        self.duration: int | None = None
        self._frames = frames

    def decode(self, stream: object) -> object:
        return iter(self._frames)


def _frame_array(values: list[float]) -> np.ndarray:
    return np.asarray([values], dtype=np.float32)


def test_frame_conversion_planar_packed_float_round_trip() -> None:
    array = _frame_array([0.5, -0.5])
    values = _frame_to_interleaved(_FakeFrame(array, format_name="flt"))
    assert values.tolist() == pytest.approx([0.5, -0.5])


def test_frame_conversion_packed_s32() -> None:
    array = np.asarray([[1073741824, -1073741824]], dtype=np.int32)
    values = _frame_to_interleaved(_FakeFrame(array, format_name="s32"))
    assert values.tolist() == pytest.approx([0.5, -0.5])


def test_frame_conversion_packed_s64() -> None:
    array = np.asarray([[2**62, -(2**62)]], dtype=np.int64)
    values = _frame_to_interleaved(_FakeFrame(array, format_name="s64"))
    assert values.tolist() == pytest.approx([0.5, -0.5])


def test_frame_conversion_packed_u8() -> None:
    array = np.asarray([[192, 64]], dtype=np.uint8)
    values = _frame_to_interleaved(_FakeFrame(array, format_name="u8"))
    assert values.tolist() == pytest.approx([0.5, -0.5])


def test_frame_conversion_rejects_unknown_format() -> None:
    with pytest.raises(DecodeError, match="unsupported decoded sample format"):
        _frame_to_interleaved(_FakeFrame(_frame_array([0.0]), format_name="s24"))


def test_frame_conversion_rejects_invalid_planar_layout() -> None:
    with pytest.raises(DecodeError, match="unsupported decoded audio layout"):
        _frame_to_interleaved(_FakeFrame(np.asarray([0.5], dtype=np.float32), format_name="fltp"))


def test_frame_conversion_rejects_invalid_packed_layout() -> None:
    array = np.asarray([[0.5, -0.5], [0.1, -0.1]], dtype=np.float32)
    with pytest.raises(DecodeError, match="unsupported decoded audio layout"):
        _frame_to_interleaved(_FakeFrame(array, format_name="flt"))


def test_decode_container_rejects_parameter_change() -> None:
    frames = [
        _FakeFrame(_frame_array([0.5, -0.5]), sample_rate=8000),
        _FakeFrame(_frame_array([0.5, -0.5]), sample_rate=16000),
    ]
    container = _FakeContainer(_FakeStream(), frames)

    with pytest.raises(DecodeError, match="parameters change mid-stream"):
        _decode_container(container, "tone.m4a", "sha256:test", _limits())


def test_decode_container_rejects_no_samples() -> None:
    container = _FakeContainer(_FakeStream(), [])

    with pytest.raises(DecodeError, match="contains no samples"):
        _decode_container(container, "tone.m4a", "sha256:test", _limits())


def test_decode_container_rejects_invalid_stream_parameters() -> None:
    frame = _FakeFrame(_frame_array([0.5]), sample_rate=0, channels=0)
    container = _FakeContainer(_FakeStream(sample_rate=0, channels=0), [frame])

    with pytest.raises(DecodeError, match="invalid parameters"):
        _decode_container(container, "tone.m4a", "sha256:test", _limits())


def test_decode_container_enforces_bytes_while_decoding() -> None:
    frame = _FakeFrame(_frame_array([0.5] * 8))
    container = _FakeContainer(_FakeStream(), [frame])

    with pytest.raises(DecodeError, match="max_decoded_bytes"):
        _decode_container(
            container,
            "tone.m4a",
            "sha256:test",
            _limits(max_decoded_bytes=8),
        )


def test_decode_container_enforces_duration_while_decoding() -> None:
    frame = _FakeFrame(_frame_array([0.5] * 8000))
    container = _FakeContainer(_FakeStream(), [frame])

    with pytest.raises(DecodeError, match="max_duration_s"):
        _decode_container(
            container,
            "tone.m4a",
            "sha256:test",
            _limits(max_duration_s=0.5),
        )


def test_decode_container_rejects_non_finite_samples() -> None:
    frame = _FakeFrame(_frame_array([np.nan]))
    container = _FakeContainer(_FakeStream(), [frame])

    with pytest.raises(DecodeError, match="non-finite"):
        _decode_container(container, "tone.m4a", "sha256:test", _limits())


def test_declared_duration_falls_back_to_container_duration() -> None:
    container = SimpleNamespace(duration=2 * av.time_base)
    stream = SimpleNamespace(duration=None, time_base=None)

    assert _declared_duration(container, stream) == pytest.approx(2.0)


def test_declared_duration_returns_none_without_metadata() -> None:
    container = SimpleNamespace(duration=None)
    stream = SimpleNamespace(duration=None, time_base=None)

    assert _declared_duration(container, stream) is None
