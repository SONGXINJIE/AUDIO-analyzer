"""内容寻址缓存测试。"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import cast

import pytest
from pytest_mock import MockerFixture

from audio_analyzer.contracts import FeatureResult, FeatureStatus, JsonScalar
from audio_analyzer.core.cache import CacheStats, FeatureCache, build_cache_key

_KEY = "a" * 64


def _result(name: str = "rms", value: float = 1.0, *, status: FeatureStatus = "ok") -> FeatureResult:
    return FeatureResult(
        name=name,
        plugin_version="1.0.0",
        value=value,
        unit="amplitude",
        confidence=1.0,
        diagnostics={"method": "test"},
        status=status,
    )


def test_build_cache_key_is_deterministic_and_order_independent() -> None:
    first = build_cache_key(
        source_hash="sha256:a",
        plugin_name="rms",
        plugin_version="1.0.0",
        contract_version=1,
        pipeline_version=1,
        params={"target_sr": 22050, "mono": True},
    )
    second = build_cache_key(
        source_hash="sha256:a",
        plugin_name="rms",
        plugin_version="1.0.0",
        contract_version=1,
        pipeline_version=1,
        params={"mono": True, "target_sr": 22050},
    )
    assert first == second
    assert len(first) == 64


@pytest.mark.parametrize(
    ("source_hash", "plugin_name", "plugin_version", "contract_version", "pipeline_version", "params"),
    [
        ("sha256:b", "rms", "1.0.0", 1, 1, {"target_sr": 22050}),
        ("sha256:a", "other", "1.0.0", 1, 1, {"target_sr": 22050}),
        ("sha256:a", "rms", "2.0.0", 1, 1, {"target_sr": 22050}),
        ("sha256:a", "rms", "1.0.0", 2, 1, {"target_sr": 22050}),
        ("sha256:a", "rms", "1.0.0", 1, 2, {"target_sr": 22050}),
        ("sha256:a", "rms", "1.0.0", 1, 1, {"target_sr": 44100}),
    ],
)
def test_build_cache_key_changes_with_each_component(
    source_hash: str,
    plugin_name: str,
    plugin_version: str,
    contract_version: int,
    pipeline_version: int,
    params: dict[str, JsonScalar],
) -> None:
    baseline = build_cache_key(
        source_hash="sha256:a",
        plugin_name="rms",
        plugin_version="1.0.0",
        contract_version=1,
        pipeline_version=1,
        params={"target_sr": 22050},
    )
    assert (
        build_cache_key(
            source_hash=source_hash,
            plugin_name=plugin_name,
            plugin_version=plugin_version,
            contract_version=contract_version,
            pipeline_version=pipeline_version,
            params=params,
        )
        != baseline
    )


def test_build_cache_key_rejects_empty_source_hash() -> None:
    with pytest.raises(ValueError, match="source_hash"):
        build_cache_key(
            source_hash="",
            plugin_name="rms",
            plugin_version="1.0.0",
            contract_version=1,
            pipeline_version=1,
            params={},
        )


def test_build_cache_key_rejects_empty_plugin_name() -> None:
    with pytest.raises(ValueError, match="plugin_name"):
        build_cache_key(
            source_hash="sha256:a",
            plugin_name="",
            plugin_version="1.0.0",
            contract_version=1,
            pipeline_version=1,
            params={},
        )


def test_build_cache_key_rejects_empty_plugin_version() -> None:
    with pytest.raises(ValueError, match="plugin_version"):
        build_cache_key(
            source_hash="sha256:a",
            plugin_name="rms",
            plugin_version="",
            contract_version=1,
            pipeline_version=1,
            params={},
        )


def test_build_cache_key_rejects_non_finite_params() -> None:
    with pytest.raises(ValueError):
        build_cache_key(
            source_hash="sha256:a",
            plugin_name="rms",
            plugin_version="1.0.0",
            contract_version=1,
            pipeline_version=1,
            params={"ratio": math.nan},
        )


def test_put_get_round_trip(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    result = _result(value={"bands": [1.0, 2.0]})
    assert cache.put(_KEY, result) is True
    loaded = cache.get(_KEY)
    assert loaded == result
    assert cache.stats == CacheStats(hits=1, misses=0, writes=1, errors=0)
    assert len(cache) == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_get_missing_returns_none(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    assert cache.get(_KEY) is None
    assert cache.stats.misses == 1


def test_get_invalid_key_raises(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    with pytest.raises(ValueError, match="64-character"):
        cache.get("not-a-key")


def test_get_corrupt_json_returns_none(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    (tmp_path / f"{_KEY}.json").write_text("not json", encoding="utf-8")
    assert cache.get(_KEY) is None
    assert cache.stats.errors == 1
    assert cache.stats.misses == 1


def test_get_invalid_schema_returns_none(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    (tmp_path / f"{_KEY}.json").write_text(json.dumps({"name": "rms"}), encoding="utf-8")
    assert cache.get(_KEY) is None
    assert cache.stats.errors == 1


@pytest.mark.parametrize(
    "payload",
    [
        [],
        "not an object",
        {"name": "", "plugin_version": "1.0.0", "value": 1.0, "unit": "u", "confidence": 1.0, "diagnostics": {}},
        {"name": "rms", "plugin_version": "", "value": 1.0, "unit": "u", "confidence": 1.0, "diagnostics": {}},
        {"name": "rms", "plugin_version": "1.0.0", "value": 1.0, "unit": 1, "confidence": 1.0, "diagnostics": {}},
        {"name": "rms", "plugin_version": "1.0.0", "unit": "u", "confidence": 1.0, "diagnostics": {}},
        {
            "name": "rms",
            "plugin_version": "1.0.0",
            "value": 1.0,
            "unit": "u",
            "confidence": 1.0,
            "diagnostics": {"a": 1},
        },
        {"name": "rms", "plugin_version": "1.0.0", "value": 1.0, "unit": "u", "confidence": 2.0, "diagnostics": {}},
        {
            "name": "rms",
            "plugin_version": "1.0.0",
            "value": 1.0,
            "unit": "u",
            "confidence": 1.0,
            "diagnostics": {},
            "status": "unknown",
        },
    ],
)
def test_get_rejects_invalid_entries(tmp_path: Path, payload: object) -> None:
    (tmp_path / f"{_KEY}.json").write_text(json.dumps(payload), encoding="utf-8")
    cache = FeatureCache(tmp_path)
    assert cache.get(_KEY) is None
    assert cache.stats.errors == 1
    assert cache.stats.misses == 1


def test_directory_property(tmp_path: Path) -> None:
    assert FeatureCache(tmp_path).directory == tmp_path


def test_ttl_expiry_returns_none(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path, ttl_seconds=1.0)
    assert cache.put(_KEY, _result()) is True
    path = tmp_path / f"{_KEY}.json"
    old = path.stat().st_mtime - 10
    os.utime(path, (old, old))
    assert cache.get(_KEY) is None
    assert cache.stats.misses == 1


@pytest.mark.parametrize("ttl", [0.0, -1.0, math.inf, math.nan])
def test_invalid_ttl_is_rejected(tmp_path: Path, ttl: float) -> None:
    with pytest.raises(ValueError, match="ttl_seconds"):
        FeatureCache(tmp_path, ttl_seconds=ttl)


def test_put_rejects_non_feature_result(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    with pytest.raises(TypeError, match="FeatureResult"):
        cache.put(_KEY, cast("FeatureResult", "not-a-result"))


def test_clear_removes_entries(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path)
    cache.put(_KEY, _result())
    cache.put("b" * 64, _result("other"))
    assert cache.clear() == 2
    assert len(cache) == 0
    assert cache.clear() == 0


def test_clear_missing_directory_returns_zero(tmp_path: Path) -> None:
    cache = FeatureCache(tmp_path / "missing")
    assert cache.clear() == 0
    assert len(cache) == 0


def test_put_io_failure_returns_false(tmp_path: Path) -> None:
    blocker = tmp_path / "cache"
    blocker.write_text("not a directory", encoding="utf-8")
    cache = FeatureCache(blocker)
    assert cache.put(_KEY, _result()) is False
    assert cache.stats.errors == 1


def test_put_serialisation_failure_returns_false(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch("audio_analyzer.core.cache.json.dumps", side_effect=TypeError("not serialisable"))
    cache = FeatureCache(tmp_path)
    assert cache.put(_KEY, _result()) is False
    assert cache.stats == CacheStats(errors=1)


def test_put_replace_failure_cleans_temp_file(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.object(Path, "replace", side_effect=OSError("disk full"))
    cache = FeatureCache(tmp_path)
    assert cache.put(_KEY, _result()) is False
    assert cache.stats.errors == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_put_cleanup_failure_still_counts_error(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.object(Path, "replace", side_effect=OSError("disk full"))
    mocker.patch.object(Path, "unlink", side_effect=OSError("locked"))
    cache = FeatureCache(tmp_path)
    assert cache.put(_KEY, _result()) is False
    assert cache.stats.errors == 1


def test_clear_io_failure_counts_error(tmp_path: Path, mocker: MockerFixture) -> None:
    cache = FeatureCache(tmp_path)
    assert cache.put(_KEY, _result()) is True
    mocker.patch.object(Path, "unlink", side_effect=OSError("locked"))
    assert cache.clear() == 0
    assert cache.stats.errors == 1
