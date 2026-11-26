"""Package the management frontend archive consumed by stable releases."""

from pathlib import Path

import click

from apeiria.frontend import FrontendError, pack


@click.group()
def frontend() -> None:
    """Package a verified management frontend archive for a GitHub Release."""


@frontend.command("pack")
@click.argument(
    "directory", type=click.Path(path_type=Path, exists=True, file_okay=False)
)
@click.argument("archive", type=click.Path(path_type=Path))
@click.option("--source-revision", help="Exact Git commit paired with this build.")
def package(directory: Path, archive: Path, source_revision: str | None) -> None:
    """Create a verified ZIP and print its complete SHA-256 digest."""
    try:
        click.echo(pack(directory, archive, source_revision=source_revision))
    except (FrontendError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
