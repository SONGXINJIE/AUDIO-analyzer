"""核心层错误分类与降级策略。

设计规格第 7 节把错误分为输入级、插件级、系统级三类：

- 输入级：终止分析，由适配层转换为退出码 2。
- 插件级：降级为 ``FeatureResult(status="degraded")`` 并强制写入 warning。
- 系统级：``KeyboardInterrupt`` / ``MemoryError`` / ``SystemExit`` 等透传，不吞。

本模块只提供分类与降级结果构造，不负责日志、退出码或 CLI 渲染。
"""

from __future__ import annotations

from enum import StrEnum

from ..contracts import ConfigError, DecodeError, FeatureResult

# 对外错误信息截断长度，防止泄漏 traceback、绝对路径与内部状态（设计规格 §7.2）。
MAX_ERROR_MESSAGE_LENGTH = 200


class ErrorLevel(StrEnum):
    """错误的处理级别。"""

    INPUT = "input"
    PLUGIN = "plugin"
    SYSTEM = "system"


def classify_exception(exc: BaseException) -> ErrorLevel:
    """按设计规格第 7 节把异常归类为输入级、插件级或系统级。

    系统级判定优先于其他规则：``KeyboardInterrupt`` / ``SystemExit`` /
    ``GeneratorExit`` 不是 ``Exception`` 子类，``MemoryError`` 虽是
    ``Exception`` 子类但属于资源耗尽，必须透传。
    """

    if not isinstance(exc, Exception) or isinstance(exc, MemoryError):
        return ErrorLevel.SYSTEM
    if isinstance(exc, (DecodeError, ConfigError)):
        return ErrorLevel.INPUT
    return ErrorLevel.PLUGIN


def truncate_error_message(exc: BaseException) -> str:
    """返回截断后的错误信息；空消息回退为异常类名。"""

    message = str(exc).strip() or type(exc).__name__
    return message[:MAX_ERROR_MESSAGE_LENGTH]


def warning_message(plugin_name: str, exc: BaseException) -> str:
    """构造写入 ``AnalysisResult.warnings`` 的插件级警告。"""

    return f"{plugin_name}: {truncate_error_message(exc)}"


def degraded_result(
    *,
    plugin_name: str,
    plugin_version: str,
    exc: BaseException,
    stage: str = "compute",
) -> FeatureResult:
    """把插件异常转换为降级结果。

    ``value`` 置为 ``None`` 而不是猜测的数值，``confidence`` 置为 0.0，
    并通过 ``diagnostics`` 保留错误类型、阶段与截断后的信息。
    """

    if not stage:
        raise ValueError("stage must not be empty")
    return FeatureResult(
        name=plugin_name,
        plugin_version=plugin_version,
        value=None,
        unit="",
        confidence=0.0,
        diagnostics={
            "stage": stage,
            "error_type": type(exc).__name__,
            "error": truncate_error_message(exc),
        },
        status="degraded",
    )


__all__ = [
    "MAX_ERROR_MESSAGE_LENGTH",
    "ErrorLevel",
    "classify_exception",
    "degraded_result",
    "truncate_error_message",
    "warning_message",
]
