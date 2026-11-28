"""CLI profile 配置加载测试。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from audio_analyzer.adapters.cli.config import (
    DEFAULT_PROFILE,
    PreprocessConfig,
    ProfileConfig,
    load_profile,
)
from audio_analyzer.contracts import ConfigError

ROOT = Path(__file__).resolve().parents[3]
CONFIGS = ROOT / "configs"


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def test_builtin_default_profile() -> None:
    assert DEFAULT_PROFILE.profile == "default"
    assert DEFAULT_PROFILE.audio.target_sr == 22050
    assert DEFAULT_PROFILE.decode.max_bytes == 512 * 1024 * 1024
    assert DEFAULT_PROFILE.decode.max_duration_s == 3600.0
    assert DEFAULT_PROFILE.decode.max_decoded_bytes == 2 * 1024 * 1024 * 1024
    assert DEFAULT_PROFILE.preprocess.steps == ["mono", "resample", "normalize"]
    assert DEFAULT_PROFILE.plugins.enabled == [
        "rms",
        "peak",
        "zcr",
        "crest_factor",
        "spectral_centroid",
        "rolloff",
        "bandwidth",
        "flatness",
    ]
    assert DEFAULT_PROFILE.cache.enabled is False
    assert DEFAULT_PROFILE.router.max_workers == 3
    assert DEFAULT_PROFILE.plugins.params == {}


def test_plugins_params_accept_json_scalars() -> None:
    profile = ProfileConfig(
        profile="custom",
        plugins={
            "enabled": ["mfcc"],
            "params": {
                "spectral": {"n_fft": 1024, "brightness_cutoff_hz": 2000.5},
                "mfcc": {"n_mels": 20, "n_mfcc": 5, "window": "hann", "legacy": False},
            },
        },
    )
    assert profile.plugins.params["spectral"]["n_fft"] == 1024
    assert profile.plugins.params["mfcc"]["n_mfcc"] == 5
    assert profile.plugins.params["mfcc"]["window"] == "hann"


@pytest.mark.parametrize(
    "params",
    [
        {"mfcc": {"n_mfcc": [1, 2]}},
        {"mfcc": {"ratio": math.nan}},
        {"mfcc": {"Bad-Key": 1}},
        {"mfcc": 1},
        {1: {"n_mfcc": 5}},
    ],
)
def test_plugins_params_reject_invalid_values(params: object) -> None:
    with pytest.raises(ValidationError):
        ProfileConfig(
            profile="custom",
            plugins={"enabled": ["mfcc"], "params": params},
        )


@pytest.mark.parametrize("name", ["default", "fast", "accurate", "dev", "prod", "test"])
def test_load_real_profiles(name: str) -> None:
    profile = load_profile(name, CONFIGS)
    assert profile.profile == name
    assert profile.audio.target_sr == 22050
    assert profile.decode == DEFAULT_PROFILE.decode
    assert profile.plugins.enabled == [
        "rms",
        "peak",
        "zcr",
        "crest_factor",
        "spectral_centroid",
        "rolloff",
        "bandwidth",
        "flatness",
    ]


def test_spectral_profile_enables_all_features() -> None:
    profile = load_profile("spectral", CONFIGS)
    assert profile.profile == "spectral"
    assert len(profile.plugins.enabled) == 21
    assert profile.plugins.enabled[-4:] == ["spectral_contrast", "mfcc", "chroma", "octave_bands"]
    assert profile.cache.enabled is True


def test_profile_specific_values() -> None:
    fast = load_profile("fast", CONFIGS)
    assert fast.preprocess.steps == ["mono", "normalize"]
    assert fast.cache.enabled is True

    accurate = load_profile("accurate", CONFIGS)
    assert accurate.preprocess.steps == ["mono", "resample", "normalize"]
    assert accurate.cache.enabled is True

    test = load_profile("test", CONFIGS)
    assert test.cache.enabled is False
    assert test.router.max_workers == 1

    dev = load_profile("dev", CONFIGS)
    assert dev.cache.enabled is True
    assert dev.cache.ttl_seconds == 86400

    prod = load_profile("prod", CONFIGS)
    assert prod.cache.enabled is True
    assert prod.cache.ttl_seconds == 2592000


def test_unknown_profile_is_rejected() -> None:
    with pytest.raises(ConfigError, match="profile not found"):
        load_profile("does_not_exist", CONFIGS)


def test_inheritance_merges_nested_fields(tmp_path: Path) -> None:
    _write(
        tmp_path / "base.yaml",
        """
profile: base
audio:
  target_sr: 8000
  mono: true
preprocess:
  steps: [mono]
plugins:
  enabled: [rms]
cache:
  enabled: false
  ttl_seconds: 10
router:
  max_workers: 2
""",
    )
    _write(
        tmp_path / "child.yaml",
        """
inherit: base.yaml
profile: child
plugins:
  enabled: [peak]
cache:
  enabled: true
""",
    )
    profile = load_profile("child", tmp_path)
    assert profile.profile == "child"
    assert profile.audio.target_sr == 8000
    assert profile.preprocess.steps == ["mono"]
    assert profile.plugins.enabled == ["peak"]
    assert profile.cache.enabled is True
    assert profile.cache.ttl_seconds == 10
    assert profile.router.max_workers == 2


@pytest.mark.parametrize("name", ["../evil", "bad name", "", "a" * 65])
def test_invalid_profile_name_is_rejected(tmp_path: Path, name: str) -> None:
    with pytest.raises(ConfigError, match="invalid profile name"):
        load_profile(name, tmp_path)


def test_missing_profile_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="profile not found"):
        load_profile("missing", tmp_path)


def test_profile_name_mismatch_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path / "wrong.yaml", "profile: other\n")
    with pytest.raises(ConfigError, match="must declare profile: wrong"):
        load_profile("wrong", tmp_path)


def test_invalid_yaml_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path / "broken.yaml", "profile: [\n")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_profile("broken", tmp_path)


def test_non_mapping_yaml_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path / "list.yaml", "- item\n")
    with pytest.raises(ConfigError, match="must contain a mapping"):
        load_profile("list", tmp_path)


def test_extra_fields_are_rejected(tmp_path: Path) -> None:
    _write(tmp_path / "legacy.yaml", "profile: legacy\nbackend:\n  device: cpu\n")
    with pytest.raises(ConfigError, match="invalid profile 'legacy'"):
        load_profile("legacy", tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        "plugins:\n  enabled: []\n",
        "plugins:\n  enabled: [rms, rms]\n",
        "plugins:\n  enabled: [Rms]\n",
        "audio:\n  target_sr: 0\n",
        "audio:\n  mono: false\n",
        "decode:\n  max_bytes: 0\n",
        "decode:\n  max_bytes: true\n",
        "decode:\n  max_duration_s: 0\n",
        "decode:\n  max_duration_s: .inf\n",
        "decode:\n  max_duration_s: .nan\n",
        "decode:\n  max_decoded_bytes: 0\n",
        "decode:\n  max_decoded_bytes: true\n",
        "preprocess:\n  steps: []\n",
        "preprocess:\n  steps: [mono, mono]\n",
        "cache:\n  ttl_seconds: 0\n",
        "cache:\n  ttl_seconds: .inf\n",
        "cache:\n  directory: '  '\n",
        "router:\n  timeout_s: 0\n",
    ],
)
def test_invalid_fields_are_rejected(tmp_path: Path, body: str) -> None:
    _write(tmp_path / "bad.yaml", f"profile: bad\n{body}")
    with pytest.raises(ConfigError, match="invalid profile 'bad'"):
        load_profile("bad", tmp_path)


def test_inheritance_cycle_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path / "a.yaml", "inherit: b.yaml\nprofile: a\n")
    _write(tmp_path / "b.yaml", "inherit: a.yaml\nprofile: b\n")
    with pytest.raises(ConfigError, match="circular profile inheritance"):
        load_profile("a", tmp_path)


@pytest.mark.parametrize("inherit", ["../base.yaml", "/tmp/base.yaml", "base.yml"])
def test_invalid_inherit_path_is_rejected(tmp_path: Path, inherit: str) -> None:
    _write(tmp_path / "child.yaml", f"inherit: {inherit}\nprofile: child\n")
    with pytest.raises(ConfigError, match="invalid inherit"):
        load_profile("child", tmp_path)


def test_missing_inherited_profile_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path / "child.yaml", "inherit: missing.yaml\nprofile: child\n")
    with pytest.raises(ConfigError, match="cannot read profile file"):
        load_profile("child", tmp_path)


def test_profile_models_are_frozen() -> None:
    with pytest.raises(ValidationError):
        DEFAULT_PROFILE.__setattr__("profile", "other")


def test_preprocess_defaults() -> None:
    assert PreprocessConfig().steps == ["mono", "resample", "normalize"]


def test_decode_defaults() -> None:
    profile = ProfileConfig(profile="custom")
    assert profile.decode.max_bytes == 512 * 1024 * 1024
    assert profile.decode.max_duration_s == 3600.0
    assert profile.decode.max_decoded_bytes == 2 * 1024 * 1024 * 1024


def test_profile_model_can_be_constructed_directly() -> None:
    profile = ProfileConfig(profile="custom")
    assert profile.profile == "custom"
    assert profile.plugins.enabled == [
        "rms",
        "peak",
        "zcr",
        "crest_factor",
        "spectral_centroid",
        "rolloff",
        "bandwidth",
        "flatness",
    ]


@pytest.mark.parametrize("name", ["", "../evil", "bad name", "a" * 65])
def test_profile_model_rejects_invalid_names(name: str) -> None:
    with pytest.raises(ValidationError, match="invalid profile name"):
        ProfileConfig(profile=name)
