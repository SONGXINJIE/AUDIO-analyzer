"""核心层端到端集成测试：预处理 → 注册表 → 编排 → 缓存。"""

from __future__ import annotations

from pathlib import Path

import pytest

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AudioSegment,
    FeatureResult,
    PluginMeta,
)
from audio_analyzer.core import (
    AnalysisOrchestrator,
    FeatureCache,
    OrchestratorSettings,
    PluginRegistry,
    build_context,
)


class RmsExtractor:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="rms",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"loudness.rms"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = list(ctx.preprocessed)
        mean_square = sum(float(sample) ** 2 for sample in samples) / len(samples)
        return FeatureResult(
            name="rms",
            plugin_version="1.0.0",
            value=mean_square**0.5,
            unit="amplitude",
            confidence=1.0,
            diagnostics={"sample_count": str(len(samples))},
        )


class PeakExtractor:
    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="peak",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"loudness.peak"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        samples = list(ctx.preprocessed)
        return FeatureResult(
            name="peak",
            plugin_version="1.0.0",
            value=max(abs(float(sample)) for sample in samples),
            unit="amplitude",
            confidence=1.0,
            diagnostics={},
        )


def _segment(source_hash: str = "sha256:test") -> AudioSegment:
    return AudioSegment(
        samples=(0.5, -0.5, 0.25, -0.25),
        sample_rate=4,
        channels=1,
        duration_s=1.0,
        source_hash=source_hash,
    )


def test_core_pipeline_is_deterministic_and_cached(tmp_path: Path) -> None:
    context = build_context(
        _segment(),
        profile="test",
        params={"target_sr": 4, "mono": True, "normalize": False},
    )
    registry = PluginRegistry()
    registry.register(RmsExtractor())
    registry.register(PeakExtractor())
    cache = FeatureCache(tmp_path)
    orchestrator = AnalysisOrchestrator(
        registry,
        cache=cache,
        settings=OrchestratorSettings(max_workers=2),
    )

    first = orchestrator.analyze(context, source="track.wav")
    second = orchestrator.analyze(context, source="track.wav")

    assert list(first.features) == ["peak", "rms"]
    assert first.features["rms"].value == pytest.approx(0.39528470752104744)
    assert first.features["peak"].value == 0.5
    assert first.features["rms"].status == "ok"
    assert first.warnings == ()
    assert first.features == second.features
    assert cache.stats.hits == 2
    assert cache.stats.writes == 2


def test_cache_key_changes_when_source_hash_changes(tmp_path: Path) -> None:
    registry = PluginRegistry()
    registry.register(RmsExtractor())
    cache = FeatureCache(tmp_path)
    orchestrator = AnalysisOrchestrator(registry, cache=cache)

    first_context = build_context(_segment("sha256:first"), profile="test", params={"target_sr": 4})
    second_context = build_context(_segment("sha256:second"), profile="test", params={"target_sr": 4})
    orchestrator.analyze(first_context, source="track.wav")
    orchestrator.analyze(second_context, source="track.wav")

    assert cache.stats.hits == 0
    assert cache.stats.writes == 2
