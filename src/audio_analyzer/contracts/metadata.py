"""插件元数据与契约版本。

本模块只允许导入 Python 标准库及同层的 ``errors``。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from .errors import ContractVersionError

CONTRACT_VERSION: Final[int] = 1

_PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")


@dataclass(frozen=True, slots=True)
class PluginMeta:
    """插件的能力声明与版本信息。

    Attributes:
        name: 插件唯一名称，小写字母开头，仅含 a-z / 0-9 / _ . -，最长 64 字符。
        version: 插件自身版本字符串，最长 64 字符。
        contract_version: 声明遵循的契约主版本，必须与 ``CONTRACT_VERSION`` 一致。
        provides: 本插件提供的能力集合，不得为空。
        requires: 本插件依赖的能力集合，不得与 ``provides`` 重叠。
    """

    name: str
    version: str
    contract_version: int
    provides: frozenset[str]
    requires: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not _PLUGIN_NAME_PATTERN.fullmatch(self.name):
            raise ValueError(f"invalid plugin name: {self.name!r}")
        if not _VERSION_PATTERN.fullmatch(self.version):
            raise ValueError(f"invalid plugin version: {self.version!r}")
        if self.contract_version != CONTRACT_VERSION:
            raise ContractVersionError(
                name=self.name,
                expected=CONTRACT_VERSION,
                actual=self.contract_version,
            )
        if not self.provides:
            raise ValueError("provides must not be empty")
        for capability in (*self.provides, *self.requires):
            if not capability:
                raise ValueError("capability names must not be empty")
        overlap = self.provides & self.requires
        if overlap:
            raise ValueError(f"a plugin must not require capabilities it provides: {sorted(overlap)}")
