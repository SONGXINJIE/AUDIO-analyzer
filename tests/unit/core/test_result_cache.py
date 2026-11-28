"""结果级缓存测试：键、序列化、TTL 与损坏恢复。"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

import pytest

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisResult,
    FeatureResult,
    JsonScalar,
    JsonValue,
)
from audio_analyzer.core.result_cache import (
    RESULT_CACHE_VERSION,
    AnalysisResultCache,
    ResultCacheStats,
    build_result_cache_key,
)

_KEY = "a" * 64


def _feature(name: str = "rms", value: object = 1.0) -> FeatureResult:
    return FeatureResult(
        name=name,
        plugin_version="1.0.0",
        value=cast("JsonValue", value),
        unit="unit",
        confidence=1.0,
        diagnostics={"method": "test"},
    )


def _result() -> AnalysisResult:
    return AnalysisResult(
        source="track.flac",
        profile="test",
        contract_version=CONTRACT_VERSION,
        features={"rms": _feature("rms", 1.0), "mfcc": _feature("mfcc", [1.0, 2.0, 3.0])},
        timings={"decode": 0.1, "preprocess": 0.2, "analysis": 0.3, "wall": 0.6},
        warnings=("demo warning",),
        schema_version=SCHEMA_VERSION,
    )


@dataclass(frozen=True, slots=True)
class _KeyInputs:
    source_hash: str = "sha256:abc"
    profile: str = "test"
    params: Mapping[str, JsonScalar] = field(default_factory=lambda: {"target_sr": 22050, "mono": True})
    plugins: tuple[tuple[str, str], ...] = (("rms", "1.0.0"), ("peak", "1.0.0"))
    decode_limits: Mapping[str, int | float | None] = field(
        default_factory=lambda: {
            "max_bytes": 1024,
            "max_duration_s": 60.0,
            "max_decoded_bytes": 2048,
        }
    )
    contract_version: int = CONTRACT_VERSION
    pipeline_version: int = 1
    schema_version: int = SCHEMA_VERSION


def _key(inputs: _KeyInputs | None = None) -> str:
    item = inputs or _KeyInputs()
    return build_result_cache_key(
        source_hash=item.source_hash,
        profile=item.profile,
        params=item.params,
        plugins=item.plugins,
        decode_limits=item.decode_limits,
        contract_version=item.contract_version,
        pipeline_version=item.pipeline_version,
        schema_version=item.schema_version,
    )


def test_key_is_deterministic_and_order_independent() -> None:
    first = _key()
    second = _key(
        _KeyInputs(
            params={"mono": True, "target_sr": 22050},
            plugins=(("peak", "1.0.0"), ("rms", "1.0.0")),
        )
    )
    assert first == second
    assert len(first) == 64


@pytest.mark.parametrize(
    "inputs",
    [
        replace(_KeyInputs(), source_hash="sha256:def"),
        replace(_KeyInputs(), profile="other"),
        replace(_KeyInputs(), params={"target_sr": 44100, "mono": True}),
        replace(_KeyInputs(), plugins=(("rms", "2.0.0"), ("peak", "1.0.0"))),
        replace(
            _KeyInputs(),
            decode_limits={"max_bytes": 2048, "max_duration_s": 60.0, "max_decoded_bytes": 2048},
        ),
        replace(_KeyInputs(), pipeline_version=2),
        replace(_KeyInputs(), schema_version=2),
    ],
)
def test_key_changes_with_each_component(inputs: _KeyInputs) -> None:
    assert _key(inputs) != _key()


@pytest.mark.parametrize(
    "inputs",
    [
        replace(_KeyInputs(), source_hash=""),
        replace(_KeyInputs(), profile=""),
        replace(_KeyInputs(), plugins=(("", "1.0.0"),)),
        replace(_KeyInputs(), params={"ratio": math.nan}),
    ],
)
def test_key_rejects_invalid_payload(inputs: _KeyInputs) -> None:
    with pytest.raises(ValueError):
        _key(inputs)


def test_put_get_round_trip(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    result = _result()
    assert cache.put(_KEY, result) is True
    assert cache.get(_KEY) == result
    assert cache.stats == ResultCacheStats(hits=1, misses=0, writes=1, errors=0)
    assert len(cache) == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_get_missing_returns_none(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    assert cache.get(_KEY) is None
    assert cache.stats.misses == 1


def test_invalid_key_raises(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    with pytest.raises(ValueError, match="64-character"):
        cache.get("not-a-key")


def test_corrupt_json_returns_none(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    (tmp_path / f"{_KEY}.json").write_text("{not json", encoding="utf-8")
    assert cache.get(_KEY) is None
    assert cache.stats.errors == 1
    assert cache.stats.misses == 1


def test_unsupported_version_returns_none(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    path = tmp_path / f"{_KEY}.json"
    path.write_text(
        json.dumps({"result_cache_version": RESULT_CACHE_VERSION + 1}),
        encoding="utf-8",
    )
    assert cache.get(_KEY) is None
    assert cache.stats.errors == 1


def test_expired_entry_returns_none(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path, ttl_seconds=1.0)
    assert cache.put(_KEY, _result()) is True
    old = 1.0
    os.utime(tmp_path / f"{_KEY}.json", (old, old))
    assert cache.get(_KEY) is None
    assert cache.stats.misses == 1


def test_clear_removes_entries(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    assert cache.put(_KEY, _result()) is True
    assert cache.clear() == 1
    assert len(cache) == 0


def test_put_rejects_wrong_type(tmp_path: Path) -> None:
    cache = AnalysisResultCache(tmp_path)
    with pytest.raises(TypeError):
        cache.put(_KEY, cast("AnalysisResult", "not-a-result"))
