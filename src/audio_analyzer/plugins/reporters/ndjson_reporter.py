"""NDJSON 报告器：每个结果一行紧凑 JSON。"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence

from ...contracts import CONTRACT_VERSION, AnalysisResult, PluginMeta

_PLUGIN_VERSION = "1.0.0"


class NdjsonReporter:
    """把 ``AnalysisResult`` 渲染为单行 JSON，适合流式写入与日志管道。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="ndjson_reporter",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"reporter.ndjson"}),
        )

    def render(self, result: AnalysisResult) -> str:
        return json.dumps(
            dataclasses.asdict(result),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def render_many(self, results: Sequence[AnalysisResult]) -> str:
        return "\n".join(self.render(result) for result in results)


__all__ = ["NdjsonReporter"]
