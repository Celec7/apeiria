"""Verify the standalone rollback script resolves retained deployment facts."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]
IDENTITY = "a" * 32


def _script() -> ModuleType:
    """Load the rollback script without importing the installed application."""
    spec = importlib.util.spec_from_file_location(
        "apeiria_rollback", ROOT / "scripts" / "rollback.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _home(tmp_path: Path, operation: dict[str, object]) -> Path:
    """Write one retained operation and its legacy configuration."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "config.yaml").write_text("apeiria:\n  database: data/custom.db\n")
    folder = data / "updates" / IDENTITY
    folder.mkdir(parents=True)
    (folder / "operation.json").write_text(json.dumps(operation))
    return tmp_path


def _operation(tmp_path: Path, **values: object) -> tuple[Path, Path]:
    """Build one failed operation with an existing SQLite backup."""
    backup = tmp_path / "backup.sqlite"
    backup.write_bytes(b"")
    operation = {
        "id": IDENTITY,
        "status": "failed",
        "backup": str(backup),
        "preview": {"source": {"head": "b" * 40}},
        **values,
    }
    return _home(tmp_path, operation), backup


def test_rollback_dry_run_uses_configured_database_path(tmp_path: Path, capsys) -> None:
    """Fall back to data/config.yaml when an operation records no database."""
    module = _script()
    home, backup = _operation(tmp_path)
    assert (
        module.main(["--cwd", str(home), "--id", IDENTITY, "--dry-run", "--restore-db"])
        == 0
    )
    output = capsys.readouterr().out
    assert f"将恢复数据库：{backup} -> {home / 'data/custom.db'}" in output
    assert f"将切换 Git HEAD：{'b' * 40}" in output


def test_rollback_dry_run_prefers_recorded_database_path(
    tmp_path: Path, capsys
) -> None:
    """Use the database path retained with the operation when present."""
    module = _script()
    home, _ = _operation(tmp_path, database_path="data/recorded.db")
    assert (
        module.main(["--cwd", str(home), "--id", IDENTITY, "--dry-run", "--restore-db"])
        == 0
    )
    output = capsys.readouterr().out
    assert f"-> {home / 'data/recorded.db'}" in output
    assert f"-> {home / 'data/custom.db'}" not in output
