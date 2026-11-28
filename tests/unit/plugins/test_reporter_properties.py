"""报告器输出的 Hypothesis 属性测试。"""

from __future__ import annotations

import csv
import html
import io
import json

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn

from audio_analyzer.contracts import CONTRACT_VERSION, AnalysisResult, FeatureResult
from audio_analyzer.plugins.reporters import CsvReporter, HtmlReporter, NdjsonReporter

_CHARACTERS = st.characters(exclude_categories=("Cs",))
_TEXT = st.text(alphabet=_CHARACTERS, max_size=30)
_NAME = st.text(alphabet=_CHARACTERS, min_size=1, max_size=15)
_SCALAR = (
    st.none()
    | st.booleans()
    | st.integers(min_value=-(10**9), max_value=10**9)
    | st.floats(allow_nan=False, allow_infinity=False)
    | _TEXT
)
_JSON = st.recursive(
    _SCALAR,
    lambda children: st.lists(children, max_size=3) | st.dictionaries(_TEXT, children, max_size=3),
    max_leaves=12,
)


@st.composite
def _results(draw: DrawFn) -> AnalysisResult:
    values = draw(st.dictionaries(_NAME, _JSON, min_size=1, max_size=4))
    features = {
        name: FeatureResult(
            name=name,
            plugin_version="1.0.0",
            value=value,
            unit="unit",
            confidence=0.5,
            diagnostics={},
        )
        for name, value in values.items()
    }
    source = draw(st.text(alphabet=_CHARACTERS, min_size=1, max_size=30))
    warnings = draw(st.lists(_TEXT, max_size=3))
    return AnalysisResult(
        source=source,
        profile="test",
        contract_version=CONTRACT_VERSION,
        features=features,
        timings={},
        warnings=tuple(warnings),
    )


@settings(max_examples=30, deadline=None)
@given(result=_results())
def test_ndjson_reporter_round_trips_arbitrary_results(result: AnalysisResult) -> None:
    rendered = NdjsonReporter().render(result)
    assert "\n" not in rendered
    payload = json.loads(rendered)

    assert payload["source"] == result.source
    assert payload["profile"] == result.profile
    assert payload["warnings"] == list(result.warnings)
    assert set(payload["features"]) == set(result.features)
    for name, feature in result.features.items():
        assert payload["features"][name]["value"] == feature.value
        assert payload["features"][name]["unit"] == feature.unit


@settings(max_examples=30, deadline=None)
@given(results=st.lists(_results(), max_size=4))
def test_csv_reporter_keeps_rows_rectangular(results: list[AnalysisResult]) -> None:
    rendered = CsvReporter().render_many(results)
    if not results:
        assert rendered == ""
        return

    rows = list(csv.reader(io.StringIO(rendered, newline="")))
    assert len(rows) == len(results) + 1
    assert all(len(row) == len(rows[0]) for row in rows)


@settings(max_examples=30, deadline=None)
@given(result=_results())
def test_html_reporter_escapes_all_user_text(result: AnalysisResult) -> None:
    rendered = HtmlReporter().render(result)

    assert html.escape(result.source) in rendered
    for warning in result.warnings:
        assert html.escape(warning) in rendered
    for name in result.features:
        assert html.escape(name) in rendered
    assert rendered.count('<section class="result">') == 1


@settings(max_examples=20, deadline=None)
@given(results=st.lists(_results(), max_size=3))
def test_html_reporter_render_many_wraps_every_result(results: list[AnalysisResult]) -> None:
    rendered = HtmlReporter().render_many(results)

    assert rendered.count('<section class="result">') == len(results)
    assert f"{len(results)} result(s)" in rendered
