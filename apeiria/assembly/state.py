"""Describe the assembled application graph exactly once."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from apeiria.access.service import Access
    from apeiria.config import Config
    from apeiria.credentials import Credentials
    from apeiria.db import Database
    from apeiria.db.backups import AutomaticBackups
    from apeiria.development import Watcher
    from apeiria.extensions.install.mutations import Mutations
    from apeiria.extensions.inventory.catalog import Catalog
    from apeiria.extensions.runtime.jobs import Jobs
    from apeiria.harness.ports import AgentInspection
    from apeiria.harness.runtime.service import Harness
    from apeiria.harness.tasks.agent import AgentTasks
    from apeiria.logs import AccessLog, Logs
    from apeiria.memory.service import Memories
    from apeiria.messaging.attachments.store import Attachments
    from apeiria.messaging.messages import Messages
    from apeiria.messaging.sender.service import Sender
    from apeiria.models.catalog.service import ModelCatalog
    from apeiria.models.service import Models
    from apeiria.reminders.types import ReminderService
    from apeiria.restart import Restart
    from apeiria.retrieval.index import Retrieval
    from apeiria.settings_save import ModelSettingsSaves
    from apeiria.superusers.claims import Claims
    from apeiria.superusers.service import Superusers
    from apeiria.updates.execution.control import ControlServer
    from apeiria.updates.records.gate import UpdateGate
    from apeiria.updates.service import Engine
    from apeiria.web.auth import Auth
    from apeiria.web.settings import WebSettingsSaves
    from apeiria.webchat import Chat
    from apeiria.webtools.service import WebTools


@dataclass(slots=True)
class AppState:
    """Expose the assembled owners through one process-owned value."""

    root: Path
    config_revision: str
    applied_config: Config
    database: Database
    logs: Logs
    access_log: AccessLog
    backups: AutomaticBackups
    catalog: Catalog
    credentials: Credentials
    models: Models
    model_catalog: ModelCatalog
    settings_saves: ModelSettingsSaves
    access: Access
    messages: Messages
    sender: Sender
    attachments: Attachments
    chat: Chat
    reminders: ReminderService
    agent_tasks: AgentTasks
    harness: Harness
    inspection: AgentInspection
    auth: Auth
    jobs: Jobs
    mutations: Mutations
    extension_revision: str | None
    engine: Engine
    control: ControlServer
    webtools_saves: WebSettingsSaves
    superusers: Superusers
    claims: Claims
    restart: Restart
    retrieval: Retrieval | None = None
    memories: Memories | None = None
    webtools: WebTools | None = None
    watcher: Watcher | None = None
    update_gate: UpdateGate | None = None
