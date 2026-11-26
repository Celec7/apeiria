"""Rebuild business data while preserving instance configuration and credentials."""

import asyncio
import shutil
import subprocess
import tarfile
import time
from contextlib import nullcontext
from pathlib import Path

import click

from apeiria import config
from apeiria import db as database
from apeiria.admin import AuthError, read_credentials
from apeiria.extensions import ExtensionError
from apeiria.extensions.environment.environment import Environment

__all__ = ["reset"]

_PRESERVED_DATA = {
    "admin.json",
    "admin.json.lock",
    "backups",
    "config.yaml",
    "config.yaml.lock",
    "credentials",
    "webui",
}


@click.command()
@click.option("--yes", "confirmed", is_flag=True, help="Skip the destructive prompt.")
@click.pass_obj
def reset(root: Path, *, confirmed: bool) -> None:
    """Clear business data, rebuild the database and extension environment.

    Configuration, administrator credentials, credentials storage and the
    deployed WebUI release are preserved. A complete backup is written under
    ``data/backups`` before any file is removed.
    """
    data = root / "data"
    configuration = data / "config.yaml"
    credentials = data / "admin.json"
    if not configuration.is_file() or not credentials.is_file():
        message = "缺少配置或管理员凭据；请先运行 apeiria init"
        raise click.ClickException(message)
    try:
        snapshot = config.load(configuration)
        read_credentials(credentials)
    except (config.ConfigError, AuthError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    database_path = root / snapshot.config.apeiria.database
    updates = _git_path(root, "apeiria-updates")
    if not confirmed:
        click.confirm(
            "将备份并清空业务数据、扩展环境和应用更新记录；配置与凭据会保留。继续？",
            abort=True,
        )
    try:
        lease = (
            database.lease(database_path, exclusive=True)
            if database_path.is_file()
            else nullcontext()
        )
        with lease:
            backup = _backup(root, data, updates)
            _clear_data(data)
            shutil.rmtree(root / ".apeiria", ignore_errors=True)
            if updates is not None:
                shutil.rmtree(updates, ignore_errors=True)
        database.initialize(database_path)
        asyncio.run(Environment(root).initialize())
    except (database.DatabaseError, ExtensionError, OSError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"业务数据已重建；备份：{backup}")


def _backup(root: Path, data: Path, updates: Path | None) -> Path:
    """Write a compressed snapshot before any reset deletion."""
    directory = data / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"reset-{int(time.time())}.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        archive.add(data, arcname="data", filter=_backup_filter)
        environment = root / ".apeiria"
        if environment.exists():
            archive.add(environment, arcname=".apeiria", filter=_backup_filter)
        if updates is not None and updates.exists():
            archive.add(updates, arcname="apeiria-updates")
    return path


def _backup_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Exclude the backup directory and rebuildable virtual environments."""
    parts = Path(info.name).parts
    if "backups" in parts or ".venv" in parts or "__pycache__" in parts:
        return None
    return info


def _clear_data(data: Path) -> None:
    """Remove every business-data entry while preserving named instance files."""
    for entry in data.iterdir():
        if entry.name in _PRESERVED_DATA:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _git_path(root: Path, name: str) -> Path | None:
    """Resolve a git-private path without requiring the instance to be a repository."""
    result = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "rev-parse",
            "--path-format=absolute",
            "--git-path",
            name,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        return None
    value = result.stdout.strip()
    return Path(value) if value else None
