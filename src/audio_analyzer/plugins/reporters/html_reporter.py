"""HTML 报告器：自包含、无外部资源的可读报告。"""

from __future__ import annotations

import html
import json
from collections.abc import Sequence

from ...contracts import CONTRACT_VERSION, AnalysisResult, JsonValue, PluginMeta

_PLUGIN_VERSION = "1.0.0"

_CSS = """
:root { color-scheme: light dark; --border: #d0d7de; --muted: #57606a; }
body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 2rem auto;
       max-width: 1100px; padding: 0 1.25rem; line-height: 1.5; }
h1 { margin-bottom: 0.25rem; }
h2 { margin-top: 2rem; border-bottom: 1px solid var(--border); padding-bottom: 0.35rem; }
.meta, .warnings { color: var(--muted); }
table { border-collapse: collapse; width: 100%; margin: 0.75rem 0 1.5rem; }
th, td { border: 1px solid var(--border); padding: 0.4rem 0.55rem; text-align: left; vertical-align: top; }
th { background: rgba(127, 127, 127, 0.12); }
code { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.92em; }
.status-degraded { color: #b35900; font-weight: 600; }
""".strip()


class HtmlReporter:
    """把单个或批量结果渲染为自包含 HTML 文档。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="html_reporter",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"reporter.html"}),
        )

    def render(self, result: AnalysisResult) -> str:
        return self.render_many([result])

    def render_many(self, results: Sequence[AnalysisResult]) -> str:
        sections = "".join(_render_section(result) for result in results)
        return "\n".join(
            [
                "<!doctype html>",
                '<html lang="zh-CN">',
                "<head>",
                '<meta charset="utf-8">',
                '<meta name="viewport" content="width=device-width, initial-scale=1">',
                "<title>Audio Analysis Report</title>",
                f"<style>{_CSS}</style>",
                "</head>",
                "<body>",
                "<h1>Audio Analysis Report</h1>",
                f'<p class="meta">{len(results)} result(s)</p>',
                sections,
                "</body>",
                "</html>",
            ]
        )


def _render_section(result: AnalysisResult) -> str:
    rows = []
    for name in sorted(result.features):
        feature = result.features[name]
        status_class = ' class="status-degraded"' if feature.status == "degraded" else ""
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(name)}</code></td>"
            f"<td><code>{html.escape(_format_value(feature.value))}</code></td>"
            f"<td>{html.escape(feature.unit or '-')}</td>"
            f"<td>{feature.confidence:.3f}</td>"
            f"<td><span{status_class}>{html.escape(feature.status)}</span></td>"
            "</tr>"
        )
    warnings = ""
    if result.warnings:
        items = "".join(f"<li>{html.escape(item)}</li>" for item in result.warnings)
        warnings = f'<div class="warnings"><strong>Warnings</strong><ul>{items}</ul></div>'
    return "\n".join(
        [
            '<section class="result">',
            f"<h2>{html.escape(result.source)}</h2>",
            f'<p class="meta">profile: <code>{html.escape(result.profile)}</code> · '
            f"contract: {result.contract_version} · schema: {result.schema_version}</p>",
            warnings,
            "<table>",
            "<thead><tr><th>Feature</th><th>Value</th><th>Unit</th><th>Confidence</th><th>Status</th></tr></thead>",
            "<tbody>",
            *rows,
            "</tbody>",
            "</table>",
            "</section>",
        ]
    )


def _format_value(value: JsonValue) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


__all__ = ["HtmlReporter"]
