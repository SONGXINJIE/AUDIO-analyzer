"""契约层数据模型测试：正常路径、边界条件与异常输入。"""

from __future__ import annotations

import dataclasses
import json
import math
from typing import Any

import pytest

from audio_analyzer.contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    DecodeLimits,
    FeatureResult,
)
from audio_analyzer.contracts.models import _validate_json_value


def _segment(**overrides: object) -> AudioSegment:
    data: dict[str, Any] = {
        "samples": (0.0, 0.5, -0.5),
        "sample_rate": 22050,
        "channels": 1,
        "duration_s": 3 / 22050,
        "source_hash": "sha256:abc123",
    }
    data.update(overrides)
    return AudioSegment(**data)


def _limits(**overrides: object) -> DecodeLimits:
    data: dict[str, Any] = {"max_bytes": 64 * 1024 * 1024, "max_duration_s": 600.0}
    data.update(overrides)
    return DecodeLimits(**data)


def _context(**overrides: object) -> AnalysisContext:
    data: dict[str, Any] = {
        "segment": _segment(),
        "preprocessed": (0.0, 0.5, -0.5),
        "params": {"target_sr": 22050, "mono": True},
        "profile": "fast",
    }
    data.update(overrides)
    return AnalysisContext(**data)


def _feature(**overrides: object) -> FeatureResult:
    data: dict[str, Any] = {
        "name": "loudness",
        "plugin_version": "1.0.0",
        "value": -14.2,
        "unit": "LUFS",
        "confidence": 0.95,
        "diagnostics": {"method": "rms"},
        "status": "ok",
    }
    data.update(overrides)
    return FeatureResult(**data)


def _result(**overrides: object) -> AnalysisResult:
    data: dict[str, Any] = {
        "source": "track.flac",
        "profile": "fast",
        "contract_version": CONTRACT_VERSION,
        "features": {"loudness": _feature()},
        "timings": {"decode": 0.12},
        "warnings": (),
        "schema_version": SCHEMA_VERSION,
    }
    data.update(overrides)
    return AnalysisResult(**data)


class TestJsonValueValidation:
    @pytest.mark.parametrize(
        "value",
        [None, True, False, 0, 1.5, "text", [], {}, [1, {"a": [True, None]}]],
    )
    def test_accepts_json_serialisable_values(self, value: object) -> None:
        _validate_json_value(value)

    @pytest.mark.parametrize("value", [{1, 2}, (1, 2), b"bytes", object(), {"a": (1,)}])
    def test_rejects_non_serialisable_types(self, value: object) -> None:
        with pytest.raises(TypeError):
            _validate_json_value(value)

    @pytest.mark.parametrize(
        "value",
        [math.nan, math.inf, -math.inf, [1, math.nan], {"a": {"b": math.inf}}],
    )
    def test_rejects_non_finite_floats(self, value: object) -> None:
        with pytest.raises(ValueError):
            _validate_json_value(value)

    def test_rejects_non_string_mapping_keys(self) -> None:
        with pytest.raises(TypeError, match="non-string key"):
            _validate_json_value({1: "x"})

    def test_error_path_locates_nested_values(self) -> None:
        with pytest.raises(ValueError, match=r"value\['items'\]\[0\]"):
            _validate_json_value({"items": [math.nan]})


class TestAudioSegment:
    def test_normal_fields(self) -> None:
        segment = _segment()
        assert segment.sample_rate == 22050
        assert segment.channels == 1
        assert segment.source_hash == "sha256:abc123"
        assert segment.duration_s == pytest.approx(3 / 22050)
        assert tuple(segment.samples) == (0.0, 0.5, -0.5)

    def test_single_sample_is_allowed(self) -> None:
        assert len(_segment(samples=(0.0,)).samples) == 1

    def test_zero_duration_is_allowed(self) -> None:
        assert _segment(duration_s=0.0).duration_s == 0.0

    def test_stereo_is_allowed(self) -> None:
        assert _segment(channels=2).channels == 2

    def test_is_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            _segment().sample_rate = 44100  # type: ignore[misc]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"samples": ()},
            {"sample_rate": 0},
            {"sample_rate": -1},
            {"channels": 0},
            {"channels": -1},
            {"duration_s": -1.0},
            {"duration_s": math.nan},
            {"duration_s": math.inf},
            {"source_hash": ""},
        ],
    )
    def test_rejects_invalid_fields(self, overrides: dict[str, object]) -> None:
        with pytest.raises(ValueError):
            _segment(**overrides)


class TestDecodeLimits:
    def test_normal_fields(self) -> None:
        limits = _limits()
        assert limits.max_bytes == 64 * 1024 * 1024
        assert limits.max_duration_s == 600.0
        assert limits.max_decoded_bytes is None

    def test_explicit_decoded_byte_limit(self) -> None:
        limits = _limits(max_decoded_bytes=1024)
        assert limits.max_decoded_bytes == 1024

    @pytest.mark.parametrize(
        "overrides",
        [
            {"max_bytes": 0},
            {"max_bytes": -1},
            {"max_duration_s": 0.0},
            {"max_duration_s": -1.0},
            {"max_duration_s": math.nan},
            {"max_duration_s": math.inf},
            {"max_decoded_bytes": 0},
            {"max_decoded_bytes": -1},
        ],
    )
    def test_rejects_invalid_limits(self, overrides: dict[str, object]) -> None:
        with pytest.raises(ValueError):
            _limits(**overrides)

    def test_is_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            _limits().__setattr__("max_bytes", 1)


class TestAnalysisContext:
    def test_normal_fields(self) -> None:
        context = _context()
        assert context.profile == "fast"
        assert context.params["target_sr"] == 22050
        assert tuple(context.preprocessed) == (0.0, 0.5, -0.5)
        assert context.segment.sample_rate == 22050

    def test_is_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            _context().__setattr__("profile", "accurate")

    def test_memo_is_per_instance(self) -> None:
        first = _context()
        second = _context()
        first.memo["marker"] = 1
        assert "marker" not in second.memo

    def test_memo_is_excluded_from_equality(self) -> None:
        first = _context()
        second = _context()
        first.memo["marker"] = 1
        assert first == second

    def test_feature_names_default_to_empty(self) -> None:
        assert _context().feature_names == frozenset()

    def test_feature_names_is_excluded_from_equality(self) -> None:
        first = _context(feature_names=frozenset({"mfcc"}))
        second = _context()
        assert first == second

    @pytest.mark.parametrize(
        "overrides",
        [
            {"preprocessed": ()},
            {"profile": ""},
            {"params": {"ratio": math.nan}},
            {"params": {"ratio": {1, 2}}},
            {"params": {"nested": [1, 2]}},
            {"params": {"nested": {"a": 1}}},
            {"params": {1: 1}},
            {"memo": ()},
            {"feature_names": {"mfcc"}},
            {"feature_names": frozenset({""})},
            {"feature_names": frozenset({1})},
        ],
    )
    def test_rejects_invalid_fields(self, overrides: dict[str, object]) -> None:
        with pytest.raises((ValueError, TypeError)):
            _context(**overrides)


class TestFeatureResult:
    def test_normal_fields(self) -> None:
        result = _feature()
        assert result.name == "loudness"
        assert result.value == -14.2
        assert result.unit == "LUFS"
        assert result.status == "ok"

    def test_degraded_status_is_allowed(self) -> None:
        assert _feature(status="degraded").status == "degraded"

    @pytest.mark.parametrize("confidence", [0.0, 1.0])
    def test_confidence_boundaries_are_allowed(self, confidence: float) -> None:
        assert _feature(confidence=confidence).confidence == confidence

    def test_nested_json_value_is_allowed(self) -> None:
        value = {"bands": [1.0, 2.0], "meta": {"unit": "dB", "valid": True}}
        assert _feature(value=value).value == value

    def test_is_json_serialisable(self) -> None:
        payload = json.dumps(dataclasses.asdict(_feature()))
        assert json.loads(payload)["name"] == "loudness"

    def test_is_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            _feature().name = "other"  # type: ignore[misc]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"name": ""},
            {"plugin_version": ""},
            {"confidence": -0.1},
            {"confidence": 1.1},
            {"confidence": math.nan},
            {"confidence": math.inf},
            {"status": "unknown"},
            {"value": math.nan},
            {"value": math.inf},
            {"value": [1.0, math.nan]},
            {"value": {1: "x"}},
            {"value": {1, 2}},
            {"diagnostics": {"method": 1}},
            {"diagnostics": {1: "method"}},
        ],
    )
    def test_rejects_invalid_fields(self, overrides: dict[str, object]) -> None:
        with pytest.raises((ValueError, TypeError)):
            _feature(**overrides)


class TestAnalysisResult:
    def test_normal_fields(self) -> None:
        result = _result()
        assert result.source == "track.flac"
        assert result.profile == "fast"
        assert result.contract_version == CONTRACT_VERSION
        assert result.schema_version == SCHEMA_VERSION
        assert result.features["loudness"].name == "loudness"

    def test_warnings_are_preserved(self) -> None:
        result = _result(warnings=("rms timed out",))
        assert result.warnings == ("rms timed out",)

    def test_is_json_serialisable(self) -> None:
        payload = json.dumps(dataclasses.asdict(_result()))
        assert json.loads(payload)["features"]["loudness"]["name"] == "loudness"

    def test_is_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            _result().profile = "accurate"  # type: ignore[misc]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"source": ""},
            {"profile": ""},
            {"contract_version": CONTRACT_VERSION + 1},
            {"schema_version": 0},
            {"features": {"rms": _feature()}},
            {"features": {"loudness": "not-a-result"}},
            {"features": {1: _feature()}},
            {"timings": {"decode": -1.0}},
            {"timings": {"decode": math.nan}},
            {"timings": {1: 0.1}},
            {"warnings": (1,)},
        ],
    )
    def test_rejects_invalid_fields(self, overrides: dict[str, object]) -> None:
        with pytest.raises((ValueError, TypeError)):
            _result(**overrides)
