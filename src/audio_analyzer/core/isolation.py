"""带硬超时的进程隔离执行后端。

Python 线程无法被强制终止（G-12）：``ThreadPoolExecutor`` 的 ``cancel`` 只能
阻止未开始的任务，已运行的任务会继续占用 CPU / 内存。本模块在启用
``plugin_timeout_s`` 时把整层插件交给独立的子进程执行，超时后
``terminate()`` / ``kill()`` 子进程，底层计算真正停止；子进程每完成一个插件
就立即回传结果，因此未超时的插件结果不会因同层某个插件卡死而丢失。

设计约束：

- 子进程通过 ``spawn`` 启动，避免多线程父进程使用 ``fork`` 的不安全问题。
- 子进程是 daemon：父进程正常退出或抛异常时由 multiprocessing 清理；父进程被
  强制杀死时不保证回收。
- 子进程内部仍用线程池按 ``max_workers`` 并行；插件需要是模块级可 pickle
  对象，否则编排器在启动前抛 ``ConfigError``。
- 子进程不得再创建子进程（daemon 进程限制）。
- 进程间只传递 ``AnalysisContext`` 与 ``FeatureResult``，不传递 ``memo``；
  频谱摘要等派生缓存只在单个子进程内共享。
"""

from __future__ import annotations

import concurrent.futures
import multiprocessing
import pickle
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from multiprocessing.connection import Connection
from typing import Protocol, cast

from ..contracts import AnalysisContext, FeatureExtractor, FeatureResult, PluginError
from .errors import truncate_error_message

# 正常完成后等待子进程自行退出；随后 terminate，仍存活则升级为 kill。
_NATURAL_EXIT_GRACE_S = 0.2
_TERMINATE_GRACE_S = 1.0
_KILL_GRACE_S = 1.0

# recv() 在管道关闭或消息损坏时抛出这些异常；MemoryError 不在其中，必须透传。
_RECV_ERRORS = (EOFError, OSError, pickle.UnpicklingError, TypeError, AttributeError)


class _ProcessHandle(Protocol):
    """``multiprocessing.Process`` 的最小结构协议，避免依赖私有基类。"""

    def start(self) -> None: ...

    def is_alive(self) -> bool: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def join(self, timeout: float | None = None) -> None: ...


@dataclass(frozen=True, slots=True)
class _OkMessage:
    name: str
    result: FeatureResult
    elapsed: float


@dataclass(frozen=True, slots=True)
class _ErrorMessage:
    name: str
    error: BaseException


@dataclass(frozen=True, slots=True)
class IsolatedLevelResult:
    """一次隔离执行的产出。

    Attributes:
        outcomes: 插件名到 ``FeatureResult`` 或异常对象的映射；缺失表示未回传。
        elapsed: 成功插件的计算耗时（秒）。
        timed_out: 是否因达到层级上限而终止子进程。
        exited_early: 子进程是否在回传全部结果前退出。
    """

    outcomes: Mapping[str, FeatureResult | BaseException]
    elapsed: Mapping[str, float]
    timed_out: bool
    exited_early: bool


def run_isolated_level(
    ctx: AnalysisContext,
    plugins: Sequence[tuple[str, FeatureExtractor]],
    *,
    max_workers: int,
    timeout_s: float,
) -> IsolatedLevelResult:
    """在子进程中执行一层插件，超时后强制终止。

    Args:
        ctx: 只读共享上下文；``memo`` 不会传入子进程。
        plugins: ``(插件名, 插件实例)`` 序列，实例必须可 pickle。
        max_workers: 子进程内的并行线程上限。
        timeout_s: 层级等待上限（秒），必须为正有限数。

    Raises:
        RuntimeError: 子进程无法启动或回传了违反协议的消息。
    """

    names = frozenset(name for name, _ in plugins)
    if not plugins:
        return IsolatedLevelResult(outcomes={}, elapsed={}, timed_out=False, exited_early=False)

    method = multiprocessing.get_context("spawn")
    # params 在契约层已限定为 JSON 标量；转成普通 dict 保证可 pickle，
    # memo 只属于父进程的派生缓存，不跨进程传输。
    child_context = replace(ctx, memo={}, params=dict(ctx.params))
    parent_connection, child_connection = method.Pipe(duplex=False)
    process = cast(
        "_ProcessHandle",
        method.Process(
            target=_level_worker,
            args=(child_context, tuple(plugins), max_workers, child_connection),
            name="audio-analyzer-plugin-level",
            daemon=True,
        ),
    )
    try:
        process.start()
    except Exception as exc:
        # start() 会在此刻序列化 args；上下文或插件不可 pickle 时同样落到这里，
        # 必须关闭管道后再抛错，避免句柄泄漏。
        parent_connection.close()
        child_connection.close()
        raise RuntimeError("cannot start isolated plugin worker") from exc
    child_connection.close()

    outcomes: dict[str, FeatureResult | BaseException] = {}
    elapsed: dict[str, float] = {}
    deadline = time.monotonic() + timeout_s
    deadline_reached = False
    exited_early = False
    try:
        while len(outcomes) < len(names):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                deadline_reached = True
                break
            if not parent_connection.poll(remaining):
                deadline_reached = True
                break
            try:
                message = cast("object", parent_connection.recv())
            except _RECV_ERRORS:
                exited_early = True
                break
            _consume_message(message, names, outcomes, elapsed)
        if len(outcomes) < len(names):
            # 截止时间前排空管道，避免丢弃已完成插件的结果。
            while len(outcomes) < len(names):
                try:
                    if not parent_connection.poll(0.0):
                        break
                    message = cast("object", parent_connection.recv())
                except _RECV_ERRORS:
                    exited_early = True
                    break
                _consume_message(message, names, outcomes, elapsed)
    finally:
        _terminate(process)
        parent_connection.close()

    missing = any(name not in outcomes for name in names)
    return IsolatedLevelResult(
        outcomes=outcomes,
        elapsed=elapsed,
        timed_out=missing and deadline_reached and not exited_early,
        exited_early=missing and exited_early,
    )


def _consume_message(
    message: object,
    names: frozenset[str],
    outcomes: dict[str, FeatureResult | BaseException],
    elapsed: dict[str, float],
) -> None:
    """处理一条子进程消息。

    Raises:
        RuntimeError: 消息类型或插件名不符合内部协议。
    """

    if isinstance(message, _OkMessage):
        name = message.name
        _require_known_name(name, names, outcomes)
        outcomes[name] = message.result
        elapsed[name] = message.elapsed
        return
    if isinstance(message, _ErrorMessage):
        name = message.name
        _require_known_name(name, names, outcomes)
        outcomes[name] = message.error
        return
    raise RuntimeError(f"unexpected isolated worker message: {type(message).__name__}")


def _require_known_name(name: str, names: frozenset[str], outcomes: Mapping[str, object]) -> None:
    if name not in names:
        raise RuntimeError(f"isolated worker reported unknown plugin: {name!r}")
    if name in outcomes:
        raise RuntimeError(f"isolated worker reported plugin twice: {name!r}")


def _level_worker(
    ctx: AnalysisContext,
    plugins: tuple[tuple[str, FeatureExtractor], ...],
    max_workers: int,
    connection: Connection,
) -> None:
    """子进程入口：并行计算一层插件并流式回传结果。"""

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(plugins)))
    names_by_future: dict[concurrent.futures.Future[tuple[FeatureResult, float]], str] = {}
    try:
        for name, plugin in plugins:
            names_by_future[executor.submit(_compute_one, name, plugin, ctx)] = name
        for future in concurrent.futures.as_completed(names_by_future):
            name = names_by_future[future]
            try:
                result, elapsed = future.result()
            except BaseException as exc:
                connection.send(_ErrorMessage(name=name, error=_portable_exception(name, exc)))
            else:
                connection.send(_OkMessage(name=name, result=result, elapsed=elapsed))
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        connection.close()


def _compute_one(name: str, plugin: FeatureExtractor, ctx: AnalysisContext) -> tuple[FeatureResult, float]:
    started = time.perf_counter()
    result = plugin.compute(ctx)
    elapsed = time.perf_counter() - started
    # 非 FeatureResult 可能不可 pickle；在子进程内先转成 PluginError，
    # 保证父进程仍能收到明确的降级原因。
    if not isinstance(result, FeatureResult):
        raise PluginError(name, "compute", f"returned {type(result).__name__}, expected FeatureResult")
    return result, elapsed


def _portable_exception(name: str, exc: BaseException) -> BaseException:
    """把异常转换为可 pickle 的对象；无法往返序列化时回退为 ``PluginError``。

    只检查 ``dumps`` 不够：某些自定义异常的 ``args`` 无法重建实例
    （例如构造函数需要额外参数），必须在子进程内做一次完整往返。
    """

    try:
        restored = pickle.loads(pickle.dumps(exc))
        if not isinstance(restored, BaseException):
            raise TypeError("exception did not round-trip to BaseException")
    except Exception:
        stage = exc.stage if isinstance(exc, PluginError) else "compute"
        return PluginError(name, stage, f"{type(exc).__name__}: {truncate_error_message(exc)}")
    return exc


def _terminate(process: _ProcessHandle) -> None:
    """结束子进程：先等自然退出，再 terminate，最后升级为 kill。"""

    process.join(_NATURAL_EXIT_GRACE_S)
    if process.is_alive():
        process.terminate()
        process.join(_TERMINATE_GRACE_S)
    if process.is_alive():
        process.kill()
    process.join(_KILL_GRACE_S)


__all__ = ["IsolatedLevelResult", "run_isolated_level"]
