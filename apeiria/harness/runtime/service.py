"""Own channel workers under the application's native lifecycle."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import Context
from typing import TYPE_CHECKING, Literal

from apeiria.failure import report_failure
from apeiria.harness.attention.service import Attention
from apeiria.harness.personas.service import Personas
from apeiria.harness.ports import AgentSurface
from apeiria.harness.runtime import channels
from apeiria.harness.runtime.channels import ChannelWorkers
from apeiria.harness.runtime.owners import Runtime
from apeiria.harness.types import (
    AttentionConfiguration,
    AttentionOverride,
    AttentionPolicy,
    HarnessError,
    Input,
    InputCue,
    InteractionInput,
    Persona,
    PersonaDraft,
    PersonaSelection,
    PersonaState,
    Settings,
    _ContextSourcesChangedError,
)
from apeiria.messaging import InteractionRef, MessageRef

if TYPE_CHECKING:
    from apeiria.harness.tasks.agent import AgentTasks, AgentTaskView


class Harness(AgentSurface):
    """Schedule committed pending inputs with one finite worker per active channel."""

    def __init__(
        self,
        runtime: Runtime,
        *,
        channels: ChannelWorkers | None = None,
    ) -> None:
        """Capture assembled owners and admission without opening resources."""
        self.runtime = runtime
        self.channels = channels or ChannelWorkers()
        self._starting: asyncio.Task[None] | None = None
        self._task_scheduler: asyncio.Task[None] | None = None
        self._closing = False

    @property
    def closing(self) -> bool:
        """Report whether shutdown has begun and admission is refused."""
        return self._closing

    def attention_defaults(self) -> AttentionPolicy:
        """Read the process-wide defaults used for the next reservation."""
        return self.runtime.settings.attention

    @property
    def settings(self) -> Settings:
        """Return the exact settings captured by this running Harness instance."""
        return self.runtime.settings

    def _persona_owner(self) -> Personas:
        """Require the bound definition owner without exposing it to consumers."""
        if self.runtime.personas is None:
            reason = "当前 Harness 未绑定人格库"
            raise HarnessError(reason)
        return self.runtime.personas

    def _attention_owner(self) -> Attention:
        """Require the bound attention owner without exposing it to consumers."""
        if self.runtime.attention is None:
            reason = "当前 Harness 未组装会话参与设置"
            raise HarnessError(reason)
        return self.runtime.attention

    def _task_owner(self) -> AgentTasks:
        """Require the bound scheduled-task owner without exposing it to consumers."""
        if self.runtime.agent_tasks is None:
            reason = "当前 Harness 未绑定定时任务调度"
            raise HarnessError(reason)
        return self.runtime.agent_tasks

    async def list_personas(
        self, *, after: str = "", limit: int = 100
    ) -> tuple[Persona, ...]:
        """Page persona definitions by stable identity."""
        return await self._persona_owner().list(after=after, limit=limit)

    async def get_persona(self, identity: str) -> Persona | None:
        """Read one exact persona identity without falling back to another."""
        return await self._persona_owner().get(identity)

    async def resolve_persona(self, selector: str) -> Persona:
        """Resolve an exact identity, then an unambiguous exact title."""
        return await self._persona_owner().resolve(selector)

    async def create_persona(
        self, draft: PersonaDraft, *, operation_id: str | None = None
    ) -> Persona:
        """Create or reconcile one persona submission under a stable operation key."""
        return await self._persona_owner().create(draft, operation_id=operation_id)

    async def edit_persona(
        self, identity: str, draft: PersonaDraft, *, expected_revision: int
    ) -> Persona:
        """Save a persona definition without changing its identity or default."""
        return await self._persona_owner().edit(
            identity, draft, expected_revision=expected_revision
        )

    async def set_default_persona(
        self, identity: str, *, expected_revision: int
    ) -> PersonaSelection:
        """Change the global persona selection at the captured revision."""
        return await self._persona_owner().set_default(
            identity, expected_revision=expected_revision
        )

    async def default_persona(self) -> PersonaSelection:
        """Read the current global persona selection and its revision."""
        return await self._persona_owner().default_selection()

    async def persona_operation(self, operation_id: str) -> Persona | None:
        """Resolve one persona create result by its exact idempotency key."""
        return await self._persona_owner().get_operation(operation_id)

    async def attention_configuration(self, channel_id: int) -> AttentionConfiguration:
        """Read one channel's stored attention overrides and revision."""
        return await self._attention_owner().settings.get(channel_id)

    async def configure_attention(
        self,
        channel_id: int,
        overrides: AttentionOverride,
        *,
        expected_revision: int,
    ) -> AttentionConfiguration:
        """Replace both nullable attention choices at the revision read."""
        return await self._attention_owner().settings.set(
            channel_id, overrides, expected_revision=expected_revision
        )

    async def create_task(
        self, source: MessageRef, due_at_ms: int, instruction: str
    ) -> AgentTaskView:
        """Create one authorized scheduled task for the human source."""
        return await self._task_owner().create(source, due_at_ms, instruction)

    async def list_tasks(
        self, channel_id: int, creator: str
    ) -> tuple[AgentTaskView, ...]:
        """Read only the invoking creator's pending tasks."""
        return await self._task_owner().list(channel_id, creator)

    async def cancel_task(self, identity: str, channel_id: int, creator: str) -> bool:
        """Cancel one task owned by the invoking creator."""
        return await self._task_owner().cancel(identity, channel_id, creator)

    @property
    def enabled(self) -> bool:
        """Report the admission captured when this process assembled Harness."""
        return self.runtime.settings.enabled and not self._closing

    async def start(self) -> None:
        """Recover once before admission; disabled instances perform no I/O."""
        if not self.enabled:
            return
        if self._starting is None:
            self._starting = asyncio.create_task(self._recover(), context=Context())
        await asyncio.shield(self._starting)

    async def _recover(self) -> None:
        """Interrupt claimed old runs and resume only still-unclaimed durable input."""
        await self.runtime.runs.recover(compact=False)
        await self.runtime.runner.background_tasks.recover()
        await self.runtime.runs.compact_events()
        if self.runtime.agent_tasks is not None:
            await self.runtime.agent_tasks.recover(self.runtime.runs.get)
            self._task_scheduler = asyncio.create_task(
                self._schedule_tasks(), name="apeiria-agent-task-scheduler"
            )
        if self.runtime.contexts is not None:
            await self.runtime.contexts.synchronize_mode(
                self.runtime.settings.context_mode
            )
        after = 0
        while not self._closing:
            channels = await self.runtime.runs.pending_channels(after=after)
            if not channels:
                break
            for channel_id in channels:
                self._wake(channel_id)
            after = channels[-1]
        if self.runtime.memory_maintenance is not None and not self._closing:
            self.runtime.memory_maintenance.start()

    async def _schedule_tasks(self) -> None:
        """Wake native workers from durable due rows without owning task state."""
        assert self.runtime.agent_tasks is not None
        failures = 0
        while not self._closing:
            try:
                for channel_id in await self.runtime.agent_tasks.due_channels():
                    self._wake(channel_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - retain native scheduler lifecycle.
                failures += 1
                report_failure("Agent task scheduler", failures, exc)
            else:
                failures = 0
            await asyncio.sleep(0.5)

    async def submit(
        self,
        reference: MessageRef,
        *,
        cue: InputCue = "direct",
        prefixes: tuple[str, ...] = (),
    ) -> Input:
        """Commit admission before waking a worker; queues do not replace facts."""
        self._check()
        if cue != "direct" and (
            self.runtime.attention is None
            or (
                self.runtime.settings.judgment_enabled
                and self.runtime.participation is None
            )
        ):
            reason = "当前 Harness 未组装参与判断入口"
            raise HarnessError(reason)
        await self.start()
        self._check()
        value = await self.runtime.runs.admit(reference, cue=cue, prefixes=prefixes)
        if value.status == "pending":
            self._wake(reference.channel_id)
        return value

    async def submit_interaction(self, reference: InteractionRef) -> InteractionInput:
        """Admit one persisted Bot-directed interaction as a non-message trigger."""
        self._check()
        if self.runtime.attention is None or (
            self.runtime.settings.judgment_enabled
            and self.runtime.participation is None
        ):
            reason = "当前 Harness 未组装互动参与入口"
            raise HarnessError(reason)
        await self.start()
        self._check()
        value = await self.runtime.runs.admit_interaction(reference)
        if value.status == "pending":
            self._wake(reference.channel_id)
        return value

    def wake_task_channel(self, channel_id: int) -> None:
        """Wake the worker after a task change without making a queue authoritative."""
        self._check()
        if self.runtime.agent_tasks is None or channel_id < 1:
            raise HarnessError("当前 Harness 未绑定定时任务调度")  # noqa: TRY003
        self._wake(channel_id)

    def _check(self) -> None:
        """Reject disabled or closing admission without opening model resources."""
        if not self.enabled:
            reason = "Harness 未启用或正在关闭"
            raise HarnessError(reason)

    def _wake(self, channel_id: int) -> None:
        """Use an event only as a hint to inspect committed pending input."""
        channels.wake(self, channel_id)

    @asynccontextmanager
    async def _control(self, channel_id: int) -> AsyncGenerator[None]:
        """Serialize channel control and pause dispatch until the body settles."""
        async with self.channels.control(
            channel_id, enabled=lambda: self.enabled, wake=self._wake
        ):
            yield

    async def persona_state(self, channel_id: int) -> PersonaState:
        """Return this channel's explicit persona or its current global default."""
        if self.runtime.personas is None:
            reason = "当前 Harness 未绑定人格库"
            raise HarnessError(reason)
        snapshot = (
            await self.runtime.contexts.get(channel_id)
            if self.runtime.contexts
            else None
        )
        if snapshot is not None and snapshot.persona_id is not None:
            persona = await self.runtime.personas.get(snapshot.persona_id)
            if persona is None:
                raise HarnessError("当前会话绑定的人格不存在")
            return PersonaState(persona=persona, follows_default=False)
        return PersonaState(
            persona=(await self.runtime.personas.default_selection()).persona,
            follows_default=True,
        )

    async def choose_persona(
        self, boundary: MessageRef, persona_id: str | None
    ) -> bool:
        """Bind one persona to the current channel or restore default following."""
        return await self._change_context(
            boundary, reason="persona", persona_id=persona_id
        )

    async def reset_context(self, boundary: MessageRef) -> bool:
        """Clear active session context while retaining its persona and messages."""
        return await self._change_context(
            boundary, reason="reset", persona_id=None, preserve_persona=True
        )

    async def compact_context(
        self, boundary: MessageRef
    ) -> Literal["summarized", "preserved", "not_needed"]:
        """Wait for channel work, then compact the latest unchanged session context."""
        self._check()
        if self.runtime.contexts is None or self.runtime.settings.model is None:
            reason = "当前 Harness 未组装会话压缩"
            raise HarnessError(reason)
        await self.start()
        requested = await self.runtime.contexts.get(boundary.channel_id)
        if requested.mode != "session":
            return "not_needed"
        async with self._control(boundary.channel_id):
            current = await self.runtime.contexts.get(boundary.channel_id)
            if current.generation != requested.generation:
                return "not_needed"
            await channels.settle_channel(
                self,
                boundary.channel_id,
                cancel_worker=False,
                active_error="会话执行未能安全收束，暂不能压缩",
            )
            snapshot = await self.runtime.contexts.get(boundary.channel_id)
            if (
                snapshot.mode != "session"
                or snapshot.generation != requested.generation
            ):
                return "not_needed"
            checked = await self.runtime.contexts.boundary(boundary)
            prepared = await self.runtime.contexts.prepare(snapshot, (checked,))
            turn, request, result = await self.runtime.runner.compact_context(
                prepared,
                checked,
                self.runtime.settings.model,
                limit_seconds=self.runtime.settings.timeout,
            )
            try:
                await self.runtime.runs.compact_context(
                    prepared, checked, turn, request=request, result=result
                )
            except _ContextSourcesChangedError:
                prepared = await self.runtime.contexts.prepare(snapshot, (checked,))
                turn, _, _ = await self.runtime.runner.compact_context(
                    prepared,
                    checked,
                    self.runtime.settings.model,
                    limit_seconds=self.runtime.settings.timeout,
                    summarize=False,
                )
                await self.runtime.runs.compact_context(prepared, checked, turn)
                return "preserved"
            return "summarized" if result is not None else "preserved"

    async def stop(self, boundary: MessageRef) -> bool:
        """Cancel current channel work and persist a cutoff for its pending inputs."""
        if self._closing:
            reason = "Harness 正在关闭"
            raise HarnessError(reason)
        async with self._control(boundary.channel_id):
            had_work = await channels.settle_channel(
                self,
                boundary.channel_id,
                cancel_worker=True,
                active_error="AI 执行未能安全收束，请核对当前状态后重试",
            )
            discarded = await self.runtime.runs.stop(boundary)
            return had_work or discarded > 0

    async def _change_context(
        self,
        boundary: MessageRef,
        *,
        reason: Literal["reset", "persona"],
        persona_id: str | None,
        preserve_persona: bool = False,
    ) -> bool:
        """Quiesce one channel before atomically publishing a new context generation."""
        if self.runtime.personas is None or self.runtime.contexts is None:
            message = "当前 Harness 未绑定会话上下文或人格库"
            raise HarnessError(message)
        if (
            reason == "persona"
            and persona_id is not None
            and await self.runtime.personas.get(persona_id) is None
        ):
            message = "未找到人格，请检查名称或 ID"
            raise HarnessError(message)
        async with self._control(boundary.channel_id):
            snapshot = await self.runtime.contexts.get(boundary.channel_id)
            if reason == "reset" and snapshot.mode != "session":
                return False
            if reason == "persona" and snapshot.persona_id == persona_id:
                return False
            await channels.settle_channel(
                self,
                boundary.channel_id,
                cancel_worker=True,
                active_error="会话执行未能安全收束，暂不能更改上下文",
            )
            snapshot = await self.runtime.contexts.get(boundary.channel_id)
            target = snapshot.persona_id if preserve_persona else persona_id
            checked_boundary = await self.runtime.contexts.boundary(boundary)
            await self.runtime.runs.change_context(
                snapshot,
                checked_boundary,
                reason=reason,
                persona_id=target,
            )
            return True

    async def close(self) -> None:
        """Stop admission, drain active runs and cancel overdue work before storage."""
        if self.channels.owns_current():
            reason = "请在执行工具之外关闭 Harness"
            raise HarnessError(reason)
        self._closing = True
        if self._task_scheduler is not None:
            self._task_scheduler.cancel()
            await asyncio.gather(self._task_scheduler, return_exceptions=True)
            self._task_scheduler = None
        if self._starting is not None:
            await asyncio.gather(self._starting, return_exceptions=True)
        if self.runtime.memory_maintenance is not None:
            await self.runtime.memory_maintenance.close(
                self.runtime.settings.shutdown_timeout
            )
        tasks = self.channels.running()
        if tasks:
            _, pending = await asyncio.wait(
                tasks, timeout=self.runtime.settings.shutdown_timeout
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.runtime.runner is not None:
            await self.runtime.runner.background_tasks.close()
