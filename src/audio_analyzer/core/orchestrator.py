"""分析编排器。

职责（设计规格 §6 / §7）：

- 依注册表的依赖顺序构造执行层级；同层无依赖插件在线程池并行。
- 单插件超时或插件级异常 → 降级 ``FeatureResult`` 并强制写入 warning。
- 输入级 / 系统级异常透传，不吞。
- 内容寻址缓存命中时跳过计算；只缓存 ``status="ok"`` 的结果。
- 聚合 ``AnalysisResult``，包含契约版本、插件版本、timings 与 warnings。

已知边界：

- ``FeatureExtractor.compute(ctx)`` 的协议只接收 ``AnalysisContext``，不接收
  上游特征结果。因此依赖 DAG 目前只保证执行顺序，不提供数据传递；需要数据
  依赖时应扩展协议，而不是在插件间共享可变状态。
- 未设置 ``plugin_timeout_s`` 时同层插件在线程池并行（默认快路径）；设置后
  整层交给独立子进程执行，超时即 terminate / kill，底层计算真正停止。
  隔离模式要求插件实例可 pickle，且插件不得再创建子进程。
"""

from __future__ import annotations

import concurrent.futures
import math
import pickle
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import cast

from ..contracts import (
    CONTRACT_VERSION,
    AnalysisContext,
    AnalysisResult,
    ConfigError,
    FeatureExtractor,
    FeatureResult,
    PluginError,
)
from .cache import PIPELINE_VERSION, FeatureCache, build_cache_key
from .errors import ErrorLevel, classify_exception, degraded_result, truncate_error_message
from .isolation import run_isolated_level
from .registry import PluginRecord, PluginRegistry


@dataclass(frozen=True, slots=True)
class OrchestratorSettings:
    """编排器参数。

    Attributes:
        max_workers: 同层并行线程数上限，必须为正。
        plugin_timeout_s: 单层插件等待上限（秒）；``None`` 表示不设超时并在线程
            池内执行。设置后整层改由子进程执行，超时即强制终止子进程。
    """

    max_workers: int = 3
    plugin_timeout_s: float | None = None

    def __post_init__(self) -> None:
        if not _is_positive_int(self.max_workers):
            raise ValueError("max_workers must be a positive integer")
        if self.plugin_timeout_s is not None and (
            not math.isfinite(self.plugin_timeout_s) or self.plugin_timeout_s <= 0
        ):
            raise ValueError("plugin_timeout_s must be a positive finite number or None")


class AnalysisOrchestrator:
    """基于注册表、缓存与线程池的同步分析编排器。"""

    def __init__(
        self,
        registry: PluginRegistry,
        *,
        cache: FeatureCache | None = None,
        settings: OrchestratorSettings | None = None,
    ) -> None:
        self._registry = registry
        self._cache = cache
        self._settings = settings if settings is not None else OrchestratorSettings()
        # 运行期注册表必须只读；未冻结时在这里完成加载期收口。
        if not registry.is_frozen:
            registry.freeze()

    def analyze(
        self,
        ctx: AnalysisContext,
        *,
        source: str,
        plugins: Iterable[str] | None = None,
    ) -> AnalysisResult:
        """执行一次分析并聚合结果。

        Args:
            ctx: 只读共享上下文。
            source: 输入文件标识，写入 ``AnalysisResult.source``。
            plugins: 要启用的特征插件名；``None`` 表示全部已注册特征插件。
                插件的能力依赖会被自动纳入执行顺序。

        Raises:
            ValueError: ``source`` 为空。
            ConfigError: 插件不存在、不是特征提取器、依赖缺失或成环。
            BaseException: 输入级 / 系统级异常按设计规格透传。
        """

        if not source:
            raise ValueError("source must not be empty")
        requested = self._resolve_requested(plugins)
        order = self._registry.resolve_order(requested)
        records = tuple(record for record in order if record.kind == "feature")
        # 把本次实际启用的特征集合交给插件层：高级频谱插件据此只计算被请求
        # 的分组；memo / params 保持不变，因此缓存与隔离行为不受影响。
        ctx = replace(ctx, feature_names=frozenset(record.meta.name for record in records))

        results: dict[str, FeatureResult] = {}
        warnings: list[str] = []
        timings: dict[str, float] = {}
        started = time.perf_counter()
        for level in self._levels(records):
            self._run_level(level, ctx, results, warnings, timings)
        timings["total"] = time.perf_counter() - started

        features = {name: results[name] for name in sorted(results)}
        return AnalysisResult(
            source=source,
            profile=ctx.profile,
            contract_version=CONTRACT_VERSION,
            features=features,
            timings=timings,
            warnings=tuple(warnings),
        )

    def _resolve_requested(self, plugins: Iterable[str] | None) -> tuple[str, ...]:
        if plugins is None:
            return tuple(record.meta.name for record in self._registry.feature_extractors())
        if isinstance(plugins, str):
            raise ConfigError("plugins must be an iterable of plugin names, not a string")
        requested = tuple(plugins)
        for name in requested:
            record = self._registry.get(name)
            if record.kind != "feature":
                raise ConfigError(f"plugin {name!r} is not a feature extractor")
        return requested

    def _levels(self, records: tuple[PluginRecord, ...]) -> tuple[tuple[PluginRecord, ...], ...]:
        """把已按拓扑序排列的特征插件划分为并行层级。

        依赖缺失与环已由 ``PluginRegistry.resolve_order`` 校验；这里只按拓扑序
        计算深度，避免重复实现 DAG 校验。
        """

        if not records:
            return ()
        depths: dict[str, int] = {}
        levels: dict[int, list[PluginRecord]] = {}
        for record in records:
            dependency_depths = [
                depths[owner.meta.name]
                for capability in record.meta.requires
                if (owner := self._registry.capability_owner(capability)) is not None and owner.meta.name in depths
            ]
            depth = max(dependency_depths, default=-1) + 1
            depths[record.meta.name] = depth
            levels.setdefault(depth, []).append(record)
        return tuple(tuple(sorted(levels[index], key=lambda item: item.meta.name)) for index in range(len(levels)))

    def _run_level(
        self,
        records: tuple[PluginRecord, ...],
        ctx: AnalysisContext,
        results: dict[str, FeatureResult],
        warnings: list[str],
        timings: dict[str, float],
    ) -> None:
        timeout_s = self._settings.plugin_timeout_s
        if timeout_s is not None:
            self._run_isolated_level(records, ctx, results, warnings, timings, timeout_s=timeout_s)
            return

        # 即使只有一个插件也走线程池，保持与隔离模式一致的执行语义。
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=min(self._settings.max_workers, len(records)))
        try:
            futures = {record.meta.name: executor.submit(self._compute_record, record, ctx) for record in records}
            for record in sorted(records, key=lambda item: item.meta.name):
                self._collect_future(record, futures[record.meta.name], results, warnings, timings)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _run_isolated_level(
        self,
        records: tuple[PluginRecord, ...],
        ctx: AnalysisContext,
        results: dict[str, FeatureResult],
        warnings: list[str],
        timings: dict[str, float],
        *,
        timeout_s: float,
    ) -> None:
        """在子进程中执行一层插件，超时后强制终止底层计算。

        缓存命中在父进程完成，未命中的插件才进入子进程；子进程返回后由父进程
        统一校验、写入缓存，保证缓存与线程模式行为一致。
        """

        pending: list[PluginRecord] = []
        cache_keys: dict[str, str | None] = {}
        for record in sorted(records, key=lambda item: item.meta.name):
            cache_key = self._cache_key(record, ctx)
            cache_keys[record.meta.name] = cache_key
            cached = self._cached_result(record, cache_key)
            if cached is not None:
                self._accept_result(record, cached, 0.0, results, warnings, timings)
            else:
                pending.append(record)
        if not pending:
            return

        payload = tuple((record.meta.name, cast("FeatureExtractor", record.plugin)) for record in pending)
        for name, plugin in payload:
            try:
                pickle.dumps(plugin)
            except Exception as exc:
                raise ConfigError(
                    f"plugin {name!r} cannot be process-isolated; remove router.timeout_s or make the plugin picklable"
                ) from exc

        outcome = run_isolated_level(
            ctx,
            payload,
            max_workers=self._settings.max_workers,
            timeout_s=timeout_s,
        )
        for record in pending:
            name = record.meta.name
            value = outcome.outcomes.get(name)
            if value is None:
                if outcome.timed_out:
                    error: BaseException = TimeoutError(f"plugin timed out after {timeout_s} seconds")
                elif outcome.exited_early:
                    error = RuntimeError("isolated worker exited before reporting a result")
                else:
                    error = RuntimeError("isolated worker did not report a result")
                self._record_failure(record, error, results, warnings, timings)
                continue
            if isinstance(value, BaseException):
                if self._must_propagate(value):
                    raise value
                self._record_failure(record, value, results, warnings, timings)
                continue
            try:
                self._validate_result(record, value)
            except PluginError as exc:
                self._record_failure(record, exc, results, warnings, timings)
                continue
            self._accept_result(record, value, outcome.elapsed.get(name, 0.0), results, warnings, timings)
            self._store_cache(cache_keys[name], value)

    def _collect_future(
        self,
        record: PluginRecord,
        future: concurrent.futures.Future[tuple[FeatureResult, float]],
        results: dict[str, FeatureResult],
        warnings: list[str],
        timings: dict[str, float],
    ) -> None:
        try:
            result, elapsed = future.result()
        except BaseException as exc:
            if self._must_propagate(exc):
                raise
            self._record_failure(record, exc, results, warnings, timings)
            return
        self._accept_result(record, result, elapsed, results, warnings, timings)

    def _compute_record(self, record: PluginRecord, ctx: AnalysisContext) -> tuple[FeatureResult, float]:
        plugin = cast("FeatureExtractor", record.plugin)
        cache_key = self._cache_key(record, ctx)
        cached = self._cached_result(record, cache_key)
        if cached is not None:
            return cached, 0.0

        started = time.perf_counter()
        result = plugin.compute(ctx)
        elapsed = time.perf_counter() - started
        self._validate_result(record, result)
        self._store_cache(cache_key, result)
        return result, elapsed

    def _cache_key(self, record: PluginRecord, ctx: AnalysisContext) -> str | None:
        if self._cache is None:
            return None
        return build_cache_key(
            source_hash=ctx.segment.source_hash,
            plugin_name=record.meta.name,
            plugin_version=record.meta.version,
            contract_version=CONTRACT_VERSION,
            pipeline_version=PIPELINE_VERSION,
            params=ctx.params,
        )

    def _cached_result(self, record: PluginRecord, cache_key: str | None) -> FeatureResult | None:
        if self._cache is None or cache_key is None:
            return None
        cached = self._cache.get(cache_key)
        if cached is not None and cached.name == record.meta.name:
            return cached
        return None

    def _store_cache(self, cache_key: str | None, result: FeatureResult) -> None:
        if self._cache is not None and cache_key is not None and result.status == "ok":
            self._cache.put(cache_key, result)

    @staticmethod
    def _validate_result(record: PluginRecord, result: object) -> None:
        """校验插件返回值的类型、名称与版本；失败抛 ``PluginError``。"""

        if not isinstance(result, FeatureResult):
            raise PluginError(
                record.meta.name,
                "compute",
                f"returned {type(result).__name__}, expected FeatureResult",
            )
        if result.name != record.meta.name:
            raise PluginError(
                record.meta.name,
                "compute",
                f"FeatureResult.name is {result.name!r}",
            )
        if result.plugin_version != record.meta.version:
            raise PluginError(
                record.meta.name,
                "compute",
                f"FeatureResult.plugin_version is {result.plugin_version!r}",
            )

    def _accept_result(
        self,
        record: PluginRecord,
        result: FeatureResult,
        elapsed: float,
        results: dict[str, FeatureResult],
        warnings: list[str],
        timings: dict[str, float],
    ) -> None:
        name = record.meta.name
        results[name] = result
        timings[name] = elapsed
        if result.status == "degraded":
            detail = result.diagnostics.get("error", "degraded result")
            warnings.append(f"{name}: {detail}")

    def _record_failure(
        self,
        record: PluginRecord,
        exc: BaseException,
        results: dict[str, FeatureResult],
        warnings: list[str],
        timings: dict[str, float],
    ) -> None:
        stage = exc.stage if isinstance(exc, PluginError) else "compute"
        name = record.meta.name
        results[name] = degraded_result(
            plugin_name=name,
            plugin_version=record.meta.version,
            exc=exc,
            stage=stage,
        )
        timings[name] = 0.0
        warnings.append(f"{name}: {truncate_error_message(exc)}")

    @staticmethod
    def _must_propagate(exc: BaseException) -> bool:
        return classify_exception(exc) in (ErrorLevel.INPUT, ErrorLevel.SYSTEM)


def _is_positive_int(value: object) -> bool:
    """运行时判定正整数，显式排除 ``bool``（它是 ``int`` 的子类）。"""

    return isinstance(value, int) and not isinstance(value, bool) and value > 0


__all__ = ["AnalysisOrchestrator", "OrchestratorSettings"]
