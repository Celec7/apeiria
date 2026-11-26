"""Own simple reusable persona definitions independently from active session state."""

from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select, update

from apeiria.db import DbWriteGate
from apeiria.db.models import AIContextRow, AIPersonaDefaultRow, AIPersonaRow
from apeiria.harness.types import (
    PAGE_LIMIT,
    HarnessError,
    Persona,
    PersonaAmbiguousError,
    PersonaBinding,
    PersonaConflictError,
    PersonaDraft,
    PersonaSelection,
    body_version,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

MAX_CREATE_OPERATION_ID_LENGTH = 128


async def binding_current(
    session: AsyncSession, channel_id: int, binding: PersonaBinding | None
) -> bool:
    """Check stored instruction provenance inside the caller's owner transaction."""
    if binding is None:
        return True
    context = await session.get(AIContextRow, channel_id)
    if binding.binding != (context.persona_id if context else None):
        return False
    if binding.default_revision is not None:
        selected = await session.get(AIPersonaDefaultRow, 1)
        if (
            selected is None
            or selected.persona_id != binding.persona
            or selected.revision != binding.default_revision
        ):
            return False
    persona = await session.get(AIPersonaRow, binding.persona)
    return persona is not None and body_version(persona.body) == binding.body_version


def _value(row: AIPersonaRow) -> Persona:
    """Detach one definition without exposing database identity or sessions."""
    return Persona(id=row.id, title=row.title, body=row.body, revision=row.revision)


class Personas:
    """Provide read and edit operations without activating agent execution."""

    def __init__(self, gate: DbWriteGate) -> None:
        """Bind instance persistence without I/O, model clients or background tasks."""
        self._gate = gate

    async def get(self, identity: str) -> Persona | None:
        """Read an exact stable identity without falling back to a different persona."""
        async with self._gate.read() as session:
            row = await session.get(AIPersonaRow, identity)
            return _value(row) if row is not None else None

    async def get_operation(self, operation_id: str) -> Persona | None:
        """Reconcile a create operation without matching by title or content."""
        if not operation_id or len(operation_id) > MAX_CREATE_OPERATION_ID_LENGTH:
            raise HarnessError("人格创建操作标识无效")
        identity = uuid5(NAMESPACE_URL, f"apeiria:persona:{operation_id}").hex
        return await self.get(identity)

    async def default(self) -> Persona:
        """Read the selected default and its body in one consistent query."""
        return (await self.default_selection()).persona

    async def default_selection(self) -> PersonaSelection:
        """Read the current definition and global choice revision together."""
        async with self._gate.read() as session:
            row = await session.execute(
                select(AIPersonaRow, AIPersonaDefaultRow.revision)
                .join(
                    AIPersonaDefaultRow,
                    AIPersonaDefaultRow.persona_id == AIPersonaRow.id,
                )
                .where(AIPersonaDefaultRow.id == 1)
            )
            selected = row.one_or_none()
            if selected is None:
                reason = "默认人格配置不存在，请检查数据库"
                raise HarnessError(reason)
            persona, revision = selected
            return PersonaSelection(persona=_value(persona), revision=revision)

    async def set_default(
        self, identity: str, *, expected_revision: int
    ) -> PersonaSelection:
        """Change the global choice only when its captured revision is current."""
        async with self._gate.write() as session:
            persona = await session.get(AIPersonaRow, identity)
            if persona is None:
                reason = "未找到人格，请检查名称或 ID"
                raise HarnessError(reason)
            revision = await session.scalar(
                update(AIPersonaDefaultRow)
                .where(
                    AIPersonaDefaultRow.id == 1,
                    AIPersonaDefaultRow.revision == expected_revision,
                )
                .values(persona_id=identity, revision=expected_revision + 1)
                .returning(AIPersonaDefaultRow.revision)
            )
            if revision is None:
                reason = "默认人格已修改，请刷新后重试"
                raise PersonaConflictError(reason)
            return PersonaSelection(persona=_value(persona), revision=revision)

    async def list(self, *, after: str = "", limit: int = 100) -> tuple[Persona, ...]:
        """Page definitions by stable identity, permitting duplicate titles."""
        if not 1 <= limit <= PAGE_LIMIT:
            reason = "人格列表查询范围无效"
            raise HarnessError(reason)
        async with self._gate.read() as session:
            rows = await session.scalars(
                select(AIPersonaRow)
                .where(AIPersonaRow.id > after)
                .order_by(AIPersonaRow.id)
                .limit(limit)
            )
            return tuple(_value(row) for row in rows)

    async def resolve(self, selector: str) -> Persona:
        """Resolve exact ID first, then an unambiguous exact title."""
        async with self._gate.read() as session:
            row = await session.get(AIPersonaRow, selector)
            if row is not None:
                return _value(row)
            rows = list(
                await session.scalars(
                    select(AIPersonaRow).where(AIPersonaRow.title == selector).limit(2)
                )
            )
            if len(rows) > 1:
                reason = "存在同名人格，请使用人格 ID 指定"
                raise PersonaAmbiguousError(reason)
            if not rows:
                reason = "未找到人格，请检查名称或 ID"
                raise HarnessError(reason)
            return _value(rows[0])

    async def create(
        self, draft: PersonaDraft, *, operation_id: str | None = None
    ) -> Persona:
        """Create or reconcile one definition under a stable caller operation ID."""
        draft = PersonaDraft.model_validate(draft.model_dump())
        if operation_id is not None and (
            not operation_id or len(operation_id) > MAX_CREATE_OPERATION_ID_LENGTH
        ):
            raise HarnessError("人格创建操作标识无效")
        identity = (
            uuid5(NAMESPACE_URL, f"apeiria:persona:{operation_id}").hex
            if operation_id is not None
            else uuid4().hex
        )
        async with self._gate.write() as session:
            existing = await session.get(AIPersonaRow, identity)
            if existing is not None:
                if existing.title != draft.title or existing.body != draft.body:
                    raise PersonaConflictError("创建标识已用于其他人格内容")
                return _value(existing)
            row = AIPersonaRow(
                id=identity, title=draft.title, body=draft.body, revision=1
            )
            session.add(row)
            await session.flush()
            return _value(row)

    async def edit(
        self, identity: str, draft: PersonaDraft, *, expected_revision: int
    ) -> Persona:
        """Save a full definition without changing identity or session state."""
        draft = PersonaDraft.model_validate(draft.model_dump())
        async with self._gate.write() as session:
            statement = (
                update(AIPersonaRow)
                .where(
                    AIPersonaRow.id == identity,
                    AIPersonaRow.revision == expected_revision,
                )
                .values(
                    title=draft.title, body=draft.body, revision=expected_revision + 1
                )
                .returning(AIPersonaRow)
            )
            row = await session.scalar(statement)
            if row is None:
                reason = "人格已修改或不存在，请刷新后保存"
                raise PersonaConflictError(reason)
            return _value(row)
