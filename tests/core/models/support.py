"""Provide model ledger reads for core model tests."""

from apeiria.models.ledger import Call
from apeiria.models.service import Models


async def call(models: Models, identity: str) -> Call:
    """Read one call through the public ledger interface."""
    detail = await models.call(identity)
    assert detail is not None
    return detail.call
