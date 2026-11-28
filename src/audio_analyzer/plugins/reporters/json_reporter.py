"""JSON 报告器。"""

from __future__ import annotations

import dataclasses
import json

from ...contracts import CONTRACT_VERSION, AnalysisResult, PluginMeta

_PLUGIN_VERSION = "1.0.0"


class JsonReporter:
    """把 ``AnalysisResult`` 渲染为缩进 JSON。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="json_reporter",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"reporter.json"}),
        )

    def render(self, result: AnalysisResult) -> str:
        return json.dumps(
            dataclasses.asdict(result),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )


__all__ = ["JsonReporter"]
