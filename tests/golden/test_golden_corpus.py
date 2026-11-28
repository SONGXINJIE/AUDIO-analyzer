"""金标语料回归：用 ``audio-test/`` 的 FLAC 检测特征数值漂移。

语料含商业版权音源，不入库；缺失时跳过。基线文件为本目录下的
``golden_features.json``，生成与更新方式见 ``docs/development.md``。

基线覆盖全部 26 个内置特征：标量特征存为 JSON number，向量特征存为
number 数组。所有数值按 ``RELATIVE_TOLERANCE`` 比较，用于发现算法改动
导致的非预期漂移（预期内的算法升级需重新生成基线）。

该测试标记为 ``slow``，且默认不执行：需要显式设置
``AUDIO_ANALYZER_GOLDEN=1``。设置 ``AUDIO_ANALYZER_UPDATE_GOLDEN=1`` 时
重新生成基线并跳过断言。
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

from audio_analyzer.contracts import CONTRACT_VERSION, DecodeLimits
from audio_analyzer.core import (
    AnalysisOrchestrator,
    OrchestratorSettings,
    PluginRegistry,
    PreprocessSettings,
    build_context,
)
from audio_analyzer.plugins import builtin_plugins
from audio_analyzer.plugins.codecs import SoundFileCodec

ROOT = Path(__file__).resolve().parents[2]
CORPUS_DIR = ROOT / "audio-test"
BASELINE_PATH = Path(__file__).with_name("golden_features.json")

PROFILE = "golden"
TARGET_SR = 22050
FEATURES = (
    "bandwidth",
    "chroma",
    "crest_factor",
    "flatness",
    "loudness",
    "mfcc",
    "octave_bands",
    "peak",
    "quality",
    "rhythm",
    "rms",
    "rolloff",
    "spectral_brightness",
    "spectral_centroid",
    "spectral_contrast",
    "spectral_crest",
    "spectral_decrease",
    "spectral_entropy",
    "spectral_flux",
    "spectral_irregularity",
    "spectral_kurtosis",
    "spectral_skewness",
    "spectral_slope",
    "stereo",
    "tonality",
    "zcr",
)
RELATIVE_TOLERANCE = 1e-9

type GoldenValue = float | str | bool | None | list[GoldenValue] | dict[str, GoldenValue]
type GoldenFile = dict[str, GoldenValue]
type GoldenBaseline = dict[str, GoldenFile]

_RUN_ENV = "AUDIO_ANALYZER_GOLDEN"
_UPDATE_ENV = "AUDIO_ANALYZER_UPDATE_GOLDEN"
_MAX_BYTES = 256 * 1024 * 1024
_MAX_DURATION_S = 1800.0

pytestmark = pytest.mark.slow


def _corpus_files() -> list[Path]:
    return sorted(CORPUS_DIR.glob("*.flac")) if CORPUS_DIR.is_dir() else []


def _make_orchestrator() -> AnalysisOrchestrator:
    registry = PluginRegistry()
    registry.discover(builtin_plugins)
    return AnalysisOrchestrator(registry, settings=OrchestratorSettings(max_workers=4))


def _analyse(path: Path, orchestrator: AnalysisOrchestrator) -> GoldenFile:
    segment = SoundFileCodec().decode(
        str(path),
        DecodeLimits(max_bytes=_MAX_BYTES, max_duration_s=_MAX_DURATION_S),
    )
    context = build_context(
        segment,
        profile=PROFILE,
        params={"mono": True, "normalize": True, "target_sr": TARGET_SR},
        settings=PreprocessSettings(target_sr=TARGET_SR, mono=True, normalize=True),
    )
    result = orchestrator.analyze(context, source=str(path), plugins=FEATURES)
    assert result.warnings == (), f"degraded features for {path.name}: {result.warnings}"
    assert set(result.features) == set(FEATURES)

    values: GoldenFile = {}
    for name, feature in result.features.items():
        values[name] = _normalise_value(feature.value, f"{path.name}/{name}")
    return values


def _normalise_value(value: object, path: str) -> GoldenValue:
    """把特征值规范化为可比较的 JSON 结构；整数统一转 float。"""

    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return float(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AssertionError(f"{path} contains a non-finite float: {value!r}")
        return value
    if isinstance(value, list):
        return [_normalise_value(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, dict):
        normalised: dict[str, GoldenValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise AssertionError(f"{path} has a non-string key: {key!r}")
            normalised[key] = _normalise_value(item, f"{path}.{key}")
        return normalised
    raise AssertionError(f"{path} has an unsupported value: {value!r}")


def _write_baseline(files: GoldenBaseline) -> None:
    payload = {
        "contract_version": CONTRACT_VERSION,
        "profile": PROFILE,
        "target_sr": TARGET_SR,
        "features": list(FEATURES),
        "files": files,
    }
    BASELINE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _load_baseline() -> GoldenBaseline:
    if not BASELINE_PATH.is_file():
        pytest.fail(f"missing golden baseline: {BASELINE_PATH}")
    raw = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        pytest.fail("golden baseline must be a JSON object")
    if raw.get("contract_version") != CONTRACT_VERSION:
        pytest.fail(f"baseline contract_version must be {CONTRACT_VERSION}")
    if raw.get("profile") != PROFILE or raw.get("target_sr") != TARGET_SR:
        pytest.fail(f"baseline must use profile {PROFILE!r} and target_sr {TARGET_SR}")
    if raw.get("features") != list(FEATURES):
        pytest.fail(f"baseline features must be {list(FEATURES)}")
    files = raw.get("files")
    if not isinstance(files, dict):
        pytest.fail("golden baseline 'files' must be a JSON object")

    parsed: GoldenBaseline = {}
    for name, values in files.items():
        if not isinstance(name, str) or not isinstance(values, dict):
            pytest.fail(f"invalid baseline entry for {name!r}")
        parsed_file: GoldenFile = {}
        for feature, value in values.items():
            if not isinstance(feature, str):
                pytest.fail(f"invalid baseline feature name for {name!r}")
            try:
                parsed_file[feature] = _normalise_value(value, f"{name}/{feature}")
            except AssertionError as exc:
                pytest.fail(str(exc))
        parsed[name] = parsed_file
    return parsed


def _values_match(got: GoldenValue, expected: GoldenValue) -> bool:
    if isinstance(expected, bool) or isinstance(got, bool):
        return got == expected
    if isinstance(expected, (int, float)):
        return isinstance(got, (int, float)) and math.isclose(
            float(got),
            float(expected),
            rel_tol=RELATIVE_TOLERANCE,
            abs_tol=0.0,
        )
    if expected is None or isinstance(expected, str):
        return got == expected
    if isinstance(expected, list):
        if not isinstance(got, list) or len(got) != len(expected):
            return False
        return all(_values_match(actual, want) for actual, want in zip(got, expected, strict=True))
    if isinstance(expected, dict):
        if not isinstance(got, dict) or set(got) != set(expected):
            return False
        return all(_values_match(got[key], value) for key, value in expected.items())
    return False


def test_golden_features_match_baseline() -> None:
    if os.environ.get(_RUN_ENV) != "1":
        pytest.skip(f"set {_RUN_ENV}=1 to run the slow golden corpus regression")
    files = _corpus_files()
    if not files:
        pytest.skip("audio-test/ corpus is not available")

    orchestrator = _make_orchestrator()
    actual = {path.name: _analyse(path, orchestrator) for path in files}

    if os.environ.get(_UPDATE_ENV) == "1":
        _write_baseline(actual)
        pytest.skip(f"golden baseline regenerated: {BASELINE_PATH.name}")

    baseline = _load_baseline()
    assert set(baseline) == set(actual), "corpus and baseline file sets differ; regenerate the baseline"

    mismatches: list[str] = []
    for name in sorted(actual):
        for feature in FEATURES:
            got = actual[name][feature]
            expected = baseline[name][feature]
            if not _values_match(got, expected):
                mismatches.append(f"{name} {feature}: expected {expected!r}, got {got!r}")
    assert not mismatches, "\n".join(mismatches)
