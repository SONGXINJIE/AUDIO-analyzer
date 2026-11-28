"""CSV 报告器：一行一个文件，特征列按名称排序。"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Sequence

from ...contracts import CONTRACT_VERSION, AnalysisResult, JsonValue, PluginMeta

_PLUGIN_VERSION = "1.0.0"


class CsvReporter:
    """把结果渲染为矩形 CSV；向量特征以 JSON 文本写入单元格。"""

    @property
    def meta(self) -> PluginMeta:
        return PluginMeta(
            name="csv_reporter",
            version=_PLUGIN_VERSION,
            contract_version=CONTRACT_VERSION,
            provides=frozenset({"reporter.csv"}),
        )

    def render(self, result: AnalysisResult) -> str:
        return self.render_many([result])

    def render_many(self, results: Sequence[AnalysisResult]) -> str:
        if not results:
            return ""
        feature_names = sorted({name for result in results for name in result.features})
        columns = [
            "source",
            "profile",
            "contract_version",
            "schema_version",
            "warnings",
            *feature_names,
        ]
        buffer = io.StringIO()
        # RFC 4180 的行终止符；同时让 csv.writer 自动引用含 \r 或 \n 的字段，
        # 避免任意来源路径 / 警告文本破坏行结构。
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(columns)
        for result in results:
            row = [
                result.source,
                result.profile,
                str(result.contract_version),
                str(result.schema_version),
                json.dumps(list(result.warnings), ensure_ascii=False),
            ]
            for name in feature_names:
                feature = result.features.get(name)
                row.append("" if feature is None else _format_value(feature.value))
            writer.writerow(row)
        return buffer.getvalue().rstrip("\r\n")


def _format_value(value: JsonValue) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


__all__ = ["CsvReporter"]
