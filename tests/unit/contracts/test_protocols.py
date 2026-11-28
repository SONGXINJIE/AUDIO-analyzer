"""插件协议测试：runtime_checkable 结构兼容性判定。"""

from __future__ import annotations

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    Codec,
    DecodeLimits,
    FeatureExtractor,
    FeatureResult,
    PluginMeta,
    Reporter,
)


def _meta() -> PluginMeta:
    return PluginMeta(
        name="fake",
        version="1.0.0",
        contract_version=CONTRACT_VERSION,
        provides=frozenset({"fake"}),
    )


class _FakeCodec:
    @property
    def meta(self) -> PluginMeta:
        return _meta()

    def supports(self, suffix: str) -> bool:
        return suffix.lower() == ".wav"

    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment:
        raise NotImplementedError


class _FakeExtractor:
    @property
    def meta(self) -> PluginMeta:
        return _meta()

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        raise NotImplementedError


class _FakeReporter:
    @property
    def meta(self) -> PluginMeta:
        return _meta()

    def render(self, result: AnalysisResult) -> str:
        raise NotImplementedError


class _IncompleteCodec:
    @property
    def meta(self) -> PluginMeta:
        return _meta()


def test_codec_protocol_matches_complete_implementation() -> None:
    assert isinstance(_FakeCodec(), Codec)


def test_extractor_protocol_matches_complete_implementation() -> None:
    assert isinstance(_FakeExtractor(), FeatureExtractor)


def test_reporter_protocol_matches_complete_implementation() -> None:
    assert isinstance(_FakeReporter(), Reporter)


def test_protocol_rejects_incomplete_implementation() -> None:
    assert not isinstance(_IncompleteCodec(), Codec)


def test_protocol_rejects_unrelated_object() -> None:
    assert not isinstance(object(), Codec)
