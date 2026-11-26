"""Interactive and unattended Git source updates."""

import asyncio
import fcntl
import json
from pathlib import Path
from typing import Any, cast

import click

from apeiria import config
from apeiria.files import locked
from apeiria.updates.execution import apply
from apeiria.updates.records import history
from apeiria.updates.records.model import Channel
from apeiria.updates.service import Engine
from apeiria.updates.types import UpdateError


def _engine(root: Path) -> Engine:
    """Resolve the configured database protected by an update."""
    snapshot = config.load(root / "data/config.yaml")
    database = (root / snapshot.config.apeiria.database).resolve()
    return Engine(
        root,
        database=database,
        mirrors=snapshot.config.apeiria.updates.github_mirrors,
    )


def _running(root: Path) -> bool:
    """Report a live instance without taking ownership of its database lease."""
    snapshot = config.load(root / "data/config.yaml")
    database = (root / snapshot.config.apeiria.database).resolve()
    lock = database.with_name(database.name + ".instance.lock")
    if not lock.exists():
        return False
    with lock.open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    return False


def _latest(engine: Engine) -> dict[str, Any] | None:
    """Read the latest record for status and rollback commands."""
    value = history.latest(engine.root)
    return (
        None if value is None else value.model_dump(mode="json", exclude={"token_hash"})
    )


def _target(engine: Engine, channel: Channel) -> str:
    """Resolve the default stable target without guessing a dev commit."""
    if channel == "dev":
        raise UpdateError("dev 通道必须用 --target 指定 commit 或 branch")  # noqa: TRY003
    catalog = asyncio.run(engine.releases())
    if catalog.recommended is not None:
        return catalog.recommended
    if catalog.releases:
        return catalog.releases[0].tag
    raise UpdateError("没有可用的 stable release")  # noqa: TRY003


@click.command()
@click.option("--channel", type=click.Choice(["stable", "dev"]), default="stable")
@click.option("--target", help="tag、branch 或 commit；stable 默认最新 release。")
@click.option("--check", is_flag=True, help="只检查当前状态和可用版本。")
@click.option("--status", is_flag=True, help="读取最近一次更新记录。")
@click.option("--rollback", is_flag=True, help="回滚最近一次更新；要求应用已停止。")
@click.option("--restore-db", is_flag=True, help="回滚时同时恢复数据库备份。")
@click.option("--yes", is_flag=True, help="无人值守执行，不询问确认。")
@click.pass_obj
def update(  # noqa: C901 - one operator-facing command.
    root: Path,
    *,
    channel: str,
    target: str | None,
    check: bool,
    status: bool,
    rollback: bool,
    restore_db: bool,
    yes: bool,
) -> None:
    """Update Apeiria from its Git worktree."""
    try:
        engine = _engine(root)
    except (config.ConfigError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    if status:
        value = _latest(engine)
        click.echo(
            json.dumps(value, ensure_ascii=False, indent=2) if value else "没有更新记录"
        )
        return
    if rollback:
        _rollback(engine, restore_db=restore_db)
        return
    if check:
        _check(engine, channel)
        return
    selected = cast("Channel", channel)
    chosen = target or _target(engine, selected)
    try:
        record, token = asyncio.run(engine.preview(chosen, selected))
    except (UpdateError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(
        f"当前 {record.base_commit[:12]} -> 目标 {record.target_commit[:12]} "
        f"({record.channel})"
    )
    click.echo(f"前端: {record.frontend_kind}")
    if not yes and not click.confirm("确认更新？", default=False):
        click.echo("已取消")
        return
    running = _running(root)
    try:
        if running:
            await_control = asyncio.run(_control(root, record.id))
            if not await_control:
                raise UpdateError("应用未接纳更新请求")  # noqa: TRY301
        else:
            asyncio.run(engine.apply(record.id, None))
    except (UpdateError, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"更新已交给后台进程；状态 token 已写入本地记录 {record.id}")
    settings = config.load(root / "data/config.yaml").config.nonebot
    click.echo(
        "更新状态页会临时接管 "
        f"{settings.get('host', '127.0.0.1')}:{settings.get('port', 8080)}"
    )
    click.echo(f"浏览器 token（仅供本次状态页）: {token}")
    if running:
        _follow(engine, record.id)


def _check(engine: Engine, channel: str) -> None:
    """Print the current checkout and the selected channel's visible targets."""
    try:
        snapshot = asyncio.run(engine.status())
        click.echo(
            json.dumps(
                {
                    "head": snapshot.head,
                    "branch": snapshot.branch,
                    "dirty": bool(snapshot.changes),
                },
                ensure_ascii=False,
            )
        )
        if channel == "stable":
            catalog = asyncio.run(engine.releases())
            click.echo(
                json.dumps(
                    {
                        "remote": catalog.remote,
                        "recommended": catalog.recommended,
                        "releases": [release.tag for release in catalog.releases],
                    },
                    ensure_ascii=False,
                )
            )
    except (UpdateError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


def _rollback(engine: Engine, *, restore_db: bool) -> None:
    """Restore the latest completed attempt only while no instance owns the database."""
    if _running(engine.root):
        raise click.ClickException("应用正在运行；请先停止应用再执行回滚")
    try:
        record = history.latest(engine.root)
        if record is None:
            raise click.ClickException("没有可回滚的更新记录")
        if record.phase == "committed" and not restore_db:
            click.echo("该更新已提交；如需恢复数据库请加 --restore-db")
        with locked(engine.root / history.ROOT / "writer") as descriptor:
            asyncio.run(
                apply.rollback(
                    engine.root,
                    record,
                    descriptor,
                    restore_database=restore_db or record.phase != "committed",
                )
            )
        history.clear_current(engine.root)
        click.echo(f"已回滚到 {record.base_commit[:12]}")
    except (UpdateError, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


async def _control(root: Path, identity: str) -> bool:
    """Ask the running instance to hand one prepared update to its updater."""
    socket = root / "data/updates/control.sock"
    reader, writer = await asyncio.open_unix_connection(socket)
    try:
        writer.write(json.dumps({"action": "apply", "id": identity}).encode() + b"\n")
        await writer.drain()
        response = json.loads(await reader.readline())
    finally:
        writer.close()
        await writer.wait_closed()
    if not isinstance(response, dict) or response.get("ok") is not True:
        raise UpdateError(
            str(response.get("error", "应用未接纳更新请求"))
            if isinstance(response, dict)
            else "应用未接纳更新请求"
        )
    return True


def _follow(engine: Engine, identity: str) -> None:
    """Follow the durable phase after the Web instance hands off the process."""
    import time

    deadline = time.monotonic() + 600
    previous = None
    while time.monotonic() < deadline:
        try:
            record = engine.get(identity)
        except ValueError, OSError:
            time.sleep(1)
            continue
        if record.phase != previous:
            click.echo(f"更新状态：{record.phase}")
            previous = record.phase
        if record.phase in {"committed", "rolled_back", "failed"}:
            if record.error:
                click.echo(record.error)
            return
        time.sleep(1)
    raise click.ClickException(  # noqa: TRY003
        "更新状态读取超时，请查看 Web 状态或更新记录"
    )
