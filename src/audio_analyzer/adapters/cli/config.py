"""CLI profile 配置加载。

配置位于 ``configs/<profile>.yaml``，使用 Pydantic 做显式 schema 校验，支持
``inherit`` 单继承与递归合并。profile 名称与继承路径都经过白名单校验，防止
路径穿越；未知字段直接拒绝，避免旧 schema 静默混入。
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from ...contracts import ConfigError, JsonScalar

_PROFILE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_INHERIT_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}\.yaml$")
_PLUGIN_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_PARAM_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

type PreprocessStep = Literal["mono", "resample", "normalize"]


def _default_steps() -> list[PreprocessStep]:
    return ["mono", "resample", "normalize"]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AudioConfig(_FrozenModel):
    target_sr: int = Field(default=22050, ge=1)
    mono: bool = True

    @field_validator("mono")
    @classmethod
    def _require_mono(cls, value: bool) -> bool:
        if not value:
            raise ValueError("mono=false is not supported by built-in features")
        return value


class DecodeConfig(_FrozenModel):
    max_bytes: int = Field(default=512 * 1024 * 1024, ge=1)
    max_duration_s: float = 3600.0
    max_decoded_bytes: int = Field(default=2 * 1024 * 1024 * 1024, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _reject_boolean_limits(cls, data: object) -> object:
        # bool 是 int 的子类；Pydantic 的 lax 模式会先把 true 转成 1，必须在转换前拦截。
        if isinstance(data, dict):
            for field_name in ("max_bytes", "max_decoded_bytes"):
                if isinstance(data.get(field_name), bool):
                    raise ValueError(f"decode.{field_name} must be a positive integer")
        return data

    @field_validator("max_duration_s")
    @classmethod
    def _positive_duration(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0:
            raise ValueError("decode.max_duration_s must be a positive finite number")
        return value


class PreprocessConfig(_FrozenModel):
    steps: list[PreprocessStep] = Field(
        default_factory=_default_steps,
        min_length=1,
    )

    @field_validator("steps")
    @classmethod
    def _unique_steps(cls, value: list[PreprocessStep]) -> list[PreprocessStep]:
        if len(value) != len(set(value)):
            raise ValueError("preprocess.steps must not contain duplicates")
        return value


class PluginsConfig(_FrozenModel):
    enabled: list[str] = Field(
        default_factory=lambda: [
            "rms",
            "peak",
            "zcr",
            "crest_factor",
            "spectral_centroid",
            "rolloff",
            "bandwidth",
            "flatness",
        ],
        min_length=1,
    )
    params: dict[str, dict[str, JsonScalar]] = Field(default_factory=dict)

    @field_validator("enabled")
    @classmethod
    def _valid_plugin_names(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("plugins.enabled must not contain duplicates")
        for name in value:
            if not _PLUGIN_NAME_PATTERN.fullmatch(name):
                raise ValueError(f"invalid plugin name: {name!r}")
        return value

    @field_validator("params", mode="before")
    @classmethod
    def _valid_plugin_params(cls, value: object) -> object:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("plugins.params must be a mapping")
        normalized: dict[str, dict[str, JsonScalar]] = {}
        for plugin_name, raw_params in value.items():
            if not isinstance(plugin_name, str) or not _PLUGIN_NAME_PATTERN.fullmatch(plugin_name):
                raise ValueError(f"invalid plugin name in plugins.params: {plugin_name!r}")
            if not isinstance(raw_params, dict):
                raise ValueError(f"plugins.params[{plugin_name!r}] must be a mapping")
            params: dict[str, JsonScalar] = {}
            for key, raw in raw_params.items():
                if not isinstance(key, str) or not _PARAM_NAME_PATTERN.fullmatch(key):
                    raise ValueError(f"invalid parameter name for plugin {plugin_name!r}: {key!r}")
                if isinstance(raw, bool) or raw is None or isinstance(raw, (str, int)):
                    params[key] = raw
                elif isinstance(raw, float):
                    if not math.isfinite(raw):
                        raise ValueError(f"plugin parameter {plugin_name}.{key} must be finite")
                    params[key] = raw
                else:
                    raise ValueError(f"plugin parameter {plugin_name}.{key} must be a JSON scalar")
            normalized[plugin_name] = params
        return normalized


class CacheConfig(_FrozenModel):
    enabled: bool = False
    directory: str = "~/.cache/audio-analyzer"
    ttl_seconds: float | None = None

    @field_validator("directory")
    @classmethod
    def _non_empty_directory(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("cache.directory must not be empty")
        return value

    @field_validator("ttl_seconds")
    @classmethod
    def _positive_ttl(cls, value: float | None) -> float | None:
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError("cache.ttl_seconds must be a positive finite number or null")
        return value


class RouterConfig(_FrozenModel):
    max_workers: int = Field(default=3, ge=1)
    timeout_s: float | None = None

    @field_validator("timeout_s")
    @classmethod
    def _positive_timeout(cls, value: float | None) -> float | None:
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError("router.timeout_s must be a positive finite number or null")
        return value


class ProfileConfig(_FrozenModel):
    profile: str
    description: str = ""
    audio: AudioConfig = Field(default_factory=AudioConfig)
    decode: DecodeConfig = Field(default_factory=DecodeConfig)
    preprocess: PreprocessConfig = Field(default_factory=PreprocessConfig)
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    router: RouterConfig = Field(default_factory=RouterConfig)

    @field_validator("profile")
    @classmethod
    def _valid_profile_name(cls, value: str) -> str:
        if not _PROFILE_NAME_PATTERN.fullmatch(value):
            raise ValueError(f"invalid profile name: {value!r}")
        return value


DEFAULT_PROFILE = ProfileConfig(
    profile="default",
    description="Built-in default profile",
)


def load_profile(name: str, config_dir: Path) -> ProfileConfig:
    """加载并校验一个 profile。

    Raises:
        ConfigError: 名称非法、文件缺失、YAML 非法、继承成环、字段校验失败。
    """

    if not _PROFILE_NAME_PATTERN.fullmatch(name):
        raise ConfigError(f"invalid profile name: {name!r}")
    base_dir = config_dir.resolve()
    path = base_dir / f"{name}.yaml"
    if not path.is_file():
        raise ConfigError(f"profile not found: {name!r} under {base_dir}")

    data = _load_mapping(path, base_dir, set())
    if data.get("profile") != name:
        raise ConfigError(f"profile {name!r} must declare profile: {name}")
    try:
        return ProfileConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"invalid profile {name!r}: {exc}") from exc


def _load_mapping(path: Path, base_dir: Path, seen: set[Path]) -> dict[str, object]:
    resolved = path.resolve()
    if not resolved.is_relative_to(base_dir):
        raise ConfigError(f"profile path escapes config directory: {path}")
    if resolved in seen:
        raise ConfigError(f"circular profile inheritance detected: {path}")
    seen.add(resolved)

    try:
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read profile file: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in profile file: {path}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"profile file must contain a mapping: {path}")
    data = cast("dict[str, object]", raw)

    inherit = data.pop("inherit", None)
    if inherit is None:
        return data
    if not isinstance(inherit, str) or not _INHERIT_PATTERN.fullmatch(inherit):
        raise ConfigError(f"invalid inherit value in {path}: {inherit!r}")
    parent_path = resolved.parent / inherit
    if not parent_path.is_relative_to(base_dir):
        raise ConfigError(f"inherit path escapes config directory: {inherit!r}")
    parent_data = _load_mapping(parent_path, base_dir, seen)
    return _merge(parent_data, data)


def _merge(base: dict[str, object], override: dict[str, object]) -> dict[str, object]:
    merged = dict(base)
    for key, value in override.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            merged[key] = _merge(
                cast("dict[str, object]", existing),
                cast("dict[str, object]", value),
            )
        else:
            merged[key] = value
    return merged


__all__ = [
    "DEFAULT_PROFILE",
    "AudioConfig",
    "CacheConfig",
    "DecodeConfig",
    "PluginsConfig",
    "PreprocessConfig",
    "PreprocessStep",
    "ProfileConfig",
    "RouterConfig",
    "load_profile",
]
