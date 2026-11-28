"""插件协议。

均为 ``runtime_checkable`` 的 ``typing.Protocol``，插件只依赖契约层即可实现。
本模块只允许导入 Python 标准库及同层模块。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from .metadata import PluginMeta
from .models import (
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    DecodeLimits,
    FeatureResult,
)


@runtime_checkable
class Codec(Protocol):
    """音频解码插件。"""

    @property
    def meta(self) -> PluginMeta: ...

    def supports(self, suffix: str) -> bool: ...

    def decode(self, path: str, limits: DecodeLimits) -> AudioSegment: ...


@runtime_checkable
class FeatureExtractor(Protocol):
    """特征提取插件。``compute`` 必须只读 ``ctx``，不得持有可变共享状态。"""

    @property
    def meta(self) -> PluginMeta: ...

    def compute(self, ctx: AnalysisContext) -> FeatureResult: ...


@runtime_checkable
class Reporter(Protocol):
    """结果渲染插件。"""

    @property
    def meta(self) -> PluginMeta: ...

    def render(self, result: AnalysisResult) -> str: ...


@runtime_checkable
class BatchReporter(Reporter, Protocol):
    """可感知批次上下文的报告器。

    ``render_many`` 用于 CSV / HTML / NDJSON 等需要统一表头或多结果文档的
    格式；普通 ``Reporter`` 保持单结果渲染语义，CLI 会自动回退到逐条拼接。
    """

    def render_many(self, results: Sequence[AnalysisResult]) -> str: ...
