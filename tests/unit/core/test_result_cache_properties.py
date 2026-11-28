"""结果缓存键与结果缓存的 Hypothesis 属性测试。"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisResult,
    FeatureResult,
    JsonScalar,
    JsonValue,
)
from audio_analyzer.core import PIPELINE_VERSION
from audio_analyzer.core.result_cache import AnalysisResultCache, build_result_cache_key

_CHARACTERS = st.characters(exclude_categories=("Cs",))
_TEXT = st.text(alphabet=_CHARACTERS, max_size=40)
_NAME = st.text(alphabet=_CHARACTERS, min_size=1, max_size=20)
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
_TIMINGS = st.dictionaries(
    _NAME,
    st.floats(min_value=0.0, max_value=1e6, allow_nan=False, allow_infinity=False),
    max_size=3,
)


@settings(max_examples=40, deadline=None)
@given(
    source_hash=_NAME,
    profile=_NAME,
    params=st.dictionaries(_NAME, _SCALAR, max_size=5),
    plugins=st.lists(st.tuples(_NAME, _NAME), max_size=5),
)
def test_result_cache_key_is_deterministic_and_order_independent(
    source_hash: str,
    profile: str,
    params: dict[str, JsonScalar],
    plugins: list[tuple[str, str]],
) -> None:
    arguments = {
        "source_hash": source_hash,
        "profile": profile,
        "params": params,
        "plugins": plugins,
        "decode_limits": {"max_bytes": 1024, "max_duration_s": None, "max_decoded_bytes": None},
        "contract_version": CONTRACT_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "schema_version": SCHEMA_VERSION,
    }
    first = build_result_cache_key(**arguments)
    second = build_result_cache_key(**arguments)
    reordered = build_result_cache_key(
        **{
            **arguments,
            "params": dict(reversed(list(params.items()))),
            "plugins": list(reversed(plugins)),
        }
    )

    assert re.fullmatch(r"[0-9a-f]{64}", first)
    assert first == second == reordered


@settings(
    max_examples=20,
    deadline=None,
    # tmp_path 在同一测试内不复位：每条样例使用源文本派生的键，
    # 重复键只会覆盖同一目录中的文件，不影响断言。
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    source=st.text(alphabet=_CHARACTERS, min_size=1, max_size=40),
    values=st.dictionaries(_NAME, _JSON, min_size=1, max_size=4),
    warnings=st.lists(_TEXT, max_size=3),
    timings=_TIMINGS,
)
def test_result_cache_round_trips_arbitrary_results(
    tmp_path: Path,
    source: str,
    values: dict[str, JsonValue],
    warnings: list[str],
    timings: dict[str, float],
) -> None:
    features = {
        name: FeatureResult(
            name=name,
            plugin_version="1.0.0",
            value=value,
            unit="unit",
            confidence=0.5,
            diagnostics={"key": "value"},
        )
        for name, value in values.items()
    }
    result = AnalysisResult(
        source=source,
        profile="test",
        contract_version=CONTRACT_VERSION,
        features=features,
        timings=timings,
        warnings=tuple(warnings),
    )
    cache = AnalysisResultCache(tmp_path)
    key = hashlib.sha256(source.encode("utf-8")).hexdigest()

    assert cache.put(key, result) is True
    restored = cache.get(key)
    assert restored is not None

    assert restored.source == result.source
    assert restored.profile == result.profile
    assert restored.schema_version == result.schema_version
    assert restored.warnings == result.warnings
    assert restored.timings.keys() == result.timings.keys()
    assert all(
        math.isclose(restored.timings[name], value, rel_tol=0.0, abs_tol=0.0) for name, value in result.timings.items()
    )
    assert restored.features.keys() == result.features.keys()
    for name, feature in result.features.items():
        assert restored.features[name] == feature
