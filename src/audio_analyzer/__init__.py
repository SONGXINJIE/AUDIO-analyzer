"""audio-analyzer — 纯 CPU、插件化的音频分析平台。

包入口只再导出契约层公共 API 与版本号，不含任何业务逻辑。
"""

from __future__ import annotations

from .contracts import (
    CONTRACT_VERSION,
    SCHEMA_VERSION,
    AnalysisContext,
    AnalysisResult,
    AudioAnalyzerError,
    AudioSegment,
    BatchReporter,
    Codec,
    ConfigError,
    ContractVersionError,
    DecodeError,
    DecodeLimits,
    FeatureExtractor,
    FeatureResult,
    FeatureStatus,
    JsonScalar,
    JsonValue,
    PluginError,
    PluginMeta,
    Reporter,
)

__version__ = "0.1.0"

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
    "__version__",
]
