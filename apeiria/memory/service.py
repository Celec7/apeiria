"""Expose memory writes, reads and retrieval through one capability owner."""

from typing import TYPE_CHECKING

from apeiria.db import DbWriteGate
from apeiria.memory.ports import MemoryMessageFacts
from apeiria.messaging import MessageRef
from apeiria.text.tokenizer import Tokenizer

from . import text
from .access import MemoryAccess
from .index import MemoryIndex
from .maintenance import MemoryMaintenance
from .recall import DEFAULT_PACK_TOKEN_BUDGET, MemoryRecall
from .records import MemoryRecords
from .types import (
    MemoryEraseReceipt,
    MemoryItem,
    MemoryOperationError,
    MemoryPack,
    MemoryPage,
    MemoryPolicyError,
    MemoryWriteIntent,
    MemoryWriteReceipt,
)

if TYPE_CHECKING:
    from apeiria.models.ports import ModelEmbedder


class Memories:
    """Own memory policy, persistence and retrieval without exposing storage."""

    def __init__(
        self,
        gate: DbWriteGate,
        messages: MemoryMessageFacts,
        models: ModelEmbedder | None = None,
    ) -> None:
        """Bind storage, source authority, lexical work and optional embeddings."""
        self._gate = gate
        self._messages = messages
        self._access = MemoryAccess(gate, messages)
        self._tokenizer = Tokenizer()
        self._records = MemoryRecords(gate, self._tokenizer)
        self._index = MemoryIndex(gate, self._tokenizer, models)
        self._recall = MemoryRecall(gate, self._access, self._tokenizer, self._index)
        self._maintenance = MemoryMaintenance(messages, self._records, self._index)

    async def write(
        self,
        intent: MemoryWriteIntent,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
        run_id: str,
    ) -> MemoryWriteReceipt:
        """Validate one model proposal and return a synchronized write receipt."""
        actor = f"run:{run_id}"
        now = text.now_ms()
        try:
            context = await self._access.context(
                inputs, background, channel_id, now_ms=now
            )
            if intent.intent in {"create", "supersede"}:
                assert intent.audience is not None
                plan = await self._access.prepare_write(
                    intent=intent.intent,
                    attribution=intent.attribution,
                    assertion=intent.assertion,
                    audience=intent.audience,
                    subject_kind=intent.subject,
                    evidence_refs=intent.evidence,
                    valid_until_ms=intent.valid_until_ms,
                    context=context,
                )
                embedding = await self._index.document(plan.assertion)
                if intent.intent == "create":
                    return await self._records.create(
                        plan,
                        run_id=run_id,
                        actor=actor,
                        context=context,
                        embedding=embedding,
                    )
                assert intent.target_memory_id is not None
                return await self._records.supersede(
                    plan,
                    intent.target_memory_id,
                    run_id=run_id,
                    actor=actor,
                    context=context,
                    embedding=embedding,
                )
            assert intent.target_memory_id is not None
            if intent.intent == "retract":
                evidence = self._access.evidence(intent.evidence, context)
                return await self._records.retract(
                    intent.target_memory_id,
                    evidence,
                    run_id=run_id,
                    actor=actor,
                    context=context,
                )
            return await self._records.archive(
                intent.target_memory_id,
                run_id=run_id,
                actor=actor,
                context=context,
            )
        except MemoryPolicyError as exc:
            return await self._records.audit_reject(actor, "rejected_policy", str(exc))
        except MemoryOperationError as exc:
            return await self._records.audit_reject(actor, "rejected_invalid", str(exc))

    async def read(
        self,
        identity: str,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
    ) -> MemoryItem | None:
        """Read one visible memory without revealing out-of-scope existence."""
        context = await self._access.context(
            inputs, background, channel_id, now_ms=text.now_ms()
        )
        return await self._records.read(identity, context)

    async def search(
        self,
        query: str,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
        include_historical: bool = False,
        include_archived: bool = False,
        limit: int = 20,
        budget_tokens: int | None = None,
    ) -> MemoryPack:
        """Search visible memories by lexical and optional semantic signals."""
        return await self._recall.search(
            query,
            inputs=inputs,
            background=background,
            channel_id=channel_id,
            include_historical=include_historical,
            include_archived=include_archived,
            limit=limit,
            budget_tokens=budget_tokens,
        )

    async def recall(
        self,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
        limit: int = 24,
        budget_tokens: int | None = DEFAULT_PACK_TOKEN_BUDGET,
    ) -> MemoryPack:
        """Return the deterministic automatic pack for one current Run."""
        return await self._recall.automatic(
            inputs=inputs,
            background=background,
            channel_id=channel_id,
            limit=limit,
            budget_tokens=budget_tokens,
        )

    async def erase(
        self,
        identity: str,
        *,
        inputs: tuple[MessageRef, ...],
        background: tuple[MessageRef, ...] = (),
        channel_id: int,
        run_id: str,
        reason: str = "user_request",
    ) -> MemoryEraseReceipt:
        """Erase one item only when the current Run contains the owner request."""
        try:
            context = await self._access.context(
                inputs, background, channel_id, now_ms=text.now_ms()
            )
        except MemoryOperationError as exc:
            return MemoryEraseReceipt(
                status="rejected",
                target_kind="memory",
                target_key=identity,
                reason=str(exc),
            )
        return await self._records.erase_memory(
            identity,
            context,
            actor=f"run:{run_id}",
            reason=reason,
        )

    async def administration_erase(self, identity: str) -> MemoryEraseReceipt:
        """Erase one item under explicit administrator authority."""
        return await self._records.erase_memory(
            identity,
            None,
            actor="admin",
            reason="admin_moderation",
            admin=True,
        )

    @property
    def maintenance(self) -> MemoryMaintenance:
        """Return the mechanical source-invalidation worker owned by memory."""
        return self._maintenance

    async def administration_list(
        self, *, after: str | None = None, limit: int = 50
    ) -> MemoryPage:
        """Read one bounded operator page of present memory items."""
        return await self._records.administration_list(after=after, limit=limit)
