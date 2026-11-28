"""基于 ``soundfile`` 的通用音频编解码器。

``SoundFileCodec`` 负责 FLAC / OGG Vorbis / Ogg Opus / MP3 / AIFF / CAF / W64 /
AU / VOC；``WavCodec`` 继承同一实现，只把支持后缀收窄到 ``.wav``。解码前校验
大小 / 时长，解码后校验有限值与帧数一致性，并计算内容哈希作为 ``source_hash``。
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, cast

import numpy as np
import soundfile as sf

from ...contracts import (
    CONTRACT_VERSION,
    AudioSegment,
    DecodeError,
    DecodeLimits,
    PluginMeta,
)

_PLUGIN_VERSION = "1.0.0"
SOUNDFILE_SUFFIXES: frozenset[str] = frozenset(
    {
        ".flac",
        ".ogg",
        ".oga",
        ".opus",
        ".mp3",
        ".aiff",
        ".aif",
        ".caf",
        ".w64",
        ".au",
        ".snd",
        ".voc",
    }
)


class _SoundFileHandle(Protocol):
    """``soundfile.SoundFile`` 的最小结构协议，避免依赖其私有类型。"""

    frames: int
    samplerate: int
    channels: int

    def read(self, *, dtype: str, always_2d: bool) -> object: ...

    def close(self) -> None: ...


class SoundFileCodec:
    """基于 ``soundfile`` 的多格式解码器。

    子类通过覆盖 ``NAME`` / ``CAPABILITY`` / ``SUFFIXES`` 定义具体插件。
    """

    NAME: str = "soundfile_codec"
    CAPABILITY: str = "codec.soundfile"
    SUFFIXES: frozenset[str] = SOUNDFILE_SUFFIXES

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
        """读取并解码音频文件。

        Raises:
            DecodeError: 文件缺失、后缀不支持、超过大小 / 时长上限、内容损坏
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
            raw = file_path.read_bytes()
        except OSError as exc:
            raise DecodeError(f"cannot read audio file: {path}") from exc
        if len(raw) > limits.max_bytes:
            raise DecodeError(f"file exceeds max_bytes: {len(raw)} > {limits.max_bytes}")

        source_hash = f"sha256:{hashlib.sha256(raw).hexdigest()}"

        try:
            handle = cast("_SoundFileHandle", sf.SoundFile(io.BytesIO(raw)))
        except (OSError, sf.LibsndfileError) as exc:
            raise DecodeError(f"cannot inspect audio file: {path}") from exc
        try:
            expected_frames = handle.frames
            sample_rate = handle.samplerate
            if expected_frames <= 0:
                raise DecodeError("audio file contains no samples")
            if sample_rate <= 0:
                raise DecodeError("audio file has invalid sample rate")
            if handle.channels <= 0:
                raise DecodeError("audio file has invalid channel count")
            decoded_bytes = expected_frames * handle.channels * 8
            if limits.max_decoded_bytes is not None and decoded_bytes > limits.max_decoded_bytes:
                raise DecodeError(
                    f"decoded audio exceeds max_decoded_bytes: {decoded_bytes} > {limits.max_decoded_bytes}"
                )
            duration = expected_frames / sample_rate
            if duration > limits.max_duration_s:
                raise DecodeError(f"audio duration exceeds max_duration_s: {duration} > {limits.max_duration_s}")

            try:
                data = cast("np.ndarray", handle.read(dtype="float64", always_2d=True))
            except (OSError, sf.LibsndfileError) as exc:
                raise DecodeError(f"cannot decode audio file: {path}") from exc
        finally:
            handle.close()

        if data.ndim != 2:
            raise DecodeError("decoded audio has unexpected shape")
        frames, channels = data.shape
        if frames <= 0:
            raise DecodeError("audio file contains no samples")
        if frames != expected_frames:
            raise DecodeError(f"decoded frame count mismatch: {frames} != {expected_frames}")

        samples = np.ascontiguousarray(data.reshape(-1), dtype=np.float64)
        if not bool(np.all(np.isfinite(samples))):
            raise DecodeError("audio samples contain non-finite values")
        samples.setflags(write=False)

        return AudioSegment(
            samples=cast("Sequence[float]", samples),
            sample_rate=int(sample_rate),
            channels=int(channels),
            duration_s=frames / sample_rate,
            source_hash=source_hash,
        )


__all__ = ["SOUNDFILE_SUFFIXES", "SoundFileCodec"]
