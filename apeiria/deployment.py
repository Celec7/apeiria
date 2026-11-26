"""Detect deployments whose code is owned outside the application process."""

import os
from pathlib import Path

__all__ = ["container"]


def container() -> bool:
    """Report whether this process runs inside an externally updated container."""
    declared = os.environ.get("APEIRIA_DEPLOYMENT")
    if declared is not None:
        return declared.strip().lower() == "container"
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()
