"""Validate persisted ledger closed sets into their declared value types."""

from pydantic import TypeAdapter

from apeiria.models.ledger.types import CostStatus, Level, Status

STATUS = TypeAdapter(Status)
LEVEL = TypeAdapter(Level)
COST_STATUS = TypeAdapter(CostStatus)
