"""Provide one initialized instance and the shared Web application fixtures."""

import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from apeiria import config, db
from apeiria.admin import set_password
from tests.support.web import PASSWORD
from tests.support.web import app as app
from tests.support.web import client as client


@dataclass(frozen=True)
class Instance:
    """Identify the files every runnable instance needs."""

    root: Path
    config: Path
    database: Path
    admin: Path


@pytest.fixture
def instance(tmp_path: Path) -> Instance:
    """Create a minimal runnable instance without starting a process."""
    root = tmp_path / "instance"
    root.mkdir()
    config_path = root / "data/config.yaml"
    config.initialize(config_path)
    admin = root / "data/admin.json"
    set_password(admin, "admin", PASSWORD, create=True)
    database = root / "data/apeiria.db"
    db.initialize(database)
    return Instance(root=root, config=config_path, database=database, admin=admin)


@pytest.fixture
def short_instance() -> Iterator[Instance]:
    """Create a native instance under a short path for Unix control sockets."""
    root = Path(tempfile.mkdtemp(prefix="apeiria-", dir=tempfile.gettempdir()))
    try:
        config_path = root / "data/config.yaml"
        config.initialize(config_path)
        admin = root / "data/admin.json"
        set_password(admin, "admin", PASSWORD, create=True)
        database = root / "data/apeiria.db"
        db.initialize(database)
        yield Instance(
            root=root,
            config=config_path,
            database=database,
            admin=admin,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)
