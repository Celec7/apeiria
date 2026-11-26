"""Expose database creation and maintenance without starting a NoneBot runtime."""

from collections.abc import Callable
from pathlib import Path

import click
from pydantic import BaseModel

from apeiria import config
from apeiria import db as database
from apeiria.db import maintenance


@click.group()
@click.pass_context
def db(ctx: click.Context) -> None:
    """Manage the configured database explicitly, preserving existing files."""
    root: Path = ctx.obj
    try:
        ctx.obj = root / config.load(root / "data/config.yaml").config.apeiria.database
    except (config.ConfigError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


def _perform(action: Callable[[], BaseModel | None]) -> BaseModel | None:
    """Translate expected maintenance failures without claiming mutation rollback."""
    try:
        result = action()
    except database.DatabaseError as exc:
        raise click.ClickException(str(exc)) from exc
    except OSError as exc:
        raise click.ClickException(
            "数据库维护结果未确认，请检查文件与磁盘；备份目标若已存在请先核对，勿覆盖"
        ) from exc
    if result is not None:
        click.echo(result.model_dump_json())
    return result


@db.command("init")
@click.pass_obj
def initialize(path: Path) -> None:
    """Create a new database with the canonical schema, refusing any existing file."""
    _perform(lambda: database.initialize(path))
    click.echo("数据库已初始化")


@db.command("upgrade")
@click.pass_obj
def upgrade(path: Path) -> None:
    """Upgrade only a database with a recognized unique revision."""
    _perform(lambda: database.upgrade(path))
    click.echo("数据库已升级")


@db.command("status")
@click.pass_obj
def status(path: Path) -> None:
    """Read page counts and observed main-file and WAL sizes."""
    _perform(lambda: maintenance.storage(path))


@db.command("check")
@click.option("--full", is_flag=True, help="Include index consistency comparisons.")
@click.pass_context
def check(ctx: click.Context, *, full: bool) -> None:
    """Report physical consistency and foreign-key violations without repair."""
    result = _perform(lambda: maintenance.check(ctx.obj, full=full))
    if isinstance(result, maintenance.Check) and not result.ok:
        ctx.exit(1)


@db.command("backup")
@click.argument("destination", type=click.Path(path_type=Path))
@click.pass_obj
def backup(path: Path, destination: Path) -> None:
    """Publish a standalone consistent backup to a new explicit file."""
    _perform(lambda: maintenance.backup(path, destination))


@db.command("restore")
@click.argument("source", type=click.Path(path_type=Path, exists=True, dir_okay=False))
@click.option(
    "--dry-run",
    is_flag=True,
    help="Validate the backup and offline conditions without changing the database.",
)
@click.option("--yes", is_flag=True, help="Confirm overwriting current database facts.")
@click.pass_obj
def restore(path: Path, source: Path, *, dry_run: bool, yes: bool) -> None:
    """Restore the current database from one explicit offline backup."""
    if not dry_run and not yes:
        message = "恢复将用备份覆盖当前数据库；请停机并显式使用 db restore --yes"
        raise click.ClickException(message)
    _perform(lambda: maintenance.restore(path, source, dry_run=dry_run))


@db.command("checkpoint")
@click.pass_obj
def checkpoint(path: Path) -> None:
    """Attempt a passive WAL checkpoint and report its actual counters."""
    _perform(lambda: maintenance.checkpoint(path))


@db.command("vacuum")
@click.option("--yes", is_flag=True, help="Confirm physical space reclamation.")
@click.pass_obj
def vacuum(path: Path, *, yes: bool) -> None:
    """Reclaim free pages after explicit confirmation, without deleting history."""
    if not yes:
        click.confirm(
            "空间回收可能暂时阻塞写入并需要额外磁盘空间；确认在低峰期执行？",
            abort=True,
        )
    _perform(lambda: maintenance.vacuum(path))


@db.command("reset")
@click.option("--yes", is_flag=True, help="Confirm replacing all database facts.")
@click.pass_obj
def reset(path: Path, *, yes: bool) -> None:
    """Rebuild a stopped known database, retaining a verified pre-reset copy."""
    if not yes:
        message = "重建将清除所有数据库记录及登录会话；请停机并显式使用 db reset --yes"
        raise click.ClickException(message)
    _perform(lambda: maintenance.reset(path))
