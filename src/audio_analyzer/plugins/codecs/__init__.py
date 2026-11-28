"""编解码器插件公共入口。"""

from __future__ import annotations

from .avcodec import AV_SUFFIXES, AvCodec
from .soundfile import SOUNDFILE_SUFFIXES, SoundFileCodec
from .wav import SUPPORTED_SUFFIXES, WavCodec

__all__ = [
    "AV_SUFFIXES",
    "SOUNDFILE_SUFFIXES",
    "SUPPORTED_SUFFIXES",
    "AvCodec",
    "SoundFileCodec",
    "WavCodec",
]
