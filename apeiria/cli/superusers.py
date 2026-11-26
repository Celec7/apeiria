"""Manage explicitly qualified superuser identities from the CLI."""

from pathlib import Path
from typing import Literal

import click

from apeiria import config
from apeiria.superusers import management
from apeiria.superusers.claims import ClaimError, Claims


@click.group()
def superusers() -> None:
    """Inspect and change platform-qualified superuser grants."""


@superusers.command("list")
@click.pass_obj
def list_grants(root: Path) -> None:
    """List persisted superuser grants without starting NoneBot."""
    try:
        snapshot = management.read(root / "data/config.yaml")
    except (config.ConfigError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"配置版本：{snapshot.revision}")
    for identity in snapshot.identities:
        click.echo(identity)


@superusers.command("grant")
@click.argument("identity")
@click.option("--revision", required=True, help="Configuration revision from list.")
@click.pass_obj
def grant(root: Path, identity: str, revision: str) -> None:
    """Grant one exact ``platform:subject`` identity."""
    _change(root, identity, "grant", revision)


@superusers.command("revoke")
@click.argument("identity")
@click.option("--revision", required=True, help="Configuration revision from list.")
@click.pass_obj
def revoke(root: Path, identity: str, revision: str) -> None:
    """Revoke one exact ``platform:subject`` identity."""
    _change(root, identity, "revoke", revision)


@superusers.group("claim")
def claim() -> None:
    """Explicitly issue, inspect or revoke the one-time private claim token."""


@claim.command("generate")
@click.pass_obj
def claim_generate(root: Path) -> None:
    """Generate and display a new ten-minute claim token once."""
    try:
        issued = Claims(root).generate()
    except (ClaimError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"认领口令（仅显示一次，有效至 Unix 时间 {issued.expires_at}）：")
    click.echo(issued.token)


@claim.command("status")
@click.pass_obj
def claim_status(root: Path) -> None:
    """Inspect claim status without revealing its cleartext token."""
    try:
        status = Claims(root).status()
    except (ClaimError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"状态：{status.state}")
    if status.expires_at is not None:
        click.echo(f"到期时间：{status.expires_at}")
    if status.identity is not None:
        click.echo(f"已绑定身份：{status.identity}")


@claim.command("revoke")
@click.pass_obj
def claim_revoke(root: Path) -> None:
    """Revoke the current uncommitted token without removing grants."""
    try:
        status = Claims(root).revoke()
    except (ClaimError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"认领口令状态：{status.state}")


def _change(
    root: Path, identity: str, operation: Literal["grant", "revoke"], revision: str
) -> None:
    """Commit a revision-bound grant change and report saved versus applied state."""
    try:
        result = management.change(
            root / "data/config.yaml",
            identity,
            operation,
            expected_revision=revision,
        )
    except (config.ConfigError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"已保存；新配置版本：{result.revision}")
    click.echo("CLI 未运行应用进程，现有进程需通过超级用户 WebUI 管理或重启后应用")


__all__ = ["superusers"]
