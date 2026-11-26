"""Build and install the native application graph from explicit owner clusters."""

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import nonebot
from fastapi import FastAPI
from nonebot.drivers import ASGIMixin

from apeiria.access.hooks import install as install_access_hooks
from apeiria.access.service import Access
from apeiria.agent_tools import (
    conversation,
    history,
    memory,
    results,
    tasks,
    web,
)
from apeiria.assembly.state import AppState
from apeiria.config import ConfigError, Snapshot
from apeiria.credentials import Credentials
from apeiria.db import Database
from apeiria.db.backups import AutomaticBackups
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.inventory.catalog import Catalog
from apeiria.extensions.runtime.jobs import Jobs
from apeiria.harness.accessors import bind as bind_harness
from apeiria.harness.accessors import unbind as unbind_harness
from apeiria.harness.attention.judgments import JudgmentRecords
from apeiria.harness.attention.participation import Participation
from apeiria.harness.attention.service import Attention
from apeiria.harness.context.contexts import Contexts
from apeiria.harness.context.warm import WarmSessions
from apeiria.harness.execution.review import AutomaticReview
from apeiria.harness.execution.runner import Runner
from apeiria.harness.facts.actions import ActionFacts
from apeiria.harness.facts.appender import append_fact
from apeiria.harness.facts.content import ContentReads
from apeiria.harness.facts.eventlog import Events
from apeiria.harness.facts.inspection import RunInspection
from apeiria.harness.facts.materials import Materials
from apeiria.harness.facts.runs import Runs
from apeiria.harness.facts.steps import StepFacts
from apeiria.harness.facts.tasks import ToolTaskFacts
from apeiria.harness.personas.service import Personas
from apeiria.harness.ports import AgentInspection
from apeiria.harness.runtime.owners import Runtime
from apeiria.harness.runtime.service import Harness
from apeiria.harness.tasks.agent import AgentTasks
from apeiria.harness.tools.activation import PluginPolicy, tool_owners
from apeiria.harness.tools.control import register as register_control
from apeiria.harness.tools.definitions import Tools
from apeiria.harness.tools.registry import OwnerRegistry
from apeiria.logs import AccessLog, Logs
from apeiria.memory.service import Memories
from apeiria.messaging import accessors as message_bindings
from apeiria.messaging.attachments.store import Attachments
from apeiria.messaging.messages import Messages
from apeiria.messaging.native.hooks import install as install_message_hooks
from apeiria.messaging.sender import Sender
from apeiria.models import accessors as model_bindings
from apeiria.models.catalog.service import ModelCatalog
from apeiria.models.service import Models
from apeiria.plugins import APP_DEPENDENCIES
from apeiria.reminders import accessors as reminder_bindings
from apeiria.reminders.service import Reminders
from apeiria.retrieval.index import Retrieval
from apeiria.settings_save import ModelSettingsSaves
from apeiria.updates.execution.control import ControlServer
from apeiria.updates.records.gate import UpdateGate
from apeiria.updates.service import Engine
from apeiria.web.app import mount
from apeiria.web.auth import Auth
from apeiria.web.settings import WebSettingsSaves
from apeiria.webchat import Adapter as WebChatAdapter
from apeiria.webtools.service import WebTools

if TYPE_CHECKING:
    from nonebot.drivers import Driver

    from apeiria.development import Watcher
    from apeiria.restart import Restart
    from apeiria.superusers.claims import Claims
    from apeiria.superusers.service import Superusers
    from apeiria.webchat import Chat


@dataclass(slots=True)
class Storage:
    """Own persistent readers, automatic backups and extension metadata."""

    logs: Logs
    access_log: AccessLog
    database: Database
    backups: AutomaticBackups
    catalog: Catalog
    credentials: Credentials


@dataclass(slots=True)
class ModelPlane:
    """Own model calls, catalog data and ordered settings publication."""

    models: Models
    catalog: ModelCatalog
    settings_saves: ModelSettingsSaves


@dataclass(slots=True)
class MessagingPlane:
    """Own message facts, attachments, delivery and the WebChat adapter."""

    access: Access
    messages: Messages
    attachments: Attachments
    sender: Sender
    reminders: Reminders
    chat: Chat


@dataclass(slots=True)
class HarnessPlane:
    """Own admitted AI work and its optional memory, retrieval and web tools."""

    harness: Harness
    inspection: AgentInspection
    agent_tasks: AgentTasks
    retrieval: Retrieval | None
    memories: Memories | None
    webtools: WebTools | None


@dataclass(slots=True)
class ManagementPlane:
    """Own HTTP-facing administration and update resources."""

    jobs: Jobs
    mutations: Mutations
    engine: Engine
    control: ControlServer
    auth: Auth
    webtools_saves: WebSettingsSaves


def assemble(  # noqa: PLR0913 - explicit application assembly inputs.
    root: Path,
    path: Path,
    restart: Restart,
    watcher: Watcher | None,
    *,
    snapshot: Snapshot,
    superusers: Superusers,
    claims: Claims,
    update_gate: UpdateGate | None = None,
    cleanup: ExitStack | None = None,
) -> AppState:
    """Build every native owner once, install lifecycle and mount management routes."""
    driver = nonebot.get_driver()
    if not isinstance(driver, ASGIMixin) or not isinstance(driver.server_app, FastAPI):
        message = "管理界面需要 NoneBot FastAPI Driver，请检查 nonebot.driver"
        raise ConfigError(message)
    app = driver.server_app
    storage = _storage(root, path)
    models = _models(root, snapshot, storage)
    messaging = _messaging(driver, root, snapshot, storage)
    install_access_hooks(messaging.access)
    for module in APP_DEPENDENCIES:
        nonebot.require(module)
    from apeiria.webchat.uninfo import install as install_uninfo

    install_uninfo(messaging.chat)
    harness = _harness(snapshot, storage, models, messaging, superusers)
    models.settings_saves.bind_agent(harness.harness)
    management = _management(
        root,
        path,
        restart,
        storage,
        snapshot.config.apeiria.updates.github_mirrors,
    )
    state = AppState(
        root=root,
        config_revision=snapshot.revision,
        applied_config=snapshot.config,
        database=storage.database,
        logs=storage.logs,
        access_log=storage.access_log,
        backups=storage.backups,
        catalog=storage.catalog,
        credentials=storage.credentials,
        models=models.models,
        model_catalog=models.catalog,
        settings_saves=models.settings_saves,
        access=messaging.access,
        messages=messaging.messages,
        sender=messaging.sender,
        attachments=messaging.attachments,
        chat=messaging.chat,
        reminders=messaging.reminders,
        agent_tasks=harness.agent_tasks,
        harness=harness.harness,
        inspection=harness.inspection,
        auth=management.auth,
        jobs=management.jobs,
        mutations=management.mutations,
        extension_revision=Environment(root).revision(),
        engine=management.engine,
        control=management.control,
        update_gate=update_gate,
        webtools_saves=management.webtools_saves,
        superusers=superusers,
        claims=claims,
        restart=restart,
        retrieval=harness.retrieval,
        memories=harness.memories,
        webtools=harness.webtools,
        watcher=watcher,
    )
    app.state.runtime = state
    try:
        message_bindings.bind(state.messages)
        model_bindings.bind(state.models)
        reminder_bindings.bind(state.reminders)
        bind_harness(state.harness, state.inspection)
        if cleanup is not None:
            cleanup.callback(_drop_bindings)
        _install_lifecycle(app, driver, state)
        mount(app, state)
    except BaseException:
        _drop_bindings()
        raise
    return state


def _storage(root: Path, path: Path) -> Storage:
    """Build file, database and extension metadata owners without opening them."""
    database = Database(path, instance=True)
    return Storage(
        logs=Logs(root),
        access_log=AccessLog(root),
        database=database,
        backups=AutomaticBackups(database.path, root),
        catalog=Catalog(root),
        credentials=Credentials(root / "data/credentials"),
    )


def _models(root: Path, snapshot: Snapshot, storage: Storage) -> ModelPlane:
    """Build the model service, catalog and settings writer."""
    catalog = ModelCatalog(root)
    models = Models(
        snapshot.config.apeiria.models,
        storage.database.gate,
        storage.credentials,
        catalog=catalog,
        embedding_dir=root / "data/models/embeddings",
    )
    return ModelPlane(
        models=models,
        catalog=catalog,
        settings_saves=ModelSettingsSaves(
            root / "data/config.yaml", storage.credentials, models
        ),
    )


def _messaging(
    driver: Driver, root: Path, snapshot: Snapshot, storage: Storage
) -> MessagingPlane:
    """Build message, attachment and delivery owners and register WebChat once."""
    from apeiria.messaging.adapters.platforms.qq.supplement import install as install_qq

    install_qq()
    access = Access(storage.database.gate)
    messages = Messages(storage.database.gate)
    attachments = Attachments(
        storage.database.gate,
        root / "data/attachments",
        references=messages,
        media=messages,
        upload_ttl_days=snapshot.config.apeiria.attachments.upload_ttl_days,
        cache_ttl_days=snapshot.config.apeiria.attachments.cache_ttl_days,
    )
    sender = Sender(
        messages,
        allow_mention_all=snapshot.config.apeiria.harness.allow_mention_all,
        attachments=attachments,
    )
    driver.register_adapter(
        WebChatAdapter,
        gate=storage.database.gate,
        messages=messages,
        attachments=attachments,
        shutdown_timeout=snapshot.config.apeiria.harness.shutdown_timeout,
        dispatch_timeout=snapshot.config.apeiria.harness.timeout
        + snapshot.config.apeiria.harness.shutdown_timeout,
    )
    adapter = nonebot.get_adapter(WebChatAdapter)
    return MessagingPlane(
        access=access,
        messages=messages,
        attachments=attachments,
        sender=sender,
        reminders=Reminders(
            storage.database.gate,
            messages,
            sender,
            shutdown_timeout=snapshot.config.apeiria.harness.shutdown_timeout,
        ),
        chat=adapter.chat,
    )


def _harness(
    snapshot: Snapshot,
    storage: Storage,
    models: ModelPlane,
    messaging: MessagingPlane,
    superusers: Superusers,
) -> HarnessPlane:
    """Build one Harness graph with only the configured optional capabilities."""
    tools = Tools()
    runs = Runs(storage.database.gate, messaging.messages)
    events = Events(storage.database.gate)
    materials = Materials(storage.database.gate)
    content = ContentReads(storage.database.gate, events, materials)
    steps = StepFacts(storage.database.gate, append_fact)
    facts = ToolTaskFacts(storage.database.gate, append_fact, materials)
    actions = ActionFacts(storage.database.gate, append_fact)
    settings = snapshot.config.apeiria.harness
    retrieval = (
        Retrieval(storage.database.gate, messaging.messages, models=models.models)
        if settings.enabled
        else None
    )
    memories = (
        Memories(
            storage.database.gate,
            messaging.messages,
            models=models.models,
        )
        if settings.enabled
        else None
    )
    webtools = (
        WebTools(snapshot.config.apeiria.webtools, storage.credentials)
        if settings.enabled and snapshot.config.apeiria.webtools.enabled
        else None
    )
    agent_tasks = AgentTasks(storage.database.gate, messaging.messages)
    if settings.enabled:
        registry = OwnerRegistry(tools, "apeiria")
        background_registry = OwnerRegistry(tools, "apeiria.background")
        register_control(tools)
        conversation.register(registry)
        results.register(registry, content)
        if retrieval is not None:
            history.register(registry, retrieval)
        if memories is not None:
            memory.register(registry, memories)
        if webtools is not None:
            web.register(registry, webtools, content)
        tasks.register(registry, background_registry, agent_tasks)
    review_model = settings.review_model or settings.model
    reviewer = (
        AutomaticReview(models.models, review_model)
        if settings.enabled and review_model is not None
        else None
    )
    attention = Attention(storage.database.gate, messaging.messages)
    target_budget = settings.heuristic_target_budget
    warm = WarmSessions(
        tail_token_cap=(
            12_000
            if target_budget is None
            else min(12_000, max(1_024, target_budget // 2))
        )
    )
    contexts = Contexts(
        messaging.messages,
        materials,
        runs=runs,
        retrieval=retrieval,
        memories=memories,
        heuristic_memory=settings.heuristic_memory_enabled,
    )
    participation = Participation(
        models.models,
        messaging.messages,
        JudgmentRecords(storage.database.gate),
        attention=attention,
        contexts=contexts,
        attachments=messaging.attachments,
        warm=warm,
    )
    memory_maintenance = memories.maintenance if memories is not None else None
    harness = Harness(
        Runtime(
            settings,
            runs,
            Runner(
                runs,
                steps=steps,
                tasks=facts,
                actions=actions,
                content=content,
                messages=messaging.messages,
                models=models.models,
                tools=tools,
                sender=messaging.sender,
                reactor=messaging.sender.react,
                poker=messaging.sender.poke,
                policy=PluginPolicy(messaging.access),
                reviewer=reviewer,
                agent_tasks=agent_tasks,
                superusers=superusers,
                allow_mention_all=settings.allow_mention_all,
                watchdog_model=settings.watchdog_model,
                watchdog_interval_steps=settings.watchdog_interval_steps,
                warm=warm,
            ),
            owners=tool_owners,
            personas=Personas(storage.database.gate),
            contexts=contexts,
            tools=tools,
            attention=attention,
            participation=participation,
            memory_maintenance=memory_maintenance,
            agent_tasks=agent_tasks,
        )
    )
    install_message_hooks(
        messaging.messages,
        on_interaction=harness.submit_interaction if settings.enabled else None,
    )
    inspection = RunInspection(runs.observations, content)
    return HarnessPlane(
        harness=harness,
        inspection=inspection,
        agent_tasks=agent_tasks,
        retrieval=retrieval,
        memories=memories,
        webtools=webtools,
    )


def _management(
    root: Path,
    path: Path,
    restart: Restart,
    storage: Storage,
    mirrors: tuple[str, ...],
) -> ManagementPlane:
    """Build update, authentication and web settings owners."""
    jobs = Jobs()
    mutations = Mutations()
    engine = Engine(root, database=path, mirrors=mirrors)
    control = ControlServer(root, engine, restart)
    return ManagementPlane(
        jobs=jobs,
        mutations=mutations,
        engine=engine,
        control=control,
        auth=Auth(storage.database, root / "data/admin.json"),
        webtools_saves=WebSettingsSaves(
            root / "data/config.yaml", root, storage.credentials
        ),
    )


def _drop_bindings() -> None:
    """Drop process accessors after the native driver finished its shutdown."""
    unbind_harness()
    reminder_bindings.unbind()
    model_bindings.unbind()
    message_bindings.unbind()


def _install_lifecycle(app: FastAPI, driver: Driver, state: AppState) -> None:
    """Install one ordered startup and shutdown list around the native lifespan."""
    native_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
        """Release owned resources even if a later native startup hook fails."""
        try:
            async with AsyncExitStack() as resources:
                _register_shutdown(state, resources)
                try:
                    async with native_lifespan(application):
                        try:
                            await state.harness.start()
                            await state.backups.start()
                            if state.update_gate is not None:
                                await state.update_gate.start()
                            yield
                        finally:
                            await resources.aclose()
                finally:
                    _drop_bindings()
        except BaseException as exc:
            state.restart.error = exc
            raise
        else:
            state.restart.closed = True

    app.router.lifespan_context = lifespan
    for start in (
        state.logs.start,
        state.access_log.start,
        state.database.open,
        state.models.start,
        state.settings_saves.start,
        state.attachments.start,
        state.chat.start,
        state.reminders.start,
        state.control.start,
        state.webtools_saves.start,
    ):
        driver.on_startup(start)
    if state.webtools is not None:
        driver.on_startup(state.webtools.start)
    if state.watcher is not None:
        driver.on_startup(state.watcher.start)


def _register_shutdown(state: AppState, resources: AsyncExitStack) -> None:
    """Register owner close callbacks in reverse startup order."""
    resources.callback(state.logs.close)
    resources.callback(state.access_log.close)
    resources.push_async_callback(state.database.close)
    resources.push_async_callback(state.reminders.close)
    resources.push_async_callback(state.model_catalog.close)
    resources.push_async_callback(state.models.close)
    resources.push_async_callback(state.settings_saves.close)
    resources.push_async_callback(state.webtools_saves.close)
    if state.webtools is not None:
        resources.push_async_callback(state.webtools.close)
    resources.push_async_callback(state.catalog.close)
    resources.push_async_callback(state.attachments.close)
    resources.push_async_callback(state.chat.close)
    resources.push_async_callback(state.jobs.close)
    resources.push_async_callback(state.control.close)
    resources.push_async_callback(state.backups.close)
    resources.push_async_callback(state.harness.close)
    if state.update_gate is not None:
        resources.push_async_callback(state.update_gate.close)
    if state.watcher is not None:
        resources.callback(state.watcher.close)
