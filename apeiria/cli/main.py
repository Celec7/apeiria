"""Define terminal entry points for application initialization and maintenance."""

import asyncio
from pathlib import Path

import click

from apeiria import config
from apeiria import db as database
from apeiria.admin import AuthError, read_credentials, set_password
from apeiria.cli.attachments import attachments
from apeiria.cli.config import config as config_command
from apeiria.cli.db import db
from apeiria.cli.doctor import doctor
from apeiria.cli.extensions import extensions
from apeiria.cli.frontend import frontend
from apeiria.cli.logs import logs
from apeiria.cli.reset import reset
from apeiria.cli.superusers import superusers
from apeiria.cli.updates import update
from apeiria.extensions import ExtensionError
from apeiria.extensions.environment.environment import Environment
from apeiria.restart import RunError
from apeiria.updates import UpdateError


@click.group()
@click.version_option(package_name="apeiria_bot")
@click.option("--cwd", type=click.Path(path_type=Path), default=".")
@click.pass_context
def main(ctx: click.Context, cwd: Path) -> None:
    """Manage a NoneBot application in the selected directory."""
    ctx.obj = cwd.resolve()


@main.command()
@click.option("--username", default="admin", show_default=True)
@click.pass_obj
def init(root: Path, username: str) -> None:
    """Prepare configuration, credentials, database and the extension environment."""
    try:
        _initialize(root, username)
    except (
        AuthError,
        config.ConfigError,
        database.DatabaseError,
        ExtensionError,
        OSError,
        TimeoutError,
    ) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("应用已初始化：配置、管理员凭据、数据库和独立扩展环境已准备")


def _initialize(root: Path, username: str) -> None:
    """Complete missing setup while validating and preserving existing resources."""
    path = root / "data/config.yaml"
    credentials = root / "data/admin.json"
    snapshot = config.load(path) if path.exists() else config.initialize(path)
    if credentials.exists():
        read_credentials(credentials)
    else:
        password = click.prompt("管理员密码", hide_input=True, confirmation_prompt=True)
        set_password(credentials, username, password, create=True)
    database_path = root / snapshot.config.apeiria.database
    if database_path.exists():
        database.upgrade(database_path)
    else:
        database.initialize(database_path)
    environment = Environment(root)
    if environment.lockfile.is_file() and environment.site_packages.is_dir():
        with environment.lock():
            environment.check()
    else:
        asyncio.run(environment.initialize())


def _needs_init(root: Path) -> bool:
    """Detect missing application resources without modifying any files."""
    path = root / "data/config.yaml"
    if not path.is_file():
        return True
    settings = config.load(path).config.apeiria
    environment = Environment(root)
    return not all(
        (
            (root / "data/admin.json").is_file(),
            (root / settings.database).is_file(),
            environment.manifest.is_file(),
            environment.lockfile.is_file(),
            environment.site_packages.is_dir(),
        )
    )


@main.command()
@click.option("--username", default="admin", show_default=True)
@click.password_option(confirmation_prompt=True)
@click.pass_obj
def password(root: Path, username: str, password: str) -> None:
    """Set administrator credentials and invalidate existing sessions."""
    try:
        set_password(root / "data/admin.json", username, password, create=False)
    except (AuthError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("管理员凭据已更新，已有登录将失效")


@main.command()
@click.option(
    "--reload", is_flag=True, help="Restart after application or plugin source changes."
)
@click.pass_obj
def run(root: Path, *, reload: bool) -> None:
    """Run the native NoneBot application and management interface."""
    from apeiria.app import run as run_application

    try:
        if _needs_init(root):
            click.confirm(
                "应用尚未完成初始化，是否现在初始化？", default=True, abort=True
            )
            _initialize(root, "admin")
            click.echo("应用已初始化，正在启动")
        run_application(root, reload=reload)
    except (
        config.ConfigError,
        database.DatabaseError,
        ExtensionError,
        AuthError,
        OSError,
        RunError,
        TimeoutError,
        UpdateError,
    ) as exc:
        raise click.ClickException(str(exc)) from exc


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.pass_obj
def preflight(root: Path, *, host: str) -> None:
    """Start the management server without adapters and verify /healthz."""
    from apeiria.preflight import run as run_preflight

    try:
        run_preflight(root, host=host)
    except (
        config.ConfigError,
        database.DatabaseError,
        ExtensionError,
        AuthError,
        OSError,
        TimeoutError,
        UpdateError,
    ) as exc:
        raise click.ClickException(str(exc)) from exc


main.add_command(config_command)
main.add_command(extensions, name="ext")
main.add_command(update)
main.add_command(attachments)
main.add_command(frontend)
main.add_command(logs)
main.add_command(doctor)
main.add_command(db)
main.add_command(reset)
main.add_command(superusers)
