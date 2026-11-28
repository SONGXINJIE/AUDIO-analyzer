"""Markdown 报告器。"""

from __future__ import annotations

import json

from ...contracts import CONTRACT_VERSION, AnalysisResult, JsonValue, PluginMeta

_PLUGIN_VERSION = "1.0.0"


class MarkdownReporter:
    """把 ``AnalysisResult`` 渲染为 Markdown 表格。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="markdown_reporter",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"reporter.markdown"}),
        )

    def render(self, result: AnalysisResult) -> str:
        lines = [
            f"# Analysis: {result.source}",
            "",
            f"- Profile: `{result.profile}`",
            f"- Contract version: `{result.contract_version}`",
            f"- Schema version: `{result.schema_version}`",
            "",
            "| Feature | Value | Unit | Confidence | Status |",
            "|---|---|---|---|---|",
        ]
        for name in sorted(result.features):
            feature = result.features[name]
            lines.append(
                f"| {name} | {_format_value(feature.value)} | {feature.unit or '-'} "
                f"| {feature.confidence:.3f} | {feature.status} |"
            )

        if result.warnings:
            lines.extend(["", "## Warnings", ""])
            lines.extend(f"- {_format_text(warning)}" for warning in result.warnings)
        return "\n".join(lines) + "\n"


def _format_value(value: JsonValue) -> str:
    if isinstance(value, (dict, list)):
        return _format_text(json.dumps(value, ensure_ascii=False, sort_keys=True))
    if value is None:
        return "null"
    return _format_text(str(value))


def _format_text(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


__all__ = ["MarkdownReporter"]
