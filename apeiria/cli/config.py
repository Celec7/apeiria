"""Inspect configuration without starting the framework or importing extensions."""

from pathlib import Path

import click
from nonebot.config import Config as NativeConfig
from pydantic import ValidationError

from apeiria import config as configuration
from apeiria.extensions import ExtensionError
from apeiria.extensions.inventory.presence import present_modules


@click.group()
def config() -> None:
    """Read and check the selected application's configuration."""


@config.command()
@click.pass_obj
def show(root: Path) -> None:
    """Write the original source, including comments and sensitive values."""
    try:
        source = configuration.read(root / "data/config.yaml")
    except (configuration.ConfigError, ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(source.text, nl=False, color=True)


@config.command()
@click.pass_obj
def validate(root: Path) -> None:
    """Check source structure and native fields without loading any extension."""
    try:
        settings = configuration.load(root / "data/config.yaml").config
        values = configuration.native(
            settings,
            present=present_modules(settings, root),
        )
        values["_env_file"] = ()
        NativeConfig(**values)
    except ValidationError as exc:
        fields = ", ".join(
            ".".join(str(part) for part in error["loc"]) + ": " + error["type"]
            for error in exc.errors(include_url=False, include_input=False)[:10]
        )
        message = f"NoneBot 配置校验失败：{fields}"
        raise click.ClickException(message) from exc
    except (configuration.ConfigError, ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    except ValueError as exc:
        message = "NoneBot 环境配置无效，请检查当前进程环境变量"
        raise click.ClickException(message) from exc
    click.echo("配置校验通过：文件结构、原生字段合并及 NoneBot 基础配置有效")
    click.echo("未加载插件或 Adapter；扩展配置及实际加载结果需在启动时确认")
