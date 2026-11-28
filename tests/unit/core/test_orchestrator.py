"""分析编排器测试。"""

from __future__ import annotations

import math
import multiprocessing
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    ConfigError,
    FeatureResult,
    FeatureStatus,
    JsonScalar,
    PluginError,
    PluginMeta,
)
from audio_analyzer.core.cache import FeatureCache
from audio_analyzer.core.orchestrator import AnalysisOrchestrator, OrchestratorSettings
from audio_analyzer.core.registry import PluginRegistry


class FakeExtractor:
    def __init__(
        self,
        name: str,
        *,
        requires: frozenset[str] = frozenset(),
        value: float = 1.0,
        delay: float = 0.0,
        error: BaseException | None = None,
        status: FeatureStatus = "ok",
        result_name: str | None = None,
        result_version: str | None = None,
        result_override: object | None = None,
        order: list[str] | None = None,
        contexts: list[AnalysisContext] | None = None,
    ) -> None:
        self._meta = PluginMeta(
            name=name,
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({f"{name}.value"}),
            requires=requires,
        )
        self._value = value
        self._delay = delay
        self._error = error
        self._status = status
        self._result_name = result_name
        self._result_version = result_version
        self._result_override = result_override
        self._order = order
        self._contexts = contexts
        self.calls = 0

    @property
    def meta(self) -> PluginMeta:
        return self._meta

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        self.calls += 1
        if self._contexts is not None:
            self._contexts.append(ctx)
        if self._order is not None:
            self._order.append(self._meta.name)
        if self._delay:
            time.sleep(self._delay)
        if self._error is not None:
            raise self._error
        if self._result_override is not None:
            return cast("FeatureResult", self._result_override)
        return FeatureResult(
            name=self._result_name if self._result_name is not None else self._meta.name,
            plugin_version=self._result_version if self._result_version is not None else self._meta.version,
            value=self._value,
            unit="unit",
            confidence=1.0,
            diagnostics={},
            status=self._status,
        )


class HeartbeatExtractor:
    """持续写心跳文件，用于证明超时后底层任务确实被终止。"""

    def __init__(self, name: str, path: Path, *, duration_s: float) -> None:
        self._meta = PluginMeta(
            name=name,
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({f"{name}.value"}),
        )
        self._path = path
        self._duration_s = duration_s

    @property
    def meta(self) -> PluginMeta:
        return self._meta

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        deadline = time.monotonic() + self._duration_s
        while time.monotonic() < deadline:
            self._path.write_text(str(time.monotonic()), encoding="utf-8")
            time.sleep(0.02)
        raise AssertionError("heartbeat extractor should have been terminated")


class ExitingExtractor:
    """直接结束子进程，用于覆盖隔离工作进程提前退出的路径。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="exiting",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"exiting.value"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        os._exit(1)


class UnpicklableExtractor(FakeExtractor):
    """持有线程锁，无法 pickle，用于验证隔离模式的快速失败。"""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self._lock = threading.Lock()


class NamesExtractor:
    """把上下文看到的 ``feature_names`` 写入结果，用于验证跨进程注入。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="names",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"names.value"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        return FeatureResult(
            name="names",
            plugin_version="1.0.0",
            value=",".join(sorted(ctx.feature_names)),
            unit="text",
            confidence=1.0,
            diagnostics={},
            status="ok",
        )


class UnroundtrippableError(Exception):
    """pickle.dumps 成功，但 args 无法重建实例，用于覆盖异常回退路径。"""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(message)
        self.detail = detail


class UnroundtrippableErrorExtractor:
    """在 compute 内抛出无法往返序列化的异常；插件实例本身可 pickle。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="a",
            version="1.0.0",
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"a.value"}),
        )

    def compute(self, ctx: AnalysisContext) -> FeatureResult:
        raise UnroundtrippableError("boom", "detail")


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


def _context(*, params: Mapping[str, JsonScalar] | None = None) -> AnalysisContext:
    segment = AudioSegment(
        samples=(0.0, 0.5, -0.5),
        sample_rate=4,
        channels=1,
        duration_s=0.75,
        source_hash="sha256:test",
    )
    return AnalysisContext(
        segment=segment,
        preprocessed=segment.samples,
        params=params or {},
        profile="fast",
    )


def _orchestrator(
    *extractors: FakeExtractor,
    cache: FeatureCache | None = None,
    settings: OrchestratorSettings | None = None,
) -> AnalysisOrchestrator:
    registry = PluginRegistry()
    for extractor in extractors:
        registry.register(extractor)
    return AnalysisOrchestrator(registry, cache=cache, settings=settings)


def test_analyze_all_features() -> None:
    result = _orchestrator(FakeExtractor("a"), FakeExtractor("b")).analyze(_context(), source="track.wav")
    assert result.source == "track.wav"
    assert result.profile == "fast"
    assert result.contract_version == CONTRACT_VERSION
    assert list(result.features) == ["a", "b"]
    assert result.warnings == ()
    assert set(result.timings) == {"a", "b", "total"}
    assert all(value >= 0.0 for value in result.timings.values())


def test_analyze_selected_plugin() -> None:
    result = _orchestrator(FakeExtractor("a"), FakeExtractor("b")).analyze(
        _context(), source="track.wav", plugins=["b"]
    )
    assert list(result.features) == ["b"]


def test_analyze_injects_requested_feature_names() -> None:
    contexts: list[AnalysisContext] = []
    _orchestrator(FakeExtractor("a", contexts=contexts)).analyze(_context(), source="track.wav", plugins=["a"])
    assert [context.feature_names for context in contexts] == [frozenset({"a"})]


def test_analyze_injects_dependency_feature_names() -> None:
    contexts: list[AnalysisContext] = []
    _orchestrator(
        FakeExtractor("a", contexts=contexts),
        FakeExtractor("b", requires=frozenset({"a.value"}), contexts=contexts),
    ).analyze(_context(), source="track.wav", plugins=["b"])
    assert {context.feature_names for context in contexts} == {frozenset({"a", "b"})}


def test_feature_names_do_not_change_cache_key(tmp_path: Path) -> None:
    """同一插件在不同请求集合下必须命中同一缓存条目。"""

    extractor = FakeExtractor("a")
    orchestrator = _orchestrator(extractor, FakeExtractor("b"), cache=FeatureCache(tmp_path))
    orchestrator.analyze(_context(), source="track.wav", plugins=["a"])
    orchestrator.analyze(_context(), source="track.wav", plugins=["a", "b"])
    assert extractor.calls == 1


def test_analyze_empty_plugin_list() -> None:
    result = _orchestrator(FakeExtractor("a")).analyze(_context(), source="track.wav", plugins=[])
    assert result.features == {}
    assert result.warnings == ()
    assert set(result.timings) == {"total"}


def test_analyze_rejects_unknown_plugin() -> None:
    with pytest.raises(ConfigError, match="unknown plugin"):
        _orchestrator(FakeExtractor("a")).analyze(_context(), source="track.wav", plugins=["missing"])


def test_analyze_rejects_non_feature_plugin() -> None:
    registry = PluginRegistry()
    registry.register(FakeReporter())
    orchestrator = AnalysisOrchestrator(registry)
    with pytest.raises(ConfigError, match="not a feature extractor"):
        orchestrator.analyze(_context(), source="track.wav", plugins=["reporter"])


def test_analyze_rejects_string_plugins() -> None:
    with pytest.raises(ConfigError, match="not a string"):
        _orchestrator(FakeExtractor("a")).analyze(_context(), source="track.wav", plugins="a")


def test_analyze_rejects_empty_source() -> None:
    with pytest.raises(ValueError, match="source"):
        _orchestrator(FakeExtractor("a")).analyze(_context(), source="")


@pytest.mark.parametrize("max_workers", [0, -1, True])
def test_invalid_max_workers_is_rejected(max_workers: object) -> None:
    with pytest.raises(ValueError, match="max_workers"):
        OrchestratorSettings(max_workers=cast("int", max_workers))


@pytest.mark.parametrize("timeout", [0.0, -1.0, math.inf, math.nan])
def test_invalid_timeout_is_rejected(timeout: float) -> None:
    with pytest.raises(ValueError, match="plugin_timeout_s"):
        OrchestratorSettings(plugin_timeout_s=timeout)


def test_plugin_failure_degrades_and_keeps_others() -> None:
    result = _orchestrator(
        FakeExtractor("a", error=ValueError("boom")),
        FakeExtractor("b"),
    ).analyze(_context(), source="track.wav")
    assert result.features["a"].status == "degraded"
    assert result.features["a"].diagnostics["error"] == "boom"
    assert result.features["b"].status == "ok"
    assert result.warnings == ("a: boom",)


def test_plugin_error_preserves_stage() -> None:
    result = _orchestrator(
        FakeExtractor("a", error=PluginError("a", "compute", "boom")),
    ).analyze(_context(), source="track.wav")
    assert result.features["a"].status == "degraded"
    assert result.features["a"].diagnostics["stage"] == "compute"
    assert result.warnings == ("a: [a/compute] boom",)


def test_timeout_terminates_isolated_worker(tmp_path: Path) -> None:
    """超时必须真正终止子进程，而不只是让父进程停止等待。"""

    heartbeat = tmp_path / "heartbeat.txt"
    before = {child.pid for child in multiprocessing.active_children()}
    result = _orchestrator(
        HeartbeatExtractor("a", heartbeat, duration_s=15.0),
        settings=OrchestratorSettings(max_workers=1, plugin_timeout_s=3.0),
    ).analyze(_context(), source="track.wav")

    assert result.features["a"].status == "degraded"
    assert "timed out" in result.warnings[0]
    leaked = {child.pid for child in multiprocessing.active_children()} - before
    assert leaked == set()
    before_beat = heartbeat.read_text(encoding="utf-8")
    time.sleep(0.3)
    assert heartbeat.read_text(encoding="utf-8") == before_beat


def test_isolated_mode_keeps_finished_results_on_timeout(tmp_path: Path) -> None:
    """同层某个插件超时，不得丢弃已完成插件的结果。"""

    heartbeat = tmp_path / "heartbeat.txt"
    result = _orchestrator(
        FakeExtractor("fast"),
        HeartbeatExtractor("slow", heartbeat, duration_s=15.0),
        settings=OrchestratorSettings(max_workers=2, plugin_timeout_s=3.0),
    ).analyze(_context(), source="track.wav")

    assert result.features["fast"].status == "ok"
    assert result.features["fast"].value == 1.0
    assert result.features["slow"].status == "degraded"
    assert any("slow: plugin timed out" in warning for warning in result.warnings)


def test_isolated_mode_computes_results() -> None:
    from audio_analyzer.plugins.features.basic import PeakExtractor, RmsExtractor

    result = _orchestrator(
        RmsExtractor(),
        PeakExtractor(),
        settings=OrchestratorSettings(max_workers=2, plugin_timeout_s=30.0),
    ).analyze(_context(), source="track.wav")

    assert result.warnings == ()
    assert result.features["rms"].value == pytest.approx(math.sqrt((0.0 + 0.25 + 0.25) / 3))
    assert result.features["peak"].value == pytest.approx(0.5)
    assert set(result.timings) == {"peak", "rms", "total"}


def test_isolated_mode_receives_feature_names() -> None:
    result = _orchestrator(
        NamesExtractor(),
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    ).analyze(_context(), source="track.wav", plugins=["names"])

    assert result.features["names"].status == "ok"
    assert result.features["names"].value == "names"


def test_isolated_mode_preserves_advanced_plan() -> None:
    """plan 与 feature_names 必须可 pickle，且跨进程结果与线程模式一致。"""

    from audio_analyzer.plugins.features.spectral_advanced import MfccExtractor

    ctx = _context()
    threaded = _orchestrator(MfccExtractor()).analyze(ctx, source="track.wav", plugins=["mfcc"])
    isolated = _orchestrator(
        MfccExtractor(),
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    ).analyze(ctx, source="track.wav", plugins=["mfcc"])

    assert isolated.features["mfcc"].status == "ok"
    assert isolated.features["mfcc"].value == threaded.features["mfcc"].value


def test_isolated_mode_degrades_plugin_failure() -> None:
    result = _orchestrator(
        FakeExtractor("a", error=ValueError("boom")),
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    ).analyze(_context(), source="track.wav")

    assert result.features["a"].status == "degraded"
    assert result.features["a"].diagnostics["error"] == "boom"
    assert result.warnings == ("a: boom",)


def test_isolated_mode_propagates_input_error() -> None:
    with pytest.raises(ConfigError, match="bad config"):
        _orchestrator(
            FakeExtractor("a", error=ConfigError("bad config")),
            settings=OrchestratorSettings(plugin_timeout_s=30.0),
        ).analyze(_context(), source="track.wav")


def test_isolated_mode_propagates_system_exception() -> None:
    with pytest.raises(KeyboardInterrupt):
        _orchestrator(
            FakeExtractor("a", error=KeyboardInterrupt()),
            settings=OrchestratorSettings(plugin_timeout_s=30.0),
        ).analyze(_context(), source="track.wav")


def test_isolated_mode_rejects_unpicklable_plugin() -> None:
    with pytest.raises(ConfigError, match="cannot be process-isolated"):
        _orchestrator(
            UnpicklableExtractor("a"),
            settings=OrchestratorSettings(plugin_timeout_s=30.0),
        ).analyze(_context(), source="track.wav")


def test_isolated_mode_handles_unroundtrippable_exception() -> None:
    result = _orchestrator(
        UnroundtrippableErrorExtractor(),
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    ).analyze(_context(), source="track.wav")

    assert result.features["a"].status == "degraded"
    assert "UnroundtrippableError" in result.warnings[0]


def test_isolated_mode_reports_worker_exit() -> None:
    result = _orchestrator(
        ExitingExtractor(),
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    ).analyze(_context(), source="track.wav")

    assert result.features["exiting"].status == "degraded"
    assert "exited before reporting" in result.warnings[0]


def test_isolated_mode_validates_result_name() -> None:
    result = _orchestrator(
        FakeExtractor("a", result_name="other"),
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    ).analyze(_context(), source="track.wav")

    assert result.features["a"].status == "degraded"
    assert "FeatureResult.name" in result.warnings[0]


def test_isolated_mode_cache_hit_skips_worker(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    orchestrator = _orchestrator(
        FakeExtractor("a"),
        cache=cache,
        settings=OrchestratorSettings(plugin_timeout_s=30.0),
    )
    first = orchestrator.analyze(_context(), source="track.wav")
    second = orchestrator.analyze(_context(), source="track.wav")

    assert first.features == second.features
    assert cache.stats.hits == 1
    assert cache.stats.writes == 1


def test_system_exception_propagates() -> None:
    with pytest.raises(KeyboardInterrupt):
        _orchestrator(FakeExtractor("a", error=KeyboardInterrupt())).analyze(_context(), source="track.wav")


def test_input_exception_propagates() -> None:
    with pytest.raises(ConfigError):
        _orchestrator(FakeExtractor("a", error=ConfigError("bad config"))).analyze(_context(), source="track.wav")


def test_wrong_result_type_degrades() -> None:
    result = _orchestrator(FakeExtractor("a", result_override=object())).analyze(_context(), source="track.wav")
    assert result.features["a"].status == "degraded"
    assert "expected FeatureResult" in result.warnings[0]


def test_wrong_result_name_degrades() -> None:
    result = _orchestrator(FakeExtractor("a", result_name="other")).analyze(_context(), source="track.wav")
    assert result.features["a"].status == "degraded"
    assert "FeatureResult.name" in result.warnings[0]


def test_wrong_result_version_degrades() -> None:
    result = _orchestrator(FakeExtractor("a", result_version="9.9.9")).analyze(_context(), source="track.wav")
    assert result.features["a"].status == "degraded"
    assert "FeatureResult.plugin_version" in result.warnings[0]


def test_plugin_returned_degraded_result_adds_warning() -> None:
    result = _orchestrator(FakeExtractor("a", status="degraded")).analyze(_context(), source="track.wav")
    assert result.features["a"].status == "degraded"
    assert result.warnings == ("a: degraded result",)


def test_cache_hit_skips_compute(tmp_path: Path) -> None:
    extractor = FakeExtractor("a")
    cache = FeatureCache(tmp_path)
    orchestrator = _orchestrator(extractor, cache=cache)
    first = orchestrator.analyze(_context(), source="track.wav")
    second = orchestrator.analyze(_context(), source="track.wav")
    assert first.features == second.features
    assert first.warnings == second.warnings
    assert extractor.calls == 1
    assert cache.stats.hits == 1
    assert cache.stats.writes == 1


def test_degraded_result_is_not_cached(tmp_path: Path) -> None:
    extractor = FakeExtractor("a", error=ValueError("boom"))
    cache = FeatureCache(tmp_path)
    orchestrator = _orchestrator(extractor, cache=cache)
    orchestrator.analyze(_context(), source="track.wav")
    orchestrator.analyze(_context(), source="track.wav")
    assert extractor.calls == 2
    assert cache.stats.writes == 0


def test_cache_key_includes_params(tmp_path: Path) -> None:
    extractor = FakeExtractor("a")
    orchestrator = _orchestrator(extractor, cache=FeatureCache(tmp_path))
    orchestrator.analyze(_context(params={"target_sr": 4}), source="track.wav")
    orchestrator.analyze(_context(params={"target_sr": 8}), source="track.wav")
    assert extractor.calls == 2


def test_dependency_order_is_respected() -> None:
    order: list[str] = []
    first = FakeExtractor("a", order=order)
    second = FakeExtractor("b", requires=frozenset({"a.value"}), order=order)
    result = _orchestrator(first, second, settings=OrchestratorSettings(max_workers=1)).analyze(
        _context(), source="track.wav", plugins=["b"]
    )
    assert order == ["a", "b"]
    assert list(result.features) == ["a", "b"]


def test_missing_dependency_fails_on_construction() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a", requires=frozenset({"missing.value"})))
    with pytest.raises(ConfigError, match="missing capability"):
        AnalysisOrchestrator(registry)


def test_orchestrator_freezes_registry() -> None:
    registry = PluginRegistry()
    registry.register(FakeExtractor("a"))
    AnalysisOrchestrator(registry)
    assert registry.is_frozen is True
