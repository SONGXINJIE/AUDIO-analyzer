"""插件注册表。

职责（设计规格 §4.2 / §5.2）：

- 按插件名注册，拒绝重复名称与重复能力声明。
- 校验插件至少实现 ``Codec`` / ``FeatureExtractor`` / ``Reporter`` 之一。
- 加载期冻结，运行期只读。
- 依 ``PluginMeta.requires`` 构建能力依赖 DAG，拒绝缺失依赖与环。
- ``discover(source)`` 从内置源发现插件；当前只支持可调用源，不实现
  ``entry_points`` 或远程市场。

注册表不 import 任何具体插件模块：``core`` 只认识 ``contracts`` 中的协议。
"""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from ..contracts import Codec, ConfigError, FeatureExtractor, JsonScalar, PluginMeta, Reporter

type PluginKind = Literal["codec", "feature", "reporter"]
type PluginSource = Callable[[], Iterable[object]]
type PluginParams = Mapping[str, Mapping[str, JsonScalar]]
type PluginFactory = Callable[[PluginParams], Iterable[object]]


@dataclass(frozen=True, slots=True)
class PluginRecord:
    """一条已注册插件记录。"""

    meta: PluginMeta
    plugin: object
    kind: PluginKind


class PluginRegistry:
    """插件注册、能力索引与依赖排序。"""

    def __init__(self) -> None:
        self._records: dict[str, PluginRecord] = {}
        self._capability_owners: dict[str, str] = {}
        self._frozen = False

    @property
    def is_frozen(self) -> bool:
        """注册表是否已冻结。"""

        return self._frozen

    def register(self, plugin: object) -> PluginRecord:
        """注册单个插件，返回记录。

        Raises:
            ConfigError: 注册表已冻结、插件缺少合法 ``meta``、未实现任何协议、
                名称重复或能力重复。
        """

        if self._frozen:
            raise ConfigError("registry is frozen")
        meta = getattr(plugin, "meta", None)
        if not isinstance(meta, PluginMeta):
            raise ConfigError("plugin must expose a PluginMeta via .meta")
        kind = _detect_kind(plugin)
        if kind is None:
            raise ConfigError(f"plugin {meta.name!r} does not implement Codec, FeatureExtractor or Reporter")
        if meta.name in self._records:
            raise ConfigError(f"duplicate plugin name: {meta.name!r}")
        for capability in sorted(meta.provides):
            owner = self._capability_owners.get(capability)
            if owner is not None:
                raise ConfigError(f"capability {capability!r} already provided by plugin {owner!r}")

        record = PluginRecord(meta=meta, plugin=plugin, kind=kind)
        self._records[meta.name] = record
        for capability in meta.provides:
            self._capability_owners[capability] = meta.name
        return record

    def register_all(self, plugins: Iterable[object]) -> tuple[PluginRecord, ...]:
        """按顺序注册多个插件；任一失败时回滚本次全部注册。"""

        records: list[PluginRecord] = []
        records_snapshot = dict(self._records)
        owners_snapshot = dict(self._capability_owners)
        try:
            for plugin in plugins:
                records.append(self.register(plugin))
        except BaseException:
            self._records = records_snapshot
            self._capability_owners = owners_snapshot
            raise
        return tuple(records)

    def freeze(self) -> None:
        """冻结注册表并校验依赖 DAG。

        Raises:
            ConfigError: 存在缺失依赖或依赖环。
        """

        if self._frozen:
            return
        self.resolve_order()
        self._frozen = True

    def get(self, name: str) -> PluginRecord:
        """按名称取插件记录。"""

        try:
            return self._records[name]
        except KeyError as exc:
            raise ConfigError(f"unknown plugin: {name!r}") from exc

    def find(self, name: str) -> PluginRecord | None:
        """按名称查找插件，不存在返回 ``None``。"""

        return self._records.get(name)

    def capability_owner(self, capability: str) -> PluginRecord | None:
        """返回提供某能力的插件记录。"""

        name = self._capability_owners.get(capability)
        return None if name is None else self._records[name]

    def records(self) -> tuple[PluginRecord, ...]:
        """按名称排序返回全部插件。"""

        return tuple(self._records[name] for name in sorted(self._records))

    def feature_extractors(self) -> tuple[PluginRecord, ...]:
        """按名称排序返回全部特征提取器。"""

        return tuple(record for record in self.records() if record.kind == "feature")

    def codecs(self) -> tuple[PluginRecord, ...]:
        """按名称排序返回全部编解码器。"""

        return tuple(record for record in self.records() if record.kind == "codec")

    def reporters(self) -> tuple[PluginRecord, ...]:
        """按名称排序返回全部报告器。"""

        return tuple(record for record in self.records() if record.kind == "reporter")

    def names(self) -> tuple[str, ...]:
        """按名称排序返回全部插件名。"""

        return tuple(sorted(self._records))

    def resolve_order(self, names: Iterable[str] | None = None) -> tuple[PluginRecord, ...]:
        """返回满足能力依赖的确定性拓扑顺序。

        ``names`` 为 ``None`` 时选择全部插件；否则只选择指定插件及其递归依赖。
        依赖按 ``PluginMeta.requires`` 中的能力名解析，能力必须唯一对应一个插件。

        Raises:
            ConfigError: 插件不存在、能力缺失或依赖成环。
        """

        selected = set(self._records) if names is None else set(names)
        for name in sorted(selected):
            self.get(name)

        pending = list(selected)
        while pending:
            name = pending.pop()
            record = self._records[name]
            for capability in sorted(record.meta.requires):
                owner_name = self._capability_owners.get(capability)
                if owner_name is None:
                    raise ConfigError(f"plugin {name!r} requires missing capability {capability!r}")
                if owner_name not in selected:
                    selected.add(owner_name)
                    pending.append(owner_name)

        dependencies: dict[str, set[str]] = {name: set() for name in selected}
        dependents: dict[str, set[str]] = {name: set() for name in selected}
        for name in selected:
            for capability in self._records[name].meta.requires:
                owner_name = self._capability_owners[capability]
                if owner_name in selected:
                    dependencies[name].add(owner_name)
                    dependents[owner_name].add(name)

        indegree = {name: len(dependencies[name]) for name in selected}
        ready = [name for name, degree in indegree.items() if degree == 0]
        heapq.heapify(ready)
        order: list[str] = []
        while ready:
            name = heapq.heappop(ready)
            order.append(name)
            for dependent in sorted(dependents[name]):
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    heapq.heappush(ready, dependent)

        if len(order) != len(selected):
            cyclic = sorted(selected - set(order))
            raise ConfigError(f"cyclic plugin dependency detected: {', '.join(cyclic)}")
        return tuple(self._records[name] for name in order)

    def discover(self, source: PluginSource) -> tuple[PluginRecord, ...]:
        """从内置源发现插件、注册并冻结。

        ``source`` 是无参可调用对象，返回插件实例的可迭代集合。未来新增
        ``entry_points`` 源时只需替换该参数，不改变调用方签名（设计规格 D-2）。
        """

        records = self.register_all(source())
        self.freeze()
        return records

    def __len__(self) -> int:
        return len(self._records)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._records


def _detect_kind(plugin: object) -> PluginKind | None:
    """按结构协议识别插件类型；多协议实现按 codec → feature → reporter 优先。"""

    if isinstance(plugin, Codec):
        return "codec"
    if isinstance(plugin, FeatureExtractor):
        return "feature"
    if isinstance(plugin, Reporter):
        return "reporter"
    return None


__all__ = ["PluginKind", "PluginRecord", "PluginRegistry", "PluginSource"]
