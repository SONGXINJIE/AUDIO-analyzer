"""结果级缓存：按源文件与有效分析参数缓存完整 ``AnalysisResult``。

特征级缓存只能跳过插件 ``compute``；解码与预处理仍会执行。结果级缓存在
读取音频前用源文件哈希查表，命中时直接返回整份结果，适合批量重复分析。

缓存键包含：源文件 SHA-256、profile、预处理参数、插件名与版本、解码上限、
契约版本、管线版本与结果 schema 版本。缓存内容为 JSON，原子写入；损坏、
过期或版本不匹配的条目一律视为未命中，不影响正常分析。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from ..contracts import (
    SCHEMA_VERSION,
    AnalysisResult,
    FeatureResult,
    FeatureStatus,
    JsonScalar,
    JsonValue,
)

logger = logging.getLogger(__name__)

RESULT_CACHE_VERSION = 1
_KEY_PATTERN = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class ResultCacheStats:
    """结果缓存计数器快照。"""

    hits: int
    misses: int
    writes: int
    errors: int


def build_result_cache_key(
    *,
    source_hash: str,
    profile: str,
    params: Mapping[str, JsonScalar],
    plugins: Sequence[tuple[str, str]],
    decode_limits: Mapping[str, int | float | None],
    contract_version: int,
    pipeline_version: int,
    schema_version: int,
) -> str:
    """构造确定性的结果缓存键。

    Raises:
        ValueError: 关键字段为空、插件列表非法或参数含非有限浮点。
    """

    if not source_hash:
        raise ValueError("source_hash must not be empty")
    if not profile:
        raise ValueError("profile must not be empty")
    for name, version in plugins:
        if not name or not version:
            raise ValueError("plugin name and version must not be empty")
    payload = {
        "result_cache_version": RESULT_CACHE_VERSION,
        "source_hash": source_hash,
        "profile": profile,
        "params": dict(params),
        "plugins": sorted([name, version] for name, version in plugins),
        "decode_limits": dict(decode_limits),
        "contract_version": contract_version,
        "pipeline_version": pipeline_version,
        "schema_version": schema_version,
    }
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid result cache key payload: {exc}") from exc
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class AnalysisResultCache:
    """基于文件系统的 ``AnalysisResult`` 缓存。"""

    def __init__(self, directory: str | Path, *, ttl_seconds: float | None = None) -> None:
        if ttl_seconds is not None and (not math.isfinite(ttl_seconds) or ttl_seconds <= 0):
            raise ValueError("ttl_seconds must be a positive finite number or None")
        self._directory = Path(directory)
        self._ttl_seconds = ttl_seconds
        self._hits = 0
        self._misses = 0
        self._writes = 0
        self._errors = 0

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def stats(self) -> ResultCacheStats:
        return ResultCacheStats(
            hits=self._hits,
            misses=self._misses,
            writes=self._writes,
            errors=self._errors,
        )

    def get(self, key: str) -> AnalysisResult | None:
        """读取结果；不存在、过期、损坏或版本不符时返回 ``None``。"""

        path = self._path(key)
        try:
            if not path.is_file():
                self._misses += 1
                return None
            if self._is_expired(path):
                self._misses += 1
                return None
            raw = json.loads(path.read_text(encoding="utf-8"))
            result = _decode_result(raw)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            logger.warning("result cache read failed for %s: %s", path, exc, exc_info=True)
            self._errors += 1
            self._misses += 1
            return None
        self._hits += 1
        return result

    def put(self, key: str, result: AnalysisResult) -> bool:
        """原子写入结果；序列化或 I/O 失败返回 ``False``。"""

        if not isinstance(result, AnalysisResult):
            raise TypeError("result must be an AnalysisResult")
        path = self._path(key)
        try:
            payload = json.dumps(
                _encode_result(result),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError) as exc:
            logger.warning("result cache serialisation failed for %s: %s", path, exc, exc_info=True)
            self._errors += 1
            return False
        temporary: Path | None = None
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._directory,
                prefix=f".{key}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(path)
        except OSError as exc:
            logger.warning("result cache write failed for %s: %s", path, exc, exc_info=True)
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    logger.warning("result cache temp cleanup failed: %s", cleanup_error)
            self._errors += 1
            return False
        self._writes += 1
        return True

    def clear(self) -> int:
        """删除缓存目录中的结果文件，返回删除数量。"""

        if not self._directory.is_dir():
            return 0
        removed = 0
        for path in self._directory.glob("*.json"):
            try:
                path.unlink()
            except OSError as exc:
                logger.warning("result cache cleanup failed for %s: %s", path, exc, exc_info=True)
                self._errors += 1
                continue
            removed += 1
        return removed

    def __len__(self) -> int:
        if not self._directory.is_dir():
            return 0
        return sum(1 for _ in self._directory.glob("*.json"))

    def _path(self, key: str) -> Path:
        if not _KEY_PATTERN.fullmatch(key):
            raise ValueError("cache key must be a 64-character lowercase hex string")
        return self._directory / f"{key}.json"

    def _is_expired(self, path: Path) -> bool:
        if self._ttl_seconds is None:
            return False
        return time.time() - path.stat().st_mtime > self._ttl_seconds


def _encode_result(result: AnalysisResult) -> dict[str, object]:
    return {
        "result_cache_version": RESULT_CACHE_VERSION,
        "source": result.source,
        "profile": result.profile,
        "contract_version": result.contract_version,
        "schema_version": result.schema_version,
        "features": {name: dataclasses.asdict(feature) for name, feature in sorted(result.features.items())},
        "timings": dict(result.timings),
        "warnings": list(result.warnings),
        "cached_at": time.time(),
    }


def _decode_result(raw: object) -> AnalysisResult:
    if not isinstance(raw, dict):
        raise TypeError("cached result must be a JSON object")
    data = cast("dict[str, object]", raw)
    if data.get("result_cache_version") != RESULT_CACHE_VERSION:
        raise ValueError("unsupported result cache version")
    features_raw = data["features"]
    if not isinstance(features_raw, dict):
        raise TypeError("cached features must be a JSON object")
    features: dict[str, FeatureResult] = {}
    for name, value in cast("dict[str, object]", features_raw).items():
        if not isinstance(value, dict):
            raise TypeError("invalid cached feature entry")
        features[name] = _decode_feature(cast("dict[str, object]", value))

    timings_raw = data["timings"]
    if not isinstance(timings_raw, dict):
        raise TypeError("cached timings must be a JSON object")
    timings = {
        str(name): float(value)
        for name, value in cast("dict[str, object]", timings_raw).items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }

    warnings_raw = data["warnings"]
    if not isinstance(warnings_raw, list):
        raise TypeError("cached warnings must be a JSON array")
    warnings = tuple(str(item) for item in cast("list[object]", warnings_raw))

    return AnalysisResult(
        source=cast("str", data["source"]),
        profile=cast("str", data["profile"]),
        contract_version=cast("int", data["contract_version"]),
        features=features,
        timings=timings,
        warnings=warnings,
        schema_version=cast("int", data.get("schema_version", SCHEMA_VERSION)),
    )


def _decode_feature(data: dict[str, object]) -> FeatureResult:
    name = data["name"]
    plugin_version = data["plugin_version"]
    unit = data["unit"]
    confidence = data["confidence"]
    diagnostics_raw = data["diagnostics"]
    status = data["status"]
    if not isinstance(name, str) or not isinstance(plugin_version, str) or not isinstance(unit, str):
        raise TypeError("cached feature text fields must be strings")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise TypeError("cached feature confidence must be a number")
    if not isinstance(diagnostics_raw, dict):
        raise TypeError("cached feature diagnostics must be an object")
    diagnostics: dict[str, str] = {}
    for key, value in cast("dict[str, object]", diagnostics_raw).items():
        if not isinstance(value, str):
            raise TypeError("cached feature diagnostics values must be strings")
        diagnostics[key] = value
    if not isinstance(status, str):
        raise TypeError("cached feature status must be a string")
    return FeatureResult(
        name=name,
        plugin_version=plugin_version,
        value=cast("JsonValue", data["value"]),
        unit=unit,
        confidence=float(confidence),
        diagnostics=diagnostics,
        status=cast("FeatureStatus", status),
    )


__all__ = [
    "RESULT_CACHE_VERSION",
    "AnalysisResultCache",
    "ResultCacheStats",
    "build_result_cache_key",
]
