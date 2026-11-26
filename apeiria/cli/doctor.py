"""Expose application diagnostics without native initialization or repair."""

from pathlib import Path

import click

from apeiria.diagnostics import inspect


@click.command()
@click.option(
    "--json", "as_json", is_flag=True, help="Output structured check results."
)
@click.pass_context
def doctor(ctx: click.Context, *, as_json: bool) -> None:
    """Check existing application prerequisites and report every observed failure."""
    root: Path = ctx.obj
    report = inspect(root)
    if as_json:
        click.echo(report.model_dump_json())
    else:
        for item in report.checks:
            click.echo(f"[{item.status}] {item.name}: {item.detail}")
        click.echo("诊断完成；未启动应用或执行修复，不保证插件加载或平台连通性")
    ctx.exit(0 if report.ok else 1)
