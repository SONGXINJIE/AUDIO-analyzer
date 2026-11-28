"""报告器插件测试。"""

from __future__ import annotations

import csv
import io
import json

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisResult,
    BatchReporter,
    FeatureResult,
    FeatureStatus,
    JsonValue,
)
from audio_analyzer.plugins.reporters import (
    CsvReporter,
    HtmlReporter,
    JsonReporter,
    MarkdownReporter,
    NdjsonReporter,
)


def _feature(
    name: str,
    value: JsonValue,
    *,
    unit: str = "unit",
    status: FeatureStatus = "ok",
) -> FeatureResult:
    return FeatureResult(
        name=name,
        plugin_version="1.0.0",
        value=value,
        unit=unit,
        confidence=0.75,
        diagnostics={},
        status=status,
    )


def _result(*, warnings: tuple[str, ...] = ()) -> AnalysisResult:
    features = {
        "rms": _feature("rms", 0.5, unit="amplitude"),
        "spectral_centroid": _feature("spectral_centroid", 440.0, unit="Hz"),
    }
    return AnalysisResult(
        source="track.wav",
        profile="test",
        contract_version=CONTRACT_VERSION,
        features=features,
        timings={"rms": 0.001, "spectral_centroid": 0.002, "total": 0.003},
        warnings=warnings,
    )


def test_json_reporter_meta() -> None:
    reporter = JsonReporter()
    assert reporter.meta.name == "json_reporter"
    assert reporter.meta.contract_version == CONTRACT_VERSION
    assert reporter.meta.provides == frozenset({"reporter.json"})


def test_json_reporter_renders_valid_json() -> None:
    rendered = JsonReporter().render(_result(warnings=("rms degraded",)))
    payload = json.loads(rendered)
    assert payload["source"] == "track.wav"
    assert payload["features"]["rms"]["value"] == 0.5
    assert payload["features"]["spectral_centroid"]["unit"] == "Hz"
    assert payload["warnings"] == ["rms degraded"]


def test_markdown_reporter_meta() -> None:
    reporter = MarkdownReporter()
    assert reporter.meta.name == "markdown_reporter"
    assert reporter.meta.provides == frozenset({"reporter.markdown"})


def test_markdown_reporter_renders_table_and_warnings() -> None:
    rendered = MarkdownReporter().render(_result(warnings=("rms degraded",)))
    assert "# Analysis: track.wav" in rendered
    assert "| Feature | Value | Unit | Confidence | Status |" in rendered
    assert "| rms | 0.5 | amplitude | 0.750 | ok |" in rendered
    assert "| spectral_centroid | 440.0 | Hz | 0.750 | ok |" in rendered
    assert "## Warnings" in rendered
    assert "- rms degraded" in rendered


def test_markdown_reporter_omits_empty_warnings() -> None:
    rendered = MarkdownReporter().render(_result())
    assert "## Warnings" not in rendered


def test_markdown_reporter_escapes_table_cells() -> None:
    feature = _feature("text", "a|b\nc")
    result = AnalysisResult(
        source="track.wav",
        profile="test",
        contract_version=CONTRACT_VERSION,
        features={"text": feature},
        timings={},
        warnings=(),
    )
    rendered = MarkdownReporter().render(result)
    assert "a\\|b c" in rendered


def test_markdown_reporter_formats_structured_value() -> None:
    feature = _feature("bands", {"a": [1, 2]})
    result = AnalysisResult(
        source="track.wav",
        profile="test",
        contract_version=CONTRACT_VERSION,
        features={"bands": feature},
        timings={},
        warnings=(),
    )
    rendered = MarkdownReporter().render(result)
    assert '{"a": [1, 2]}' in rendered


def test_markdown_reporter_formats_none_value() -> None:
    feature = _feature("empty", None)
    result = AnalysisResult(
        source="track.wav",
        profile="test",
        contract_version=CONTRACT_VERSION,
        features={"empty": feature},
        timings={},
        warnings=(),
    )
    rendered = MarkdownReporter().render(result)
    assert "| empty | null |" in rendered


def test_json_reporter_round_trips_structured_value() -> None:
    feature = _feature("bands", {"a": [1, 2]})
    result = AnalysisResult(
        source="track.wav",
        profile="test",
        contract_version=CONTRACT_VERSION,
        features={"bands": feature},
        timings={},
        warnings=(),
    )
    payload = json.loads(JsonReporter().render(result))
    assert payload["features"]["bands"]["value"] == {"a": [1, 2]}


def test_reporter_confidence_is_rendered() -> None:
    rendered = MarkdownReporter().render(_result())
    assert "0.750" in rendered
    assert "degraded" not in rendered


def _result_with(
    source: str,
    features: dict[str, FeatureResult],
    *,
    warnings: tuple[str, ...] = (),
) -> AnalysisResult:
    return AnalysisResult(
        source=source,
        profile="test",
        contract_version=CONTRACT_VERSION,
        features=features,
        timings={},
        warnings=warnings,
    )


def test_ndjson_reporter_meta() -> None:
    reporter = NdjsonReporter()
    assert reporter.meta.name == "ndjson_reporter"
    assert reporter.meta.provides == frozenset({"reporter.ndjson"})


def test_ndjson_reporter_renders_single_line_json() -> None:
    rendered = NdjsonReporter().render(_result())
    assert "\n" not in rendered
    payload = json.loads(rendered)
    assert payload["source"] == "track.wav"
    assert payload["features"]["rms"]["value"] == 0.5


def test_ndjson_reporter_render_many_joins_lines() -> None:
    results = [_result(), _result_with("other.wav", {"rms": _feature("rms", 0.25)})]
    lines = NdjsonReporter().render_many(results).splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["source"] for line in lines] == ["track.wav", "other.wav"]


def test_csv_reporter_meta() -> None:
    reporter = CsvReporter()
    assert reporter.meta.name == "csv_reporter"
    assert reporter.meta.provides == frozenset({"reporter.csv"})


def test_csv_reporter_renders_rectangular_table() -> None:
    results = [
        _result(),
        _result_with(
            "other.wav",
            {"bands": _feature("bands", {"a": [1, 2]})},
            warnings=("degraded",),
        ),
    ]
    rows = list(csv.reader(io.StringIO(CsvReporter().render_many(results))))
    assert rows[0] == [
        "source",
        "profile",
        "contract_version",
        "schema_version",
        "warnings",
        "bands",
        "rms",
        "spectral_centroid",
    ]
    assert rows[1] == [
        "track.wav",
        "test",
        str(CONTRACT_VERSION),
        str(SCHEMA_VERSION),
        "[]",
        "",
        "0.5",
        "440.0",
    ]
    assert rows[2][0] == "other.wav"
    assert rows[2][4] == '["degraded"]'
    assert rows[2][5] == '{"a":[1,2]}'
    assert rows[2][6] == ""


def test_csv_reporter_formats_scalar_values() -> None:
    result = _result_with(
        "x.wav",
        {"flag": _feature("flag", True), "missing": _feature("missing", None)},
    )
    row = list(csv.reader(io.StringIO(CsvReporter().render(result))))[1]
    assert row[5:] == ["true", ""]


def test_csv_reporter_renders_empty_batch_without_header() -> None:
    assert CsvReporter().render_many([]) == ""


def test_html_reporter_meta() -> None:
    reporter = HtmlReporter()
    assert reporter.meta.name == "html_reporter"
    assert reporter.meta.provides == frozenset({"reporter.html"})


def test_html_reporter_renders_self_contained_document() -> None:
    rendered = HtmlReporter().render(_result())
    assert rendered.startswith("<!doctype html>")
    assert "<table>" in rendered
    assert "spectral_centroid" in rendered
    assert "1 result(s)" in rendered


def test_html_reporter_escapes_untrusted_text() -> None:
    result = _result_with(
        "<script>.wav",
        {"rms": _feature("rms", 0.5)},
        warnings=("<b>warn</b>",),
    )
    rendered = HtmlReporter().render(result)
    assert "<script>.wav" not in rendered
    assert "&lt;script&gt;.wav" in rendered
    assert "&lt;b&gt;warn&lt;/b&gt;" in rendered


def test_html_reporter_marks_degraded_status() -> None:
    result = _result_with("x.wav", {"rms": _feature("rms", 0.5, status="degraded")})
    assert 'class="status-degraded"' in HtmlReporter().render(result)


def test_html_reporter_render_many_wraps_each_result() -> None:
    rendered = HtmlReporter().render_many([_result(), _result()])
    assert rendered.count('<section class="result">') == 2
    assert "2 result(s)" in rendered


def test_batch_reporters_implement_protocol() -> None:
    assert isinstance(NdjsonReporter(), BatchReporter)
    assert isinstance(CsvReporter(), BatchReporter)
    assert isinstance(HtmlReporter(), BatchReporter)
    assert not isinstance(JsonReporter(), BatchReporter)
    assert not isinstance(MarkdownReporter(), BatchReporter)
