"""基于 PyAV 的容器解码器。

`libsndfile` 不支持 MP4 / M4A / AAC 容器，因此 `SoundFileCodec` 无法覆盖
``audio-test/`` 中大量 AAC 音频。本模块使用 PyAV（自带 FFmpeg 解码器）读取
音频流，补齐 ``.m4a`` / ``.m4b`` / ``.mp4`` / ``.aac`` / ``.mov``。

稳定性边界：

- 只解码第一条音频流，忽略视频 / 字幕流。
- 解码结果统一重排为交错布局的 float64，与 ``AudioSegment`` 约定一致。
- 文件大小、容器时长、解码后字节数与实际时长在读取过程中持续校验。
- 文件内容通过同一文件句柄分块计算 SHA-256，避免把整个容器读入内存。
- 解码失败、无音频流、参数突变或样本非有限值统一转换为 ``DecodeError``。
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, cast

import av
import numpy as np

from ...contracts import (
    CONTRACT_VERSION,
    AudioSegment,
    DecodeError,
    DecodeLimits,
    PluginMeta,
)

_PLUGIN_VERSION = "1.0.0"
_READ_CHUNK_BYTES = 1024 * 1024
# AAC 编码器延迟 / 填充会让实际解码样本略多于容器声明时长，预检留 1 秒余量。
_DURATION_HEADROOM_S = 1.0

AV_SUFFIXES: frozenset[str] = frozenset({".m4a", ".m4b", ".mp4", ".aac", ".mov"})


class AvCodec:
    """基于 PyAV 的多容器音频解码器。"""

    NAME: str = "av_codec"
    CAPABILITY: str = "codec.av"
    SUFFIXES: frozenset[str] = AV_SUFFIXES

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name=self.NAME,
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({self.CAPABILITY}),
        )

    def supports(self, suffix: str) -> bool:
        """判断扩展名是否受支持，大小写不敏感。"""

        return suffix.lower() in self.SUFFIXES

    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment:
        """读取并解码音频流。

        Raises:
            DecodeError: 文件缺失、后缀不支持、超过上限、容器损坏、无音频流
                或样本含非有限值。
        """

        file_path = Path(path)
        if file_path.suffix.lower() not in self.SUFFIXES:
            raise DecodeError(f"unsupported audio suffix: {file_path.suffix!r}")
        try:
            file_size = file_path.stat().st_size
        except OSError as exc:
            raise DecodeError(f"cannot read audio file: {path}") from exc
        if file_size > limits.max_bytes:
            raise DecodeError(f"file exceeds max_bytes: {file_size} > {limits.max_bytes}")

        try:
            handle = file_path.open("rb")
        except OSError as exc:
            raise DecodeError(f"cannot read audio file: {path}") from exc
        with handle:
            try:
                source_hash = f"sha256:{_hash_handle(handle, limits.max_bytes, path)}"
                handle.seek(0)
            except OSError as exc:
                raise DecodeError(f"cannot read audio file: {path}") from exc
            try:
                container = av.open(handle, mode="r")
            except (av.error.FFmpegError, OSError, ValueError) as exc:
                raise DecodeError(f"cannot open audio container: {path}") from exc
            with container:
                return _decode_container(container, path, source_hash, limits)


def _hash_handle(handle: BinaryIO, max_bytes: int, path: str) -> str:
    """分块计算 SHA-256，并校验实际读取字节数。"""

    hasher = hashlib.sha256()
    total = 0
    while True:
        chunk = handle.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise DecodeError(f"file exceeds max_bytes: {total} > {max_bytes}")
        hasher.update(chunk)
    if total == 0:
        raise DecodeError(f"audio file is empty: {path}")
    return hasher.hexdigest()


def _decode_container(
    container: av.container.InputContainer,
    path: str,
    source_hash: str,
    limits: DecodeLimits,
) -> AudioSegment:
    audio_streams = container.streams.audio
    if not audio_streams:
        raise DecodeError(f"audio container has no audio stream: {path}")
    stream = audio_streams[0]
    sample_rate = int(stream.codec_context.sample_rate)
    channels = int(stream.codec_context.channels)

    declared_duration = _declared_duration(container, stream)
    if declared_duration is not None and declared_duration > limits.max_duration_s + _DURATION_HEADROOM_S:
        raise DecodeError(f"audio duration exceeds max_duration_s: {declared_duration} > {limits.max_duration_s}")
    if declared_duration is not None and limits.max_decoded_bytes is not None and sample_rate > 0 and channels > 0:
        estimated_bytes = int((declared_duration + _DURATION_HEADROOM_S) * sample_rate * channels * 8)
        if estimated_bytes > limits.max_decoded_bytes:
            raise DecodeError(
                f"decoded audio exceeds max_decoded_bytes: ~{estimated_bytes} > {limits.max_decoded_bytes}"
            )

    try:
        frames = container.decode(stream)
        first = next(frames)
    except StopIteration as exc:
        raise DecodeError(f"audio stream contains no samples: {path}") from exc
    except av.error.FFmpegError as exc:
        raise DecodeError(f"cannot decode audio stream: {path}") from exc

    if sample_rate <= 0:
        sample_rate = int(first.sample_rate)
    if channels <= 0:
        channels = len(first.layout.channels)
    if sample_rate <= 0 or channels <= 0:
        raise DecodeError(f"audio stream has invalid parameters: {path}")

    chunks: list[np.ndarray] = []
    total_values = 0
    try:
        for frame in itertools.chain((first,), frames):
            if frame.sample_rate != sample_rate or len(frame.layout.channels) != channels:
                raise DecodeError(f"audio stream parameters change mid-stream: {path}")
            block = _frame_to_interleaved(frame)
            if block.size % channels != 0:
                raise DecodeError(f"decoded audio has invalid channel layout: {path}")
            chunks.append(block)
            total_values += block.size
            if limits.max_decoded_bytes is not None and total_values * 8 > limits.max_decoded_bytes:
                raise DecodeError(
                    f"decoded audio exceeds max_decoded_bytes: {total_values * 8} > {limits.max_decoded_bytes}"
                )
            duration = total_values / (sample_rate * channels)
            if duration > limits.max_duration_s:
                raise DecodeError(f"audio duration exceeds max_duration_s: {duration} > {limits.max_duration_s}")
    except av.error.FFmpegError as exc:
        raise DecodeError(f"cannot decode audio stream: {path}") from exc

    if not chunks:
        raise DecodeError(f"audio stream contains no samples: {path}")
    interleaved = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    samples = np.asarray(interleaved, dtype=np.float64)
    if not bool(np.all(np.isfinite(samples))):
        raise DecodeError("audio samples contain non-finite values")
    samples.setflags(write=False)

    duration_s = samples.size / (sample_rate * channels)
    return AudioSegment(
        samples=cast("Sequence[float]", samples),
        sample_rate=sample_rate,
        channels=channels,
        duration_s=duration_s,
        source_hash=source_hash,
    )


def _declared_duration(container: av.container.InputContainer, stream: av.AudioStream) -> float | None:
    if stream.duration is not None and stream.time_base is not None:
        return float(stream.duration * stream.time_base)
    if container.duration is not None:
        return float(container.duration) / av.time_base
    return None


def _frame_to_interleaved(frame: av.AudioFrame) -> np.ndarray:
    """把常见 FFmpeg 采样格式转换为交错 float32。

    支持平面 / 打包的 float、double、s16、s32、s64 与 u8。整数格式按位深
    归一化到 ``[-1, 1]``；u8 额外减去中点。未知格式直接拒绝，避免把原始
    整数幅度误当成浮点样本。
    """

    format_name = frame.format.name
    array = frame.to_ndarray()
    if format_name.startswith(("flt", "dbl")):
        scale, offset = 1.0, 0.0
    elif format_name.startswith("s16"):
        scale, offset = 1.0 / 32768.0, 0.0
    elif format_name.startswith("s32"):
        scale, offset = 1.0 / 2147483648.0, 0.0
    elif format_name.startswith("s64"):
        scale, offset = 1.0 / 9223372036854775808.0, 0.0
    elif format_name.startswith("u8"):
        scale, offset = 1.0 / 128.0, -1.0
    else:
        raise DecodeError(f"unsupported decoded sample format: {format_name!r}")

    values = np.asarray(array, dtype=np.float32) * np.float32(scale) + np.float32(offset)
    if format_name.endswith("p"):
        if values.ndim != 2 or values.shape[0] < 1:
            raise DecodeError(f"unsupported decoded audio layout: {values.shape!r}")
        return np.ascontiguousarray(values.T).reshape(-1)
    if values.ndim != 2 or values.shape[0] != 1:
        raise DecodeError(f"unsupported decoded audio layout: {values.shape!r}")
    return values.reshape(-1)
