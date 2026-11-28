"""契约层公共 API。

本包只允许依赖 Python 标准库；其他层通过此处引用数据模型、协议、元数据与异常。
"""

from __future__ import annotations

from .errors import (
    AudioAnalyzerError,
    ConfigError,
    ContractVersionError,
    DecodeError,
    PluginError,
)
from .metadata import CONTRACT_VERSION, PluginMeta
from .models import (
    SCHEMA_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioSegment,
    DecodeLimits,
    FeatureResult,
    FeatureStatus,
    JsonScalar,
    JsonValue,
)
from .protocols import BatchReporter, Codec, FeatureExtractor, Reporter

__all__ = [
    "CONTRACT_VERSION",
    "SCHEMA_VERSION",
    "AnalysisContext",
    "AnalysisResult",
    "AudioAnalyzerError",
    "AudioSegment",
    "BatchReporter",
    "Codec",
    "ConfigError",
    "ContractVersionError",
    "DecodeError",
    "DecodeLimits",
    "FeatureExtractor",
    "FeatureResult",
    "FeatureStatus",
    "JsonScalar",
    "JsonValue",
    "PluginError",
    "PluginMeta",
    "Reporter",
]
