"""插件元数据测试：正常路径、边界与异常。"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from audio_analyzer.contracts import CONTRACT_VERSION, ContractVersionError, PluginMeta


def _meta(**overrides: object) -> PluginMeta:
    data: dict[str, Any] = {
        "name": "rms",
        "version": "1.0.0",
        "contract_version": CONTRACT_VERSION,
        "provides": frozenset({"loudness"}),
        "requires": frozenset(),
    }
    data.update(overrides)
    return PluginMeta(**data)


def test_contract_version_is_one() -> None:
    assert CONTRACT_VERSION == 1


def test_normal_metadata() -> None:
    meta = _meta(requires=frozenset({"decode"}))
    assert meta.name == "rms"
    assert meta.version == "1.0.0"
    assert meta.provides == frozenset({"loudness"})
    assert meta.requires == frozenset({"decode"})


def test_requires_defaults_to_empty() -> None:
    assert _meta().requires == frozenset()


def test_metadata_is_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        _meta().__setattr__("name", "other")


def test_longest_valid_name_and_version() -> None:
    name = "a" * 64
    version = "1" * 64
    assert _meta(name=name, version=version).name == name


@pytest.mark.parametrize("name", ["", "Rms", "r ms", "a" * 65, "../evil", "rms/x", "rms\n"])
def test_invalid_names_are_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="invalid plugin name"):
        _meta(name=name)


@pytest.mark.parametrize("version", ["", "1 0", "v" * 65, "-1", "1.0.0\n"])
def test_invalid_versions_are_rejected(version: str) -> None:
    with pytest.raises(ValueError, match="invalid plugin version"):
        _meta(version=version)


@pytest.mark.parametrize("actual", [0, 2, -1])
def test_contract_version_mismatch_is_rejected(actual: int) -> None:
    with pytest.raises(ContractVersionError) as exc_info:
        _meta(contract_version=actual)
    error = exc_info.value
    assert error.name == "rms"
    assert error.expected == CONTRACT_VERSION
    assert error.actual == actual


def test_empty_provides_is_rejected() -> None:
    with pytest.raises(ValueError, match="provides must not be empty"):
        _meta(provides=frozenset())


def test_empty_capability_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="capability names must not be empty"):
        _meta(provides=frozenset({""}))


def test_self_require_is_rejected() -> None:
    with pytest.raises(ValueError, match="must not require capabilities it provides"):
        _meta(requires=frozenset({"loudness"}))
