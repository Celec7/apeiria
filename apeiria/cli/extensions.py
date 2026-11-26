"""Expose extension installation, lifecycle and diagnostics through Click."""

import asyncio
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import click

from apeiria.extensions import ExtensionError
from apeiria.extensions.activation import entries
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.catalog import Catalog
from apeiria.extensions.inventory.inventory import packages
from apeiria.extensions.inventory.updates import check_updates
from apeiria.extensions.service import Extensions
from apeiria.extensions.status.state import extension_state
from apeiria.extensions.types import (
    ExtensionState,
    GitHubSource,
    IndexSource,
    InstallResult,
    LocalSource,
    Source,
    WheelSource,
)

if TYPE_CHECKING:
    from apeiria.extensions.inventory.versions import Versions

__all__ = ["extensions"]


@click.group()
def extensions() -> None:
    """Manage the independent NoneBot extension environment."""


@extensions.command("init")
@click.pass_obj
def initialize(root: Path) -> None:
    """Explicitly prepare an empty independent extension project."""
    try:
        asyncio.run(Extensions(root).initialize())
    except (ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("独立扩展环境已准备")


@extensions.command("sync")
@click.pass_obj
def sync(root: Path) -> None:
    """Refresh shared constraints, relock, and synchronize the environment."""
    try:
        asyncio.run(Extensions(root).sync())
    except (ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("扩展环境已同步")


@extensions.command("install")
@click.argument("target")
@click.option(
    "--github", is_flag=True, help="Install TARGET as owner/repository[@ref]."
)
@click.option("--wheel", is_flag=True, help="Install TARGET as a local wheel.")
@click.option("--editable", is_flag=True, help="Install TARGET as an editable project.")
@click.option("--copy", "copied", is_flag=True, help="Install a copied local project.")
@click.option("--module", help="Select the native entry explicitly.")
@click.option(
    "--dependency", is_flag=True, help="Install without registering an entry."
)
@click.option(
    "--yes", "confirmed", is_flag=True, help="Run without an interactive prompt."
)
@click.pass_obj
def install_package(  # noqa: PLR0913 - explicit source choices.
    root: Path,
    target: str,
    *,
    github: bool,
    wheel: bool,
    editable: bool,
    copied: bool,
    module: str | None,
    dependency: bool,
    confirmed: bool,
) -> None:
    """Install one PyPI, GitHub, local project or wheel source."""
    if sum((github, wheel, editable, copied)) > 1:
        message = "请仅指定一种来源：--github、--wheel、--editable 或 --copy"
        raise click.UsageError(message)
    if dependency and module:
        message = "普通依赖不能指定 --module"
        raise click.UsageError(message)
    if not sys.stdin.isatty() and not confirmed:
        message = "非交互模式需要显式指定 --yes"
        raise click.ClickException(message)
    source = _source(
        target, github=github, wheel=wheel, editable=editable, copied=copied
    )
    try:
        if dependency:
            package = asyncio.run(Extensions(root).install_dependency(source))
            click.echo(f"已安装依赖 {package.name} {package.version or ''}".rstrip())
            return
        result = asyncio.run(Extensions(root).install(source, module=module))
    except (ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    _report_install(result)
    if result.selection_required:
        _select_entry(root, result)


@extensions.command("remove")
@click.argument("name")
@click.option(
    "--keep-config", is_flag=True, help="Keep the target configuration group."
)
@click.option(
    "--yes", "confirmed", is_flag=True, help="Run without an interactive prompt."
)
@click.pass_obj
def remove_package(
    root: Path, name: str, *, keep_config: bool, confirmed: bool
) -> None:
    """Remove one direct package and clean its configuration group by default."""
    if not sys.stdin.isatty() and not confirmed:
        message = "非交互模式需要显式指定 --yes"
        raise click.ClickException(message)
    try:
        result = asyncio.run(Extensions(root).uninstall(name, keep_config=keep_config))
    except (ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    if result.stages.config.status == "failed":
        message = f"包已移除，但配置清理失败：{result.stages.config.message}"
        raise click.ClickException(message)
    if result.package_removed:
        state = "已保留" if result.config_kept else "已清理"
        click.echo(f"已移除 {result.package}；配置{state}")
    else:
        click.echo(f"{result.package} 仍被其他依赖需要；配置已保留")
    click.echo("重启后生效")


@extensions.command("update")
@click.argument("name")
@click.option("--version", help="Pin an exact index version.")
@click.option("--revision", help="Switch a GitHub branch, tag or commit.")
@click.option("--follow", is_flag=True, help="Remove a pin or range and follow latest.")
@click.pass_obj
def update_package(
    root: Path,
    name: str,
    *,
    version: str | None,
    revision: str | None,
    follow_latest: bool,
) -> None:
    """Update or switch one direct package."""
    selected = sum((version is not None, revision is not None, follow_latest))
    if selected > 1:
        message = "请仅指定 --version、--revision 或 --follow 中的一项"
        raise click.UsageError(message)
    try:
        manager = Extensions(root)
        if version is not None:
            result = asyncio.run(manager.set_version(name, version))
        elif revision is not None:
            result = asyncio.run(manager.set_revision(name, revision))
        elif follow_latest:
            result = asyncio.run(manager.follow(name))
        else:
            result = asyncio.run(manager.update(name))
    except (ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    if result.stages.entries.status == "failed":
        message = f"环境已更新，但入口发现失败：{result.stages.entries.message}"
        raise click.ClickException(message)
    click.echo(
        f"{result.package.name}：{result.previous_version or '未安装'} → "
        f"{result.package.version or '未安装'}"
    )
    click.echo("重启后生效")


@extensions.command("requirement")
@click.argument("name")
@click.option("--specifier", help="Replacement PEP 440 version specifier.")
@click.option("--extras", help="Comma-separated extras to keep or add.")
@click.pass_obj
def change_requirement(
    root: Path,
    name: str,
    *,
    specifier: str | None,
    extras: str | None,
) -> None:
    """Edit one index requirement's range or optional dependency set."""
    selected_extras = (
        tuple(item.strip() for item in extras.split(",") if item.strip())
        if extras is not None
        else None
    )
    try:
        result = asyncio.run(
            Extensions(root).set_requirement(
                name,
                specifier=specifier,
                extras=selected_extras,
            )
        )
    except (ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{result.package.name}：{result.package.requirement or '无约束'}")
    click.echo("重启后生效")


@extensions.command("status")
@click.option("--json", "as_json", is_flag=True, help="Output structured JSON.")
@click.pass_obj
def status(root: Path, *, as_json: bool) -> None:
    """Read packages, entries and environment health."""
    try:
        state = extension_state(root)
    except (ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(state.model_dump_json(indent=2))
        return
    _echo_status(state)


def _echo_status(state: ExtensionState) -> None:
    """Render environment and package facts for terminal output."""
    healthy = state.environment.healthy and state.inventory_error is None
    click.echo("环境：健康" if healthy else "环境：需要检查")
    for problem in state.environment.problems:
        click.echo(f"  {problem.message}")
    if state.inventory_error:
        click.echo(f"扩展清单：{state.inventory_error}")
    if state.config_error:
        click.echo(f"配置：{state.config_error}")
    for package in state.packages:
        click.echo(f"{package.name}  {package.version or '未安装'}  {package.source}")
        for entry in package.entries:
            enabled = "启用" if entry.enabled else "停用"
            click.echo(f"  {entry.kind} {entry.module}  {enabled}")
    if not state.packages and not state.inventory_error:
        click.echo("没有已安装的扩展包")


@extensions.command("list")
@click.option("--json", "as_json", is_flag=True, help="Output structured JSON.")
@click.pass_obj
def list_packages(root: Path, *, as_json: bool) -> None:
    """List installed distributions and direct requirements."""
    try:
        installed = packages(Environment(root))
    except (ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(
            json.dumps([item.model_dump() for item in installed], ensure_ascii=False)
        )
        return
    for package in installed:
        origin = "直接" if package.requirement else "依赖"
        click.echo(
            f"{package.name}  {package.version or '未安装'}  {origin}  {package.source}"
        )
    if not installed:
        click.echo("独立环境尚无扩展依赖")


@extensions.command("check-updates")
@click.option("--json", "as_json", is_flag=True, help="Output structured JSON.")
@click.pass_obj
def check_updates_command(root: Path, *, as_json: bool) -> None:
    """Check direct PyPI and GitHub sources without mutating the environment."""
    try:
        result = asyncio.run(check_updates(root))
    except (ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(
            json.dumps([item.model_dump() for item in result], ensure_ascii=False)
        )
        return
    if not result:
        click.echo("没有可检查的直接依赖")
    for item in result:
        candidate = item.candidate_version or item.candidate_revision or item.status
        click.echo(f"{item.package}  {item.current_version or '-'} → {candidate}")


@extensions.command("versions")
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help="Output structured JSON.")
@click.pass_obj
def versions(root: Path, name: str, *, as_json: bool) -> None:
    """Read PyPI release candidates for one installed package."""

    async def read() -> Versions:
        store = Catalog(root)
        try:
            installed = next(
                (item for item in packages(Environment(root)) if item.name == name),
                None,
            )
            if installed is None:
                message = "发行包不存在"
                raise ExtensionError(message)
            return await store.versions(installed)
        finally:
            await store.close()

    try:
        result = asyncio.run(read())
    except (ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(result.model_dump_json(indent=2))
        return
    for release in result.releases:
        suffix = " (预发布)" if release.prerelease else ""
        click.echo(f"{release.version}{suffix}")


@extensions.command("search")
@click.argument("query", default="")
@click.option("--kind", type=click.Choice(["plugin", "adapter"]), default="plugin")
@click.option("--offset", type=click.IntRange(min=0), default=0)
@click.option("--limit", type=click.IntRange(1, 100), default=20)
@click.option("--refresh", is_flag=True, help="Refresh official metadata now.")
@click.option("--json", "as_json", is_flag=True, help="Output structured JSON.")
@click.pass_obj
def search(
    root: Path,
    query: str,
    kind: Literal["plugin", "adapter"],
    offset: int,
    limit: int,
    *,
    refresh: bool,
    as_json: bool,
) -> None:
    """Find official listings without installing or enabling anything."""

    async def read():
        store = Catalog(root)
        try:
            return await store.search(
                kind, query=query, offset=offset, limit=limit, refresh=refresh
            )
        finally:
            await store.close()

    try:
        page = asyncio.run(read())
    except ExtensionError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(page.model_dump_json(indent=2))
        return
    if not page.items:
        click.echo("没有匹配的扩展")
    for item in page.items:
        click.echo(f"{item.name}  {item.package}  {item.module}")
    click.echo(f"共 {page.total} 项")


def _source(
    target: str,
    *,
    github: bool,
    wheel: bool,
    editable: bool,
    copied: bool,
) -> Source:
    """Build one source value from flat terminal options."""
    if github:
        repository, separator, revision = target.partition("@")
        return GitHubSource(
            repository=repository,
            revision=revision if separator and revision else None,
        )
    if wheel:
        return WheelSource(path=target)
    if editable:
        return LocalSource(path=target, mode="editable")
    if copied:
        return LocalSource(path=target, mode="copy")
    return IndexSource(requirement=target)


def _report_install(result: InstallResult) -> None:
    """Print the installed package and selected native entries."""
    click.echo(f"已安装 {result.package.name} {result.package.version or ''}".rstrip())
    if result.stages.entries.status == "failed":
        message = f"入口登记失败：{result.stages.entries.message}"
        raise click.ClickException(message)
    for entry in result.entries:
        if entry.enabled:
            click.echo(f"已启用 {entry.kind} {entry.module}")
    if result.restart_required:
        click.echo("重启后生效")


def _select_entry(root: Path, result: InstallResult) -> None:
    """Resolve a multi-entry installation interactively or report candidates."""
    if not sys.stdin.isatty():
        names = "、".join(item.module for item in result.entries)
        message = f"请使用 --module 指定入口（候选：{names}）"
        raise click.ClickException(message)
    click.echo("请选择要启用的入口：")
    for index, item in enumerate(result.entries, 1):
        click.echo(f"  {index}. {item.kind} {item.module}")
    selected = click.prompt("编号", type=click.IntRange(1, len(result.entries)))
    item = result.entries[selected - 1]
    try:
        entry = entries.enable(root, result.package.name, item.kind, item.module)
    except (ExtensionError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"已启用 {entry.kind} {entry.module}；重启后生效")
