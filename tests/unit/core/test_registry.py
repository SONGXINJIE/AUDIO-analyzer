"""插件注册表测试。"""

from __future__ import annotations

import pytest

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    ConfigError,
    DecodeLimits,
    FeatureResult,
    PluginMeta,
)
from audio_analyzer.core.registry import PluginRegistry


class FakeExtractor:
    def __init__(
        self,
        name: str,
        *,
        provides: frozenset[str] | None = None,
        requires: frozenset[str] = frozenset(),
    ) -> None:
        self._meta = PluginMeta(
            name=name,
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=provides if provides is not None else frozenset({f"{name}.value"}),
            requires=requires,
        )

    @property
    def meta(self) -> PluginMeta:
        return self._meta

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        return FeatureResult(
            name=self._meta.name,
            plugin_version=self._meta.version,
            value=1.0,
            unit="unit",
            confidence=1.0,
            diagnostics={},
        )


class FakeCodec:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="codec",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"codec.decode"}),
        )

    def supports(self, suffix: str) -> bool:
        return suffix == ".wav"

    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment:
        raise NotImplementedError


class FakeReporter:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="reporter",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"reporter.render"}),
        )

    def render(self, result: AnalysisResult) -> str:
        return ""


class IncompletePlugin:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="incomplete",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"incomplete.value"}),
        )


def test_register_feature_extractor() -> None:
    registry = PluginRegistry()
    record = registry.register(FakeExtractor("a"))
    assert record.kind == "feature"
    assert record.meta.name == "a"
    assert len(registry) == 1
    assert "a" in registry
    assert "missing" not in registry
    assert registry.names() == ("a",)
    assert registry.feature_extractors() == (record,)


def test_register_codec_and_reporter() -> None:
    registry = PluginRegistry()
    codec = registry.register(FakeCodec())
    reporter = registry.register(FakeReporter())
    assert codec.kind == "codec"
    assert reporter.kind == "reporter"
    assert registry.codecs() == (codec,)
    assert registry.reporters() == (reporter,)
    assert registry.feature_extractors() == ()


def test_register_rejects_plugin_without_meta() -> None:
    registry = PluginRegistry()
    with pytest.raises(ConfigError, match="PluginMeta"):
        registry.register(object())


def test_register_rejects_incomplete_plugin() -> None:
    registry = PluginRegistry()
    with pytest.raises(ConfigError, match="does not implement"):
        registry.register(IncompletePlugin())


def test_register_rejects_duplicate_name() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a"))
    with pytest.raises(ConfigError, match="duplicate plugin name"):
        registry.register(FakeExtractor("a"))


def test_register_rejects_duplicate_capability() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a", provides=frozenset({"shared"})))
    with pytest.raises(ConfigError, match="already provided"):
        registry.register(FakeExtractor("b", provides=frozenset({"shared"})))


def test_freeze_prevents_registration() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a"))
    registry.freeze()
    assert registry.is_frozen is True
    registry.freeze()
    with pytest.raises(ConfigError, match="frozen"):
        registry.register(FakeExtractor("b"))


def test_resolve_order_includes_dependencies() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a"))
    registry.register(FakeExtractor("b", requires=frozenset({"a.value"})))
    order = registry.resolve_order(["b"])
    assert [record.meta.name for record in order] == ["a", "b"]
    assert [record.meta.name for record in registry.resolve_order()] == ["a", "b"]
    assert registry.resolve_order([]) == ()


def test_resolve_order_rejects_unknown_plugin() -> None:
    registry = PluginRegistry()
    with pytest.raises(ConfigError, match="unknown plugin"):
        registry.resolve_order(["missing"])


def test_freeze_rejects_missing_capability() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a", requires=frozenset({"missing.capability"})))
    with pytest.raises(ConfigError, match="missing capability"):
        registry.freeze()


def test_freeze_rejects_cycle() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a", requires=frozenset({"b.value"})))
    registry.register(FakeExtractor("b", requires=frozenset({"a.value"})))
    with pytest.raises(ConfigError, match="cyclic"):
        registry.freeze()


def test_self_cycle_is_rejected_by_metadata() -> None:
    # 自环在 PluginMeta 构造期即被拒绝，注册表不会再看到该依赖。
    with pytest.raises(ValueError, match="must not require capabilities it provides"):
        FakeExtractor("a", requires=frozenset({"a.value"}))


def test_capability_owner() -> None:
    registry = PluginRegistry()
    record = registry.register(FakeExtractor("a"))
    assert registry.capability_owner("a.value") is record
    assert registry.capability_owner("missing") is None


def test_register_all_returns_records() -> None:
    registry = PluginRegistry()
    records = registry.register_all([FakeExtractor("a"), FakeExtractor("b")])
    assert [record.meta.name for record in records] == ["a", "b"]
    assert len(registry) == 2


def test_register_all_rolls_back_on_failure() -> None:
    registry = PluginRegistry()
    with pytest.raises(ConfigError, match="already provided"):
        registry.register_all(
            [
                FakeExtractor("a", provides=frozenset({"shared"})),
                FakeExtractor("b", provides=frozenset({"shared"})),
            ]
        )
    assert len(registry) == 0


def test_discover_registers_and_freezes() -> None:
    registry = PluginRegistry()
    records = registry.discover(lambda: [FakeExtractor("a"), FakeExtractor("b")])
    assert [record.meta.name for record in records] == ["a", "b"]
    assert registry.is_frozen is True
    assert registry.names() == ("a", "b")


def test_get_and_find() -> None:
    registry = PluginRegistry()
    record = registry.register(FakeExtractor("a"))
    assert registry.get("a") is record
    assert registry.find("a") is record
    assert registry.find("missing") is None
