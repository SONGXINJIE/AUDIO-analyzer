"""WAV 编解码插件。

``WavCodec`` 复用 ``SoundFileCodec`` 的解码实现，只支持 ``.wav``。
"""

from __future__ import annotations

from .soundfile import SoundFileCodec


class WavCodec(SoundFileCodec):
    """WAV 解码器。"""

    NAME = "wav_codec"
    CAPABILITY = "codec.wav"
    SUFFIXES = frozenset({".wav"})


SUPPORTED_SUFFIXES = WavCodec.SUFFIXES

__all__ = ["SUPPORTED_SUFFIXES", "WavCodec"]
