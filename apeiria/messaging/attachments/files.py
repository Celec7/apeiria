"""Inspect published file signatures and persist final directory entries."""

import os
from pathlib import Path


def media_type(prefix: bytes) -> str:
    """Allow inline raster types only when their file signature matches."""
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if prefix.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


def sync(directory: Path) -> None:
    """Persist a publication's directory entry before metadata can commit."""
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
