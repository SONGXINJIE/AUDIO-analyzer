"""音频分析 CLI。

提供 ``audio-analyzer analyze`` 命令：解码受支持格式的音频、按 profile 执行
预处理、调用特征插件、可选使用内容寻址缓存，并输出 JSON 或 Markdown。

支持一次分析多个输入文件，并可通过 ``--output`` 写入文件；批量 JSON 输出为
数组，Markdown 以 ``---`` 分隔。单个输入保持原有的单个对象输出。

CLI 适配层不 import 具体插件模块：插件通过 ``create_cli(plugin_source)`` 注入，
报告器按能力名从注册表选择。组合根位于 ``audio_analyzer.composition``。
profile 由 ``adapters/cli/config.py`` 加载，显式 CLI 参数优先于 profile。

退出码约定：全部成功 0；任一输入级错误 2（已成功的文件仍会输出）；系统级
``KeyboardInterrupt`` 130、``MemoryError`` 1、其他未预期异常 1。
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import json
import os
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, cast

import click

from ... import __version__
from ...contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisResult,
    BatchReporter,
    Codec,
    ConfigError,
    DecodeError,
    DecodeLimits,
    JsonScalar,
    Reporter,
)
from ...core import (
    PIPELINE_VERSION,
    AnalysisOrchestrator,
    AnalysisResultCache,
    FeatureCache,
    OrchestratorSettings,
    PluginFactory,
    PluginRegistry,
    PluginSource,
    PreprocessSettings,
    build_context,
    build_result_cache_key,
)
from ...core.errors import truncate_error_message
from .config import DEFAULT_PROFILE, load_profile

type OutputFormat = Literal["json", "markdown", "ndjson", "csv", "html"]

_REPORTER_CAPABILITIES: dict[OutputFormat, str] = {
    "json": "reporter.json",
    "markdown": "reporter.markdown",
    "ndjson": "reporter.ndjson",
    "csv": "reporter.csv",
    "html": "reporter.html",
}

_AUDIO_LIKE_SUFFIXES = frozenset(
    {
        ".wav",
        ".flac",
        ".mp3",
        ".m4a",
        ".m4b",
        ".mp4",
        ".aac",
        ".mov",
        ".ogg",
        ".oga",
        ".opus",
        ".aiff",
        ".aif",
        ".caf",
        ".w64",
        ".au",
        ".snd",
        ".voc",
        ".wma",
        ".ape",
        ".alac",
        ".mka",
        ".webm",
        ".dsf",
        ".dff",
    }
)


@dataclass(frozen=True, slots=True)
class AnalyzeOptions:
    """一次 CLI 分析的已校验参数。"""

    paths: tuple[Path, ...]
    output: Path | None
    max_bytes: int | None
    max_duration_s: float | None
    max_decoded_bytes: int | None
    output_format: OutputFormat
    plugins: tuple[str, ...]
    target_sr: int | None
    normalize: bool | None
    max_workers: int | None
    jobs: int
    timeout_s: float | None
    cache_enabled: bool | None
    cache_dir: Path | None
    cache_ttl_s: float | None
    profile: str | None
    config_dir: Path
    fail_on_degraded: bool

    @classmethod
    def from_context(cls, ctx: click.Context) -> AnalyzeOptions:
        """从 Click 上下文中提取并规范化参数。"""

        params = ctx.params
        output_format = cast("str", params["output_format"]).lower()
        return cls(
            paths=cast("tuple[Path, ...]", params["paths"]),
            output=cast("Path | None", params["output"]),
            max_bytes=cast("int | None", params["max_bytes"]),
            max_duration_s=cast("float | None", params["max_duration_s"]),
            max_decoded_bytes=cast("int | None", params["max_decoded_bytes"]),
            output_format=cast("OutputFormat", output_format),
            plugins=cast("tuple[str, ...]", params["plugins"]),
            target_sr=cast("int | None", params["target_sr"]),
            normalize=cast("bool | None", params["normalize"]),
            max_workers=cast("int | None", params["max_workers"]),
            jobs=cast("int", params["jobs"]),
            timeout_s=cast("float | None", params["timeout_s"]),
            cache_enabled=cast("bool | None", params["cache_enabled"]),
            cache_dir=cast("Path | None", params["cache_dir"]),
            cache_ttl_s=cast("float | None", params["cache_ttl_s"]),
            profile=cast("str | None", params["profile"]),
            config_dir=cast("Path", params["config_dir"]),
            fail_on_degraded=cast("bool", params["fail_on_degraded"]),
        )


def create_cli(
    plugin_source: PluginSource,
    *,
    plugin_factory: PluginFactory | None = None,
) -> click.Group:
    """创建 CLI 命令组。

    Args:
        plugin_source: 无参可调用对象，返回默认插件实例集合；由组合根注入。
        plugin_factory: 可选的可配置插件工厂；profile 含 ``plugins.params`` 时使用。
    """

    @click.group()
    @click.version_option(version=__version__, prog_name="audio-analyzer")
    def main() -> None:
        """纯 CPU、插件化的音频分析平台。"""

    @main.command()
    @click.argument(
        "paths",
        nargs=-1,
        required=True,
        type=click.Path(path_type=Path),
    )
    @click.option(
        "--format",
        "output_format",
        type=click.Choice(["json", "markdown", "ndjson", "csv", "html"], case_sensitive=False),
        default="json",
        show_default=True,
        help="输出格式。",
    )
    @click.option(
        "--output",
        type=click.Path(dir_okay=False, path_type=Path),
        default=None,
        help="把渲染结果写入文件；批量 JSON 输出为数组。",
    )
    @click.option(
        "--max-bytes",
        type=click.IntRange(min=1),
        default=None,
        help="单文件解码字节上限；默认取 profile。",
    )
    @click.option(
        "--max-duration",
        "max_duration_s",
        type=click.FloatRange(min=0.0, min_open=True),
        default=None,
        help="单文件解码时长上限（秒）；默认取 profile。",
    )
    @click.option(
        "--max-decoded-bytes",
        type=click.IntRange(min=1),
        default=None,
        help="单文件解码后 float64 样本字节上限；默认取 profile。",
    )
    @click.option("--plugin", "plugins", multiple=True, help="启用的特征插件名；可重复；默认取 profile。")
    @click.option("--profile", default=None, help="configs/<profile>.yaml 中的 profile 名称；默认使用内置 default。")
    @click.option(
        "--config-dir",
        type=click.Path(file_okay=False, path_type=Path),
        default=Path("configs"),
        show_default=True,
        help="profile 配置目录。",
    )
    @click.option("--target-sr", type=click.IntRange(min=1), default=None, help="目标采样率；默认取 profile。")
    @click.option("--normalize/--no-normalize", "normalize", default=None, help="峰值归一化；默认取 profile。")
    @click.option(
        "--max-workers",
        type=click.IntRange(min=1),
        default=None,
        help="同层插件并行线程上限；默认取 profile。",
    )
    @click.option(
        "--jobs",
        type=click.IntRange(min=1),
        default=1,
        show_default=True,
        help="批量输入的文件级并发数；每个任务内部仍使用 --max-workers。",
    )
    @click.option(
        "--timeout",
        "timeout_s",
        type=click.FloatRange(min=0.0, min_open=True),
        default=None,
        help="单层插件等待上限（秒）；默认取 profile。",
    )
    @click.option("--cache/--no-cache", "cache_enabled", default=None, help="启用内容寻址缓存；默认取 profile。")
    @click.option(
        "--cache-dir",
        type=click.Path(file_okay=False, path_type=Path),
        default=None,
        help="缓存目录；默认取 profile。",
    )
    @click.option(
        "--cache-ttl",
        "cache_ttl_s",
        type=click.FloatRange(min=0.0, min_open=True),
        default=None,
        help="缓存 TTL（秒）；默认取 profile。",
    )
    @click.option(
        "--fail-on-degraded",
        is_flag=True,
        default=False,
        help="任一特征降级时返回退出码 1（输入错误仍为 2）。",
    )
    @click.pass_context
    def analyze(ctx: click.Context, /, **_kwargs: object) -> None:
        """分析 PATH 指定的一个或多个音频文件并输出特征结果。"""

        # Click 会把已解析选项作为 keyword 传入；统一从 ctx.params 读取，
        # 避免回调签名随选项数量膨胀。
        options = AnalyzeOptions.from_context(ctx)
        try:
            exit_code = _run_analysis(options, plugin_source, plugin_factory)
        except click.exceptions.Exit:
            raise
        except KeyboardInterrupt as exc:
            click.echo("error: interrupted", err=True)
            raise click.exceptions.Exit(130) from exc
        except MemoryError as exc:
            click.echo("error: out of memory", err=True)
            raise click.exceptions.Exit(1) from exc
        except (DecodeError, ConfigError) as exc:
            click.echo(f"error: {truncate_error_message(exc)}", err=True)
            raise click.exceptions.Exit(2) from exc
        except Exception as exc:
            click.echo(f"error: {truncate_error_message(exc)}", err=True)
            raise click.exceptions.Exit(1) from exc
        if exit_code != 0:
            raise click.exceptions.Exit(exit_code)

    @main.command("plugins")
    def list_plugins() -> None:
        """列出内置插件的名称、类型、版本与能力。"""

        registry = PluginRegistry()
        registry.discover(plugin_source)
        for record in registry.records():
            capabilities = ",".join(sorted(record.meta.provides))
            click.echo(f"{record.meta.name}\t{record.kind}\t{record.meta.version}\t{capabilities}")

    @main.command("profiles")
    @click.option(
        "--config-dir",
        type=click.Path(file_okay=False, path_type=Path),
        default=Path("configs"),
        show_default=True,
        help="profile 配置目录。",
    )
    def list_profiles(config_dir: Path) -> None:
        """列出 profile 名称与描述；非法 profile 返回退出码 2。"""

        paths = sorted(config_dir.glob("*.yaml"))
        if not paths:
            click.echo(f"error: no profiles found under {config_dir}", err=True)
            raise click.exceptions.Exit(2)
        invalid = False
        for path in paths:
            try:
                profile = load_profile(path.stem, config_dir)
            except ConfigError as exc:
                click.echo(f"{path.stem}\tinvalid\t{truncate_error_message(exc)}")
                invalid = True
                continue
            click.echo(f"{profile.profile}\t{profile.description}".rstrip("\t"))
        if invalid:
            raise click.exceptions.Exit(2)

    return main


@dataclass(frozen=True, slots=True)
class _AnalysisSession:
    """一次 CLI 调用中跨输入复用的分析状态。"""

    registry: PluginRegistry
    orchestrator: AnalysisOrchestrator
    plugins: tuple[str, ...]
    cache_plugins: tuple[tuple[str, str], ...]
    profile: str
    params: Mapping[str, JsonScalar]
    settings: PreprocessSettings
    decode_limits: DecodeLimits
    result_cache: AnalysisResultCache | None


def _run_analysis(
    options: AnalyzeOptions,
    plugin_source: PluginSource,
    plugin_factory: PluginFactory | None,
) -> int:
    """分析一个或多个输入，返回退出码。

    输入级错误按文件隔离：失败文件写入 stderr，其余文件继续分析；只要存在
    失败文件就返回 2。系统级异常继续向上抛出，由 CLI 回调统一映射。
    """

    profile_config = (
        load_profile(options.profile, options.config_dir) if options.profile is not None else DEFAULT_PROFILE
    )
    target_sr = options.target_sr
    if target_sr is None and "resample" in profile_config.preprocess.steps:
        target_sr = profile_config.audio.target_sr
    normalize = options.normalize if options.normalize is not None else "normalize" in profile_config.preprocess.steps
    max_workers = options.max_workers if options.max_workers is not None else profile_config.router.max_workers
    timeout_s = options.timeout_s if options.timeout_s is not None else profile_config.router.timeout_s
    cache_enabled = options.cache_enabled if options.cache_enabled is not None else profile_config.cache.enabled
    cache_ttl = options.cache_ttl_s if options.cache_ttl_s is not None else profile_config.cache.ttl_seconds
    max_bytes = options.max_bytes if options.max_bytes is not None else profile_config.decode.max_bytes
    max_duration_s = (
        options.max_duration_s if options.max_duration_s is not None else profile_config.decode.max_duration_s
    )
    max_decoded_bytes = (
        options.max_decoded_bytes if options.max_decoded_bytes is not None else profile_config.decode.max_decoded_bytes
    )
    plugins = options.plugins or tuple(profile_config.plugins.enabled)
    plugin_params = profile_config.plugins.params
    if plugin_params and plugin_factory is None:
        raise ConfigError("profile defines plugins.params but no configurable plugin factory is available")
    source: PluginSource = (
        (lambda: plugin_factory(plugin_params)) if plugin_params and plugin_factory is not None else plugin_source
    )

    registry = PluginRegistry()
    registry.discover(source)
    _validate_requested_plugins(registry, plugins)
    ordered_plugins = registry.resolve_order(plugins)
    cache_plugins = tuple((record.meta.name, record.meta.version) for record in ordered_plugins)
    reporter = _select_reporter(registry, options.output_format)
    paths, skipped = _expand_paths(options.paths, registry)
    if skipped:
        _report_skipped(skipped)

    settings = PreprocessSettings(
        target_sr=target_sr,
        mono=True,
        normalize=normalize,
    )
    params: dict[str, JsonScalar] = {
        "mono": True,
        "normalize": normalize,
    }
    if target_sr is not None:
        params["target_sr"] = target_sr
    for plugin_name, values in sorted(plugin_params.items()):
        for key, value in sorted(values.items()):
            params[f"plugin.{plugin_name}.{key}"] = value

    cache: FeatureCache | None = None
    result_cache: AnalysisResultCache | None = None
    if cache_enabled:
        cache_directory = (
            options.cache_dir if options.cache_dir is not None else Path(profile_config.cache.directory).expanduser()
        )
        cache = FeatureCache(cache_directory, ttl_seconds=cache_ttl)
        result_cache = AnalysisResultCache(cache_directory / "results", ttl_seconds=cache_ttl)

    orchestrator = AnalysisOrchestrator(
        registry,
        cache=cache,
        settings=OrchestratorSettings(
            max_workers=max_workers,
            plugin_timeout_s=timeout_s,
        ),
    )

    session = _AnalysisSession(
        registry=registry,
        orchestrator=orchestrator,
        plugins=plugins,
        cache_plugins=cache_plugins,
        profile=profile_config.profile,
        params=params,
        settings=settings,
        decode_limits=DecodeLimits(
            max_bytes=max_bytes,
            max_duration_s=max_duration_s,
            max_decoded_bytes=max_decoded_bytes,
        ),
        result_cache=result_cache,
    )
    started = time.perf_counter()
    streaming = options.output is not None and options.output_format == "ndjson"
    outcome = (
        _stream_ndjson(paths, session, options.jobs, options.output, reporter)
        if streaming and options.output is not None
        else _run_paths(paths, session, options.jobs, collect=True)
    )

    for failure in outcome.failures:
        click.echo(f"error: {failure}", err=True)
    if not streaming and outcome.results:
        rendered = _render_results(
            reporter,
            outcome.results,
            options.output_format,
            is_batch=len(paths) > 1,
        )
        _emit(rendered, options.output)
    if len(paths) > 1 or skipped:
        _print_summary(paths, outcome, skipped, time.perf_counter() - started)
    if outcome.failures:
        return 2
    if options.fail_on_degraded and outcome.degraded > 0:
        return 1
    return 0


@dataclass(slots=True)
class _RunOutcome:
    """一次批量执行的汇总与可选结果列表。"""

    results: list[AnalysisResult] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    degraded: int = 0
    cache_hits: int = 0

    def record(
        self,
        result: AnalysisResult,
        *,
        emit: Callable[[AnalysisResult], None] | None,
        collect: bool,
    ) -> None:
        if result.warnings:
            self.degraded += 1
        if result.timings.get("result_cache_hit") == 1.0:
            self.cache_hits += 1
        if emit is not None:
            emit(result)
        if collect:
            self.results.append(result)


def _run_paths(
    paths: tuple[Path, ...],
    session: _AnalysisSession,
    jobs: int,
    *,
    emit: Callable[[AnalysisResult], None] | None = None,
    collect: bool = True,
) -> _RunOutcome:
    if jobs > 1 and len(paths) > 1:
        return _analyze_parallel(paths, session, jobs, emit=emit, collect=collect)
    return _analyze_sequential(paths, session, emit=emit, collect=collect)


def _stream_ndjson(
    paths: tuple[Path, ...],
    session: _AnalysisSession,
    jobs: int,
    output: Path,
    reporter: Reporter,
) -> _RunOutcome:
    """流式写入 NDJSON；成功完成后原子替换目标文件。"""

    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)

            def _emit(result: AnalysisResult) -> None:
                handle.write(reporter.render(result))
                handle.write("\n")

            outcome = _run_paths(paths, session, jobs, emit=_emit, collect=False)
            handle.flush()
            os.fsync(handle.fileno())
        # 与 JSON / Markdown 批量输出保持一致：全部输入失败时不创建空报告。
        if len(outcome.failures) < len(paths):
            temporary.replace(output)
            temporary = None
        return outcome
    except OSError as exc:
        raise ConfigError(f"cannot write output file: {output}") from exc
    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)


def _report_skipped(skipped: Sequence[Path]) -> None:
    counts = Counter(path.suffix.lower() or "<none>" for path in skipped)
    detail = ", ".join(f"{suffix} ({count})" for suffix, count in sorted(counts.items()))
    click.echo(f"warning: skipped {len(skipped)} unsupported audio file(s): {detail}", err=True)


def _print_summary(
    paths: Sequence[Path],
    outcome: _RunOutcome,
    skipped: Sequence[Path],
    elapsed: float,
) -> None:
    failed = len(outcome.failures)
    succeeded = len(paths) - failed
    skipped_part = f", {len(skipped)} skipped" if skipped else ""
    click.echo(
        f"summary: {len(paths)} file(s), {succeeded} ok, {failed} failed, "
        f"{outcome.degraded} degraded, {outcome.cache_hits} cache hit(s){skipped_part}, "
        f"{elapsed:.2f}s",
        err=True,
    )


def _expand_paths(paths: tuple[Path, ...], registry: PluginRegistry) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """展开目录并按编解码器能力过滤；返回受支持文件与跳过的音频类文件。"""

    codecs = [cast("Codec", record.plugin) for record in registry.codecs()]
    expanded: list[Path] = []
    skipped: list[Path] = []
    seen: set[Path] = set()

    def _append(candidate: Path) -> None:
        try:
            key = candidate.resolve()
        except OSError:
            key = candidate
        if key not in seen:
            seen.add(key)
            expanded.append(candidate)

    for path in paths:
        if not path.is_dir():
            _append(path)
            continue
        try:
            candidates = sorted(path.rglob("*"))
        except OSError as exc:
            raise ConfigError(f"cannot scan directory: {path}") from exc
        for candidate in candidates:
            if not candidate.is_file():
                continue
            if any(codec.supports(candidate.suffix) for codec in codecs):
                _append(candidate)
            elif candidate.suffix.lower() in _AUDIO_LIKE_SUFFIXES:
                skipped.append(candidate)

    if not expanded:
        detail = f" (skipped {len(skipped)} unsupported audio file(s))" if skipped else ""
        raise ConfigError(f"no supported audio files found{detail}")
    return tuple(expanded), tuple(skipped)


def _analyze_sequential(
    paths: tuple[Path, ...],
    session: _AnalysisSession,
    *,
    emit: Callable[[AnalysisResult], None] | None = None,
    collect: bool = True,
) -> _RunOutcome:
    """按输入顺序串行分析，输入级错误逐文件隔离。"""

    outcome = _RunOutcome()
    for path in paths:
        try:
            result = _analyze_path(path, session)
        except (DecodeError, ConfigError) as exc:
            outcome.failures.append(f"{path}: {truncate_error_message(exc)}")
        else:
            outcome.record(result, emit=emit, collect=collect)
    return outcome


def _analyze_parallel(
    paths: tuple[Path, ...],
    session: _AnalysisSession,
    jobs: int,
    *,
    emit: Callable[[AnalysisResult], None] | None = None,
    collect: bool = True,
) -> _RunOutcome:
    """文件级并发分析；结果仍按输入顺序返回，输入级错误逐文件隔离。"""

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=min(jobs, len(paths)))
    try:
        futures = [executor.submit(_analyze_path, path, session) for path in paths]
        outcome = _RunOutcome()
        for path, future in zip(paths, futures, strict=True):
            try:
                result = future.result()
            except (DecodeError, ConfigError) as exc:
                outcome.failures.append(f"{path}: {truncate_error_message(exc)}")
            else:
                outcome.record(result, emit=emit, collect=collect)
        return outcome
    finally:
        # 系统级异常向上抛出时，不再等待尚未完成的任务。
        executor.shutdown(wait=False, cancel_futures=True)


def _analyze_path(path: Path, session: _AnalysisSession) -> AnalysisResult:
    """解码并分析单个输入文件；可选结果级缓存与阶段耗时。"""

    started = time.perf_counter()
    codec = _select_codec(session.registry, path.suffix)
    result_key: str | None = None
    expected_hash: str | None = None
    if session.result_cache is not None:
        expected_hash = _hash_file(path, session.decode_limits.max_bytes)
        result_key = _result_cache_key(expected_hash, session)
        cached = session.result_cache.get(result_key)
        if cached is not None:
            elapsed = time.perf_counter() - started
            return replace(
                cached,
                source=str(path),
                timings={
                    "decode": 0.0,
                    "preprocess": 0.0,
                    "analysis": 0.0,
                    "wall": elapsed,
                    "result_cache_hit": 1.0,
                },
            )

    decode_started = time.perf_counter()
    segment = codec.decode(str(path), session.decode_limits)
    decode_elapsed = time.perf_counter() - decode_started
    if expected_hash is not None and segment.source_hash != expected_hash:
        # 文件在哈希与解码之间被修改：本次结果仍可用，但不写入结果缓存。
        result_key = None

    preprocess_started = time.perf_counter()
    context = build_context(
        segment,
        profile=session.profile,
        params=session.params,
        settings=session.settings,
    )
    preprocess_elapsed = time.perf_counter() - preprocess_started

    analysis_started = time.perf_counter()
    result = session.orchestrator.analyze(context, source=str(path), plugins=session.plugins)
    analysis_elapsed = time.perf_counter() - analysis_started
    timings = dict(result.timings)
    timings.update(
        {
            "decode": decode_elapsed,
            "preprocess": preprocess_elapsed,
            "analysis": analysis_elapsed,
            "wall": time.perf_counter() - started,
        }
    )
    enriched = replace(result, timings=timings)
    if session.result_cache is not None and result_key is not None:
        session.result_cache.put(result_key, enriched)
    return enriched


def _hash_file(path: Path, max_bytes: int) -> str:
    """在解码前分块计算源文件哈希，用于结果级缓存查找。"""

    hasher = hashlib.sha256()
    total = 0
    try:
        handle = path.open("rb")
    except OSError as exc:
        raise DecodeError(f"cannot read audio file: {path}") from exc
    with handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise DecodeError(f"file exceeds max_bytes: {total} > {max_bytes}")
            hasher.update(chunk)
    if total == 0:
        raise DecodeError(f"audio file is empty: {path}")
    return f"sha256:{hasher.hexdigest()}"


def _result_cache_key(source_hash: str, session: _AnalysisSession) -> str:
    return build_result_cache_key(
        source_hash=source_hash,
        profile=session.profile,
        params=session.params,
        plugins=session.cache_plugins,
        decode_limits={
            "max_bytes": session.decode_limits.max_bytes,
            "max_duration_s": session.decode_limits.max_duration_s,
            "max_decoded_bytes": session.decode_limits.max_decoded_bytes,
        },
        contract_version=CONTRACT_VERSION,
        pipeline_version=PIPELINE_VERSION,
        schema_version=SCHEMA_VERSION,
    )


def _validate_requested_plugins(registry: PluginRegistry, plugins: tuple[str, ...]) -> None:
    """在读取任何输入前校验插件选择，避免批量输入重复报同一配置错误。"""

    for name in plugins:
        record = registry.get(name)
        if record.kind != "feature":
            raise ConfigError(f"plugin {name!r} is not a feature extractor")
    registry.resolve_order(plugins)


def _render_results(
    reporter: Reporter,
    results: Sequence[AnalysisResult],
    output_format: OutputFormat,
    *,
    is_batch: bool,
) -> str:
    """渲染单个或批量结果；批量 JSON 输出为数组，Markdown 用分隔线连接。

    输出形状由输入数量决定而非成功数量：批量输入即使只有部分文件成功，
    JSON 也保持数组形状，避免调用方按结果数量猜测结构。
    """

    if not is_batch:
        return reporter.render(results[0])
    if isinstance(reporter, BatchReporter):
        return reporter.render_many(results)
    if output_format == "json":
        decoded: list[object] = [json.loads(reporter.render(result)) for result in results]
        return json.dumps(decoded, ensure_ascii=False, indent=2, sort_keys=True)
    return "\n---\n\n".join(reporter.render(result) for result in results)


def _emit(rendered: str, output: Path | None) -> None:
    """把渲染结果写到 stdout 或文件。"""

    if output is None:
        click.echo(rendered)
        return
    try:
        output.write_text(rendered if rendered.endswith("\n") else f"{rendered}\n", encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot write output file: {output}") from exc


def _select_codec(registry: PluginRegistry, suffix: str) -> Codec:
    for record in registry.codecs():
        codec = cast("Codec", record.plugin)
        if codec.supports(suffix):
            return codec
    raise ConfigError(f"no codec supports suffix {suffix!r}")


def _select_reporter(registry: PluginRegistry, output_format: OutputFormat) -> Reporter:
    capability = _REPORTER_CAPABILITIES[output_format]
    record = registry.capability_owner(capability)
    if record is None or record.kind != "reporter":
        raise ConfigError(f"no reporter registered for format {output_format!r}")
    return cast("Reporter", record.plugin)


__all__ = [
    "AnalyzeOptions",
    "create_cli",
]
