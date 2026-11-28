"""核心层错误分类与降级策略测试。"""

from __future__ import annotations

import pytest

from audio_analyzer.contracts import ConfigError, DecodeError, PluginError
from audio_analyzer.core.errors import (
    MAX_ERROR_MESSAGE_LENGTH,
    ErrorLevel,
    classify_exception,
    degraded_result,
    truncate_error_message,
    warning_message,
)


@pytest.mark.parametrize(
    ("exc", "level"),
    [
        (KeyboardInterrupt(), ErrorLevel.SYSTEM),
        (SystemExit(1), ErrorLevel.SYSTEM),
        (GeneratorExit(), ErrorLevel.SYSTEM),
        (MemoryError(), ErrorLevel.SYSTEM),
        (DecodeError("bad file"), ErrorLevel.INPUT),
        (ConfigError("bad profile"), ErrorLevel.INPUT),
        (PluginError("rms", "compute", "boom"), ErrorLevel.PLUGIN),
        (ValueError("bad value"), ErrorLevel.PLUGIN),
        (TimeoutError("slow"), ErrorLevel.PLUGIN),
    ],
)
def test_classify_exception(exc: BaseException, level: ErrorLevel) -> None:
    assert classify_exception(exc) is level


def test_truncate_short_message_is_unchanged() -> None:
    assert truncate_error_message(ValueError("short")) == "short"


def test_truncate_long_message_to_limit() -> None:
    message = "x" * (MAX_ERROR_MESSAGE_LENGTH + 50)
    assert len(truncate_error_message(ValueError(message))) == MAX_ERROR_MESSAGE_LENGTH


def test_truncate_empty_message_falls_back_to_type_name() -> None:
    assert truncate_error_message(ValueError()) == "ValueError"


def test_warning_message_contains_plugin_and_error() -> None:
    assert warning_message("rms", ValueError("boom")) == "rms: boom"


def test_degraded_result_preserves_diagnostics() -> None:
    error = PluginError("rms", "compute", "boom")
    result = degraded_result(plugin_name="rms", plugin_version="1.0.0", exc=error, stage=error.stage)
    assert result.name == "rms"
    assert result.plugin_version == "1.0.0"
    assert result.value is None
    assert result.unit == ""
    assert result.confidence == 0.0
    assert result.status == "degraded"
    assert result.diagnostics == {
        "stage": "compute",
        "error_type": "PluginError",
        "error": "[rms/compute] boom",
    }


def test_degraded_result_rejects_empty_stage() -> None:
    with pytest.raises(ValueError, match="stage must not be empty"):
        degraded_result(plugin_name="rms", plugin_version="1.0.0", exc=ValueError("boom"), stage="")
