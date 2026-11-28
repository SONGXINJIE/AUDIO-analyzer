"""契约层异常测试：继承关系、消息格式与可诊断字段。"""

from __future__ import annotations

import pickle

import pytest

from audio_analyzer.contracts import (
    AudioAnalyzerError,
    ConfigError,
    ContractVersionError,
    DecodeError,
    PluginError,
)


def test_all_errors_derive_from_base() -> None:
    for error_type in (DecodeError, ConfigError, PluginError, ContractVersionError):
        assert issubclass(error_type, AudioAnalyzerError)


def test_decode_and_config_errors_are_instantiable() -> None:
    assert str(DecodeError("missing file")) == "missing file"
    assert str(ConfigError("bad profile")) == "bad profile"


def test_plugin_error_carries_plugin_and_stage() -> None:
    error = PluginError("rms", "compute", "input is empty")
    assert error.plugin == "rms"
    assert error.stage == "compute"
    assert str(error) == "[rms/compute] input is empty"


def test_contract_version_error_is_diagnosable() -> None:
    error = ContractVersionError("legacy", expected=1, actual=7)
    assert error.name == "legacy"
    assert error.expected == 1
    assert error.actual == 7
    assert "legacy" in str(error)
    assert "7" in str(error)
    assert "expected 1" in str(error)


def test_plugin_error_is_catchable_as_base() -> None:
    with pytest.raises(AudioAnalyzerError):
        raise PluginError("rms", "compute", "failed")


def test_plugin_error_survives_pickle_round_trip() -> None:
    error = PluginError("rms", "compute", "input is empty")
    restored = pickle.loads(pickle.dumps(error))
    assert isinstance(restored, PluginError)
    assert restored.plugin == "rms"
    assert restored.stage == "compute"
    assert restored.message == "input is empty"
    assert str(restored) == str(error)
