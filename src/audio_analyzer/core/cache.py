"""内容寻址缓存。

缓存键由 ``source_hash + 插件名 + 插件版本 + 契约版本 + 参数摘要`` 计算，
只缓存 ``FeatureResult``。序列化格式为 JSON，显式校验 schema，禁用 pickle，
从根上消除反序列化 RCE 面（设计规格 D-8 / D-10 / §7.2）。

写入使用同目录临时文件 + ``Path.replace()`` 原子替换，避免并发写坏；缓存
读写失败不阻断分析，``put`` 返回 ``False`` 并记录 warning。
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
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from ..contracts import FeatureResult, FeatureStatus, JsonScalar, JsonValue

logger = logging.getLogger(__name__)

_CACHE_KEY_PATTERN = re.compile(r"^[0-9a-f]{64}$")

# 预处理 / 特征算法的管线版本。算法语义变化时递增，使旧缓存键自然失效。
# 2: 频谱频率轴改为预处理后的有效采样率（阶段 17）。
PIPELINE_VERSION = 2


@dataclass(frozen=True, slots=True)
class CacheStats:
    """缓存计数器快照。"""

    hits: int = 0
    misses: int = 0
    writes: int = 0
    errors: int = 0


def build_cache_key(
    *,
    source_hash: str,
    plugin_name: str,
    plugin_version: str,
    contract_version: int,
    pipeline_version: int,
    params: Mapping[str, JsonScalar],
) -> str:
    """计算内容寻址缓存键（SHA-256 十六进制摘要）。

    参数使用规范化 JSON（键排序、紧凑分隔符、禁止 NaN / Inf），保证同一逻辑
    参数在不同字典插入顺序下得到相同键。``pipeline_version`` 隔离预处理 /
    特征算法变化前后的缓存，避免复用语义已变化的旧结果。
    """

    if not source_hash:
        raise ValueError("source_hash must not be empty")
    if not plugin_name:
        raise ValueError("plugin_name must not be empty")
    if not plugin_version:
        raise ValueError("plugin_version must not be empty")
    payload = {
        "source_hash": source_hash,
        "plugin_name": plugin_name,
        "plugin_version": plugin_version,
        "contract_version": contract_version,
        "pipeline_version": pipeline_version,
        "params": params,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class FeatureCache:
    """基于文件系统的 ``FeatureResult`` 缓存。

    Args:
        directory: 缓存目录；不存在时在首次写入时创建。
        ttl_seconds: 可选的生存时间；超过 TTL 的条目视为未命中。
    """

    def __init__(self, directory: str | Path, *, ttl_seconds: float | None = None) -> None:
        if ttl_seconds is not None and (not math.isfinite(ttl_seconds) or ttl_seconds <= 0):
            raise ValueError("ttl_seconds must be a positive finite number or None")
        self._directory = Path(directory)
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._writes = 0
        self._errors = 0

    @property
    def directory(self) -> Path:
        """缓存目录。"""

        return self._directory

    @property
    def stats(self) -> CacheStats:
        """返回当前计数器快照。"""

        with self._lock:
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                writes=self._writes,
                errors=self._errors,
            )

    def get(self, key: str) -> FeatureResult | None:
        """读取缓存；不存在、过期或内容非法时返回 ``None``。"""

        path = self._path(key)
        try:
            if not path.is_file():
                self._count_miss()
                return None
            if self._is_expired(path):
                self._count_miss()
                return None
            raw = json.loads(path.read_text(encoding="utf-8"))
            result = _decode_feature_result(raw)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # 缓存损坏视为未命中，不阻断分析；记录 warning 保留排查上下文。
            logger.warning("cache read failed for %s: %s", path, exc, exc_info=True)
            self._count_error()
            self._count_miss()
            return None
        self._count_hit()
        return result

    def put(self, key: str, result: FeatureResult) -> bool:
        """原子写入缓存；成功返回 ``True``，I/O 或序列化失败返回 ``False``。

        缓存失败不阻断分析：序列化与写入错误都会记录 warning 并返回 ``False``。
        """

        if not isinstance(result, FeatureResult):
            raise TypeError("result must be a FeatureResult")
        path = self._path(key)
        try:
            payload = json.dumps(
                dataclasses.asdict(result),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError) as exc:
            # 缓存序列化失败不应阻断分析；记录 warning 并返回未写入。
            logger.warning("cache serialisation failed for %s: %s", path, exc, exc_info=True)
            self._count_error()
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
            logger.warning("cache write failed for %s: %s", path, exc, exc_info=True)
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    logger.warning("cache temp cleanup failed for %s: %s", temporary, cleanup_error)
            self._count_error()
            return False
        self._count_write()
        return True

    def clear(self) -> int:
        """删除缓存目录中的 ``*.json`` 文件，返回删除数量。"""

        if not self._directory.is_dir():
            return 0
        removed = 0
        for path in self._directory.glob("*.json"):
            try:
                path.unlink()
            except OSError as exc:
                logger.warning("cache cleanup failed for %s: %s", path, exc, exc_info=True)
                self._count_error()
                continue
            removed += 1
        return removed

    def __len__(self) -> int:
        if not self._directory.is_dir():
            return 0
        return sum(1 for _ in self._directory.glob("*.json"))

    def _path(self, key: str) -> Path:
        if not _CACHE_KEY_PATTERN.fullmatch(key):
            raise ValueError("cache key must be a 64-character lowercase hex string")
        return self._directory / f"{key}.json"

    def _is_expired(self, path: Path) -> bool:
        if self._ttl_seconds is None:
            return False
        return time.time() - path.stat().st_mtime > self._ttl_seconds

    def _count_hit(self) -> None:
        with self._lock:
            self._hits += 1

    def _count_miss(self) -> None:
        with self._lock:
            self._misses += 1

    def _count_write(self) -> None:
        with self._lock:
            self._writes += 1

    def _count_error(self) -> None:
        with self._lock:
            self._errors += 1


def _decode_feature_result(raw: object) -> FeatureResult:
    """把缓存 JSON 解码为 ``FeatureResult``，并显式校验字段类型。"""

    if not isinstance(raw, dict):
        raise ValueError("cache entry must be a JSON object")
    data = cast("dict[str, object]", raw)

    name = data.get("name")
    plugin_version = data.get("plugin_version")
    unit = data.get("unit")
    if not isinstance(name, str) or not name:
        raise ValueError("cache entry has invalid 'name'")
    if not isinstance(plugin_version, str) or not plugin_version:
        raise ValueError("cache entry has invalid 'plugin_version'")
    if not isinstance(unit, str):
        raise ValueError("cache entry has invalid 'unit'")
    if "value" not in data:
        raise ValueError("cache entry is missing 'value'")

    return FeatureResult(
        name=name,
        plugin_version=plugin_version,
        value=cast("JsonValue", data["value"]),
        unit=unit,
        confidence=cast(float, data.get("confidence")),
        diagnostics=cast("Mapping[str, str]", data.get("diagnostics")),
        status=cast(FeatureStatus, data.get("status", "ok")),
    )


__all__ = ["PIPELINE_VERSION", "CacheStats", "FeatureCache", "build_cache_key"]
