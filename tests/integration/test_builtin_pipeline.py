"""内置插件端到端测试：WAV 解码 → 预处理 → 编排 → 报告。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from audio_analyzer.contracts import DecodeLimits
from audio_analyzer.core import (
    AnalysisOrchestrator,
    FeatureCache,
    OrchestratorSettings,
    PluginRegistry,
    build_context,
)
from audio_analyzer.plugins import builtin_plugins
from audio_analyzer.plugins.codecs import WavCodec
from audio_analyzer.plugins.reporters import JsonReporter, MarkdownReporter

ROOT = Path(__file__).resolve().parents[2]
TEST_AUDIO = ROOT / "test_audio.wav"
FEATURE_NAMES = [
    "rms",
    "peak",
    "zcr",
    "crest_factor",
    "spectral_centroid",
    "rolloff",
    "bandwidth",
    "flatness",
]
_EXPECTED_FEATURES = {
    "bandwidth",
    "crest_factor",
    "flatness",
    "peak",
    "rms",
    "rolloff",
    "spectral_centroid",
    "zcr",
}


def test_builtin_pipeline(tmp_path: Path) -> None:
    segment = WavCodec().decode(
        str(TEST_AUDIO),
        DecodeLimits(max_bytes=10 * 1024 * 1024, max_duration_s=10.0),
    )
    context = build_context(
        segment,
        profile="test",
        params={"target_sr": segment.sample_rate, "mono": True, "normalize": True},
    )
    registry = PluginRegistry()
    registry.discover(builtin_plugins)
    cache = FeatureCache(tmp_path)
    orchestrator = AnalysisOrchestrator(
        registry,
        cache=cache,
        settings=OrchestratorSettings(max_workers=4),
    )

    result = orchestrator.analyze(context, source="test_audio.wav", plugins=FEATURE_NAMES)

    assert list(result.features) == [
        "bandwidth",
        "crest_factor",
        "flatness",
        "peak",
        "rms",
        "rolloff",
        "spectral_centroid",
        "zcr",
    ]
    assert result.warnings == ()
    assert all(feature.status == "ok" for feature in result.features.values())
    assert result.features["peak"].value == pytest.approx(1.0, abs=1e-6)
    assert result.features["rms"].value == pytest.approx(0.7071, abs=1e-3)
    assert result.features["zcr"].value == pytest.approx(0.0399, abs=1e-3)
    assert result.features["spectral_centroid"].value == pytest.approx(442.4, abs=10.0)

    payload = json.loads(JsonReporter().render(result))
    assert payload["source"] == "test_audio.wav"
    assert set(payload["features"]) == _EXPECTED_FEATURES
    assert all(np.isfinite(float(feature["value"])) for feature in payload["features"].values())

    markdown = MarkdownReporter().render(result)
    assert "# Analysis: test_audio.wav" in markdown
    assert "| spectral_centroid |" in markdown

    cached = orchestrator.analyze(context, source="test_audio.wav", plugins=FEATURE_NAMES)
    assert cached.features == result.features
    assert cache.stats.hits == len(FEATURE_NAMES)
