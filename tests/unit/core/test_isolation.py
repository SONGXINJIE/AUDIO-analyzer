"""隔离执行后端：消息协议、超时与终止路径的单元测试。"""

from __future__ import annotations

import multiprocessing
import threading
from collections.abc import Sequence
from types import SimpleNamespace
from typing import cast

import pytest
from pytest_mock import MockerFixture

from audio_analyzer.contracts import (
    AnalysisContext,
    AudioSegment,
    FeatureExtractor,
    FeatureResult,
    PluginError,
)
from audio_analyzer.core import isolation
from audio_analyzer.core.isolation import (
    IsolatedLevelResult,
    _compute_one,
    _consume_message,
    _ErrorMessage,
    _OkMessage,
    _portable_exception,
    _terminate,
    run_isolated_level,
)

_PLUGIN = cast("FeatureExtractor", object())


def _context() -> AnalysisContext:
    segment = AudioSegment(
        samples=(0.0, 0.5),
        sample_rate=8000,
        channels=1,
        duration_s=2 / 8000,
        source_hash="sha256:test",
    )
    return AnalysisContext(segment=segment, preprocessed=segment.samples, params={}, profile="test")


def _feature(name: str = "rms") -> FeatureResult:
    return FeatureResult(
        name=name,
        plugin_version="1.0.0",
        value=0.5,
        unit="unit",
        confidence=0.5,
        diagnostics={},
    )


class _FakeProcess:
    def __init__(self, *, alive: bool = True, fail_start: bool = False) -> None:
        self.alive = alive
        self.fail_start = fail_start
        self.started = 0
        self.terminated = 0
        self.killed = 0
        self.joins: list[float | None] = []

    def start(self) -> None:
        self.started += 1
        if self.fail_start:
            raise RuntimeError("cannot spawn")

    def is_alive(self) -> bool:
        return self.alive

    def terminate(self) -> None:
        self.terminated += 1

    def kill(self) -> None:
        self.killed += 1

    def join(self, timeout: float | None = None) -> None:
        self.joins.append(timeout)


class _FakeConnection:
    def __init__(
        self,
        *,
        messages: Sequence[object] = (),
        polls: Sequence[bool] = (),
        error: BaseException | None = None,
    ) -> None:
        self.messages = list(messages)
        self.polls = list(polls)
        self.error = error
        self.closed = False

    def poll(self, timeout: float | None = None) -> bool:
        if self.polls:
            return self.polls.pop(0)
        return bool(self.messages)

    def recv(self) -> object:
        if self.error is not None:
            error, self.error = self.error, None
            raise error
        return self.messages.pop(0)

    def close(self) -> None:
        self.closed = True


def _install_fake_context(
    mocker: MockerFixture,
    process: _FakeProcess,
    parent: object,
    child: object,
) -> None:
    context = SimpleNamespace(
        Pipe=lambda duplex=False: (parent, child),
        Process=lambda *args, **kwargs: process,
    )
    mocker.patch.object(isolation.multiprocessing, "get_context", return_value=context)


def test_empty_plugins_returns_empty_result() -> None:
    result = run_isolated_level(
        _context(),
        (),
        max_workers=1,
        timeout_s=1.0,
    )
    assert result == IsolatedLevelResult(outcomes={}, elapsed={}, timed_out=False, exited_early=False)


def test_timeout_terminates_worker(mocker: MockerFixture) -> None:
    process = _FakeProcess()
    parent = _FakeConnection(polls=(False,))
    _install_fake_context(mocker, process, parent, _FakeConnection())

    result = run_isolated_level(
        _context(),
        (("rms", _PLUGIN),),
        max_workers=1,
        timeout_s=0.01,
    )

    assert result.timed_out is True
    assert result.exited_early is False
    assert result.outcomes == {}
    assert process.terminated == 1
    assert process.killed == 1
    assert parent.closed is True


def test_recv_error_marks_exited_early(mocker: MockerFixture) -> None:
    process = _FakeProcess()
    parent = _FakeConnection(polls=(True,), error=EOFError())
    _install_fake_context(mocker, process, parent, _FakeConnection())

    result = run_isolated_level(
        _context(),
        (("rms", _PLUGIN),),
        max_workers=1,
        timeout_s=1.0,
    )

    assert result.timed_out is False
    assert result.exited_early is True


def test_drain_collects_results_after_deadline(mocker: MockerFixture) -> None:
    process = _FakeProcess()
    parent = _FakeConnection(
        messages=(_OkMessage("rms", _feature(), 0.1), _OkMessage("peak", _feature("peak"), 0.2)),
        polls=(True, False, True, False),
    )
    _install_fake_context(mocker, process, parent, _FakeConnection())

    result = run_isolated_level(
        _context(),
        (("rms", _PLUGIN), ("peak", _PLUGIN)),
        max_workers=2,
        timeout_s=1.0,
    )

    assert set(result.outcomes) == {"rms", "peak"}
    assert result.elapsed["peak"] == pytest.approx(0.2)
    # 两个插件都已回传，即使主循环提前判定超时也不算超时。
    assert result.timed_out is False
    assert result.exited_early is False


def test_unexpected_message_raises(mocker: MockerFixture) -> None:
    process = _FakeProcess()
    parent = _FakeConnection(messages=(object(),))
    _install_fake_context(mocker, process, parent, _FakeConnection())

    with pytest.raises(RuntimeError, match="unexpected isolated worker message"):
        run_isolated_level(
            _context(),
            (("rms", _PLUGIN),),
            max_workers=1,
            timeout_s=1.0,
        )
    assert process.terminated == 1


def test_start_failure_closes_pipes(mocker: MockerFixture) -> None:
    process = _FakeProcess(fail_start=True)
    parent, child = multiprocessing.Pipe(duplex=False)
    _install_fake_context(mocker, process, parent, child)

    with pytest.raises(RuntimeError, match="cannot start isolated plugin worker"):
        run_isolated_level(
            _context(),
            (("rms", _PLUGIN),),
            max_workers=1,
            timeout_s=1.0,
        )

    assert parent.closed is True
    assert child.closed is True


def test_consume_message_rejects_duplicate_and_unknown_names() -> None:
    names = frozenset({"rms"})
    outcomes: dict[str, FeatureResult | BaseException] = {}
    elapsed: dict[str, float] = {}

    _consume_message(_OkMessage("rms", _feature(), 0.1), names, outcomes, elapsed)
    assert outcomes["rms"] == _feature()
    assert elapsed["rms"] == pytest.approx(0.1)

    with pytest.raises(RuntimeError, match="reported plugin twice"):
        _consume_message(_OkMessage("rms", _feature(), 0.1), names, outcomes, elapsed)
    with pytest.raises(RuntimeError, match="unknown plugin"):
        _consume_message(_ErrorMessage("peak", RuntimeError("boom")), names, {}, {})
    with pytest.raises(RuntimeError, match="unexpected isolated worker message"):
        _consume_message("not a message", names, {}, {})


def test_consume_message_records_error_message() -> None:
    names = frozenset({"rms"})
    outcomes: dict[str, FeatureResult | BaseException] = {}
    error = RuntimeError("boom")

    _consume_message(_ErrorMessage("rms", error), names, outcomes, {})

    assert outcomes["rms"] is error


def test_compute_one_rejects_non_feature_result() -> None:
    class _BadPlugin:
        def compute(self, ctx: AnalysisContext) -> FeatureResult:
            return cast("FeatureResult", "not a feature result")

    with pytest.raises(PluginError, match="expected FeatureResult"):
        _compute_one(
            "bad",
            cast("FeatureExtractor", _BadPlugin()),
            _context(),
        )


def test_portable_exception_returns_picklable_exception() -> None:
    error = ValueError("boom")
    assert _portable_exception("rms", error) is error


def test_portable_exception_falls_back_for_unpicklable_error() -> None:
    portable = _portable_exception("rms", RuntimeError(threading.Lock()))

    assert isinstance(portable, PluginError)
    assert portable.plugin == "rms"
    assert portable.stage == "compute"
    assert "RuntimeError" in str(portable)


def test_portable_exception_preserves_plugin_stage_on_fallback(mocker: MockerFixture) -> None:
    mocker.patch("audio_analyzer.core.isolation.pickle.loads", side_effect=TypeError("broken pickle"))
    original = PluginError("rms", "decode", "boom")

    portable = _portable_exception("rms", original)

    assert isinstance(portable, PluginError)
    assert portable.stage == "decode"


def test_terminate_escalates_to_kill() -> None:
    process = _FakeProcess(alive=True)

    _terminate(process)

    assert process.terminated == 1
    assert process.killed == 1
    assert len(process.joins) == 3


def test_terminate_skips_signals_when_process_already_exited() -> None:
    process = _FakeProcess(alive=False)

    _terminate(process)

    assert process.terminated == 0
    assert process.killed == 0
    # 自然退出后仍执行最后一次有界 join，确保回收子进程。
    assert process.joins == [isolation._NATURAL_EXIT_GRACE_S, isolation._KILL_GRACE_S]
