"""组合根。

把内置插件注入 CLI 适配器，避免适配层直接 import ``plugins``。这是四层架构
中唯一同时认识适配器与插件具体实现的模块。
"""

from __future__ import annotations

from .adapters.cli import create_cli
from .plugins import builtin_plugins

cli = create_cli(builtin_plugins, plugin_factory=builtin_plugins)


def main() -> None:
    """``audio-analyzer`` 控制台入口。"""

    cli()


__all__ = ["cli", "main"]
