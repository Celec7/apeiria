"""Persist plugin response policies independently of the package entry."""

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert

from apeiria.access.types import (
    AccessConflictError,
    Context,
    Decision,
    Policy,
    Snapshot,
)
from apeiria.db import DbWriteGate
from apeiria.db.models import AccessRow

__all__ = ["Access"]


class Access:
    """Persist atomic policy snapshots and reject stale administrator drafts."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind the existing application database without introducing a lifecycle."""
        self._gate = gate

    async def snapshot(self) -> Snapshot:
        """Read policy and revision from one database row and one SELECT."""
        async with self._gate.read() as session:
            row = await session.scalar(select(AccessRow).where(AccessRow.id == 1))
            return (
                Snapshot(**row.value, revision=row.revision)
                if row
                else Snapshot(revision=0)
            )

    async def save(self, policy: Policy, *, expected_revision: int) -> Snapshot:
        """Atomically replace a policy only if its committed revision still matches."""
        snapshot = Snapshot(**policy.model_dump(), revision=expected_revision + 1)
        value = policy.model_dump(mode="json")
        async with self._gate.write() as session:
            statement = (
                insert(AccessRow)
                .values(id=1, revision=1, value=value)
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(AccessRow.revision)
                if expected_revision == 0
                else update(AccessRow)
                .where(AccessRow.id == 1, AccessRow.revision == expected_revision)
                .values(revision=snapshot.revision, value=value)
                .returning(AccessRow.revision)
            )
            if await session.scalar(statement) is None:
                raise AccessConflictError("访问控制已被修改，请刷新后合并当前规则")
            return snapshot

    async def decide(self, plugin: str | None, context: Context) -> Decision:
        """Explain the current committed policy independently of native permissions."""
        return (await self.snapshot()).decide(plugin, context)
