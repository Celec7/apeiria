"""Install a partial typed application state for isolated management route tests."""

from types import SimpleNamespace
from typing import cast

from fastapi import FastAPI

from apeiria.assembly.state import AppState


def install_state(app: FastAPI, **owners: object) -> AppState:
    """Attach only the owners a route test uses."""
    state = cast("AppState", SimpleNamespace(**owners))
    app.state.runtime = state
    return state
