"""Read retained operational output without starting a NoneBot application."""

import asyncio
from pathlib import Path

import click

from apeiria.logs import LogError, LogFilter, Logs

LEVELS = {
    "ALL": 0,
    "TRACE": 5,
    "DEBUG": 10,
    "INFO": 20,
    "SUCCESS": 25,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}


@click.command("logs")
@click.option(
    "--level", type=click.Choice(tuple(LEVELS), case_sensitive=False), default="ALL"
)
@click.option("--query", default="", help="Search retained text or source names.")
@click.option("--before", help="Continue backward using a previous page cursor.")
@click.option("--limit", type=click.IntRange(1, 200), default=100)
@click.option(
    "--follow", is_flag=True, help="Follow new retained output until interrupted."
)
@click.pass_obj
def logs(
    root: Path, level: str, query: str, before: str | None, limit: int, *, follow: bool
) -> None:
    """Print a bounded retained page, optionally following its forward tail."""
    owner = Logs(root)
    try:
        filters = LogFilter(level=LEVELS[level], query=query)
        page = owner.history(before=before, filters=filters, limit=limit)
        click.echo(page.model_dump_json())
        if follow and page.tail:
            asyncio.run(_follow(owner, page.tail, filters))
    except (LogError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


async def _follow(owner: Logs, cursor: str, filters: LogFilter) -> None:
    """Release each page before waiting for more operational output."""
    async for page in owner.follow(cursor, filters=filters):
        click.echo(page.model_dump_json())
