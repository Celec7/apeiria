"""Inspect stored attachment references through the application owner."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import click
from sqlalchemy.exc import SQLAlchemyError

from apeiria import config
from apeiria.db import Database
from apeiria.messaging.attachments import AttachmentError
from apeiria.messaging.attachments.store import Attachments
from apeiria.messaging.factory import open_attachments
from apeiria.messaging.messages import Messages


@asynccontextmanager
async def _store(root: Path) -> AsyncGenerator[Attachments]:
    """Release the standalone connection without starting a framework runtime."""
    settings = config.load(root / "data/config.yaml").config.apeiria
    database = Database(root / settings.database)
    messages = Messages(database.gate)
    try:
        async with open_attachments(
            database.gate,
            root / "data/attachments",
            references=messages,
            media=messages,
            upload_ttl_days=settings.attachments.upload_ttl_days,
            cache_ttl_days=settings.attachments.cache_ttl_days,
        ) as attachments:
            yield attachments
    finally:
        await database.close()


@click.group()
def attachments() -> None:
    """List live attachment references or read physical and logical totals."""


@attachments.command("list")
@click.option("--source", type=click.Choice(["upload", "cache"]), default=None)
@click.option("--after", default="")
@click.option("--limit", type=click.IntRange(1, 200), default=100)
@click.pass_obj
def listing(
    root: Path,
    source: Literal["upload", "cache"] | None,
    after: str,
    limit: int,
) -> None:
    """Return one stable page without reading or fetching file content."""

    async def run() -> str:
        """Read one page through the attachment owner."""
        async with _store(root) as store:
            page = await store.list(after=after, limit=limit, source=source)
            return page.model_dump_json()

    try:
        click.echo(asyncio.run(run()))
    except AttachmentError as exc:
        raise click.ClickException(str(exc)) from exc
    except (config.ConfigError, OSError, SQLAlchemyError) as exc:
        raise click.ClickException(
            "附件列表无法读取，请检查配置、数据库及存储"
        ) from exc


@attachments.command("stats")
@click.pass_obj
def stats(root: Path) -> None:
    """Read registered physical content and logical reference totals."""
    try:
        click.echo(asyncio.run(_stats(root)))
    except AttachmentError as exc:
        raise click.ClickException(str(exc)) from exc
    except (config.ConfigError, OSError, SQLAlchemyError) as exc:
        raise click.ClickException(
            "附件统计无法读取，请检查配置、数据库及存储"
        ) from exc


async def _stats(root: Path) -> str:
    """Read attachment totals through the standalone owner."""
    async with _store(root) as store:
        return (await store.stats()).model_dump_json()
