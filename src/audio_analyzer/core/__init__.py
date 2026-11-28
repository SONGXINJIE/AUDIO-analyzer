"""核心层公共 API。

核心层依赖 ``contracts``，负责注册表、DAG 编排、共享数值上下文、内容寻址
缓存与错误映射。适配层应通过本模块使用核心能力，不直接依赖内部实现模块。

``compute`` 暴露的预处理 API 采用惰性导入：仅导入 ``audio_analyzer.core``
不会加载 NumPy / SciPy。这一边界对隔离执行的子进程启动成本影响很大，也让
不需要预处理的调用方（例如仅使用注册表或缓存的工具）保持轻量。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .cache import PIPELINE_VERSION, CacheStats, FeatureCache, build_cache_key
from .errors import (
    ErrorLevel,
    classify_exception,
    degraded_result,
    truncate_error_message,
    warning_message,
)
from .orchestrator import AnalysisOrchestrator, OrchestratorSettings
from .registry import PluginFactory, PluginKind, PluginParams, PluginRecord, PluginRegistry, PluginSource
from .result_cache import (
    RESULT_CACHE_VERSION,
    AnalysisResultCache,
    ResultCacheStats,
    build_result_cache_key,
)

if TYPE_CHECKING:
    from .compute import PreprocessSettings, build_context, preprocess

_LAZY_COMPUTE_EXPORTS = frozenset({"PreprocessSettings", "build_context", "preprocess"})

__all__ = [
    "PIPELINE_VERSION",
    "RESULT_CACHE_VERSION",
    "AnalysisOrchestrator",
    "AnalysisResultCache",
    "CacheStats",
    "ErrorLevel",
    "FeatureCache",
    "OrchestratorSettings",
    "PluginFactory",
    "PluginKind",
    "PluginParams",
    "PluginRecord",
    "PluginRegistry",
    "PluginSource",
    "PreprocessSettings",
    "ResultCacheStats",
    "build_cache_key",
    "build_context",
    "build_result_cache_key",
    "classify_exception",
    "degraded_result",
    "preprocess",
    "truncate_error_message",
    "warning_message",
]


def __getattr__(name: str) -> object:
    """按需加载 ``compute`` 的公开名称，避免导入核心层就加载 NumPy / SciPy。"""

    if name in _LAZY_COMPUTE_EXPORTS:
        from . import compute

        return getattr(compute, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
