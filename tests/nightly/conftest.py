"""Own short native roots and mark every nightly golden as slow."""

import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Use a short root so native Unix control sockets stay below the path limit."""
    root = Path(tempfile.mkdtemp(prefix="apeiria-nightly-"))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Keep every nightly golden out of the fast PR suite."""
    nightly = Path(__file__).resolve().parent
    for item in items:
        if Path(item.path).resolve().is_relative_to(nightly):
            item.add_marker(pytest.mark.slow)
