"""契约层异常基类。

异常定义在契约层，插件无需导入 ``core`` 即可抛出框架可识别的异常。
本模块只允许导入 Python 标准库。
"""

from __future__ import annotations


class AudioAnalyzerError(Exception):
    """所有项目自定义异常的基类。"""


class DecodeError(AudioAnalyzerError):
    """输入文件缺失、编码不支持或内容损坏。"""


class ConfigError(AudioAnalyzerError):
    """配置非法、profile 名称不合法或依赖声明有误。"""


class PluginError(AudioAnalyzerError):
    """插件执行失败，携带插件名与失败阶段。

    核心层据此映射为降级记录与 ``AnalysisResult.warnings`` 条目。实现
    ``__reduce__`` 以支持跨进程传输（隔离执行模式），默认的异常 pickle
    只保留 ``args``，会丢失 ``plugin`` / ``stage``。

    Attributes:
        plugin: 插件名。
        stage: 失败阶段，例如 ``decode`` / ``compute`` / ``render``。
        message: 未格式化的原始错误信息。
    """

    def __init__(self, plugin: str, stage: str, message: str) -> None:
        super().__init__(f"[{plugin}/{stage}] {message}")
        self.plugin = plugin
        self.stage = stage
        self.message = message

    def __reduce__(self) -> tuple[type[PluginError], tuple[str, str, str]]:
        return (type(self), (self.plugin, self.stage, self.message))


class ContractVersionError(AudioAnalyzerError):
    """插件声明的契约主版本与当前契约版本不一致。

    Attributes:
        name: 插件名。
        expected: 框架期望的契约主版本。
        actual: 插件声明的契约主版本。
    """

    def __init__(self, name: str, expected: int, actual: int) -> None:
        super().__init__(f"plugin {name!r} declares contract version {actual}, expected {expected}")
        self.name = name
        self.expected = expected
        self.actual = actual
