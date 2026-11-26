"""Resolve assembled owners for management routes through explicit dependencies."""

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import Depends, HTTPException, Request

from apeiria.access.service import Access
from apeiria.config import Config
from apeiria.credentials import Credentials
from apeiria.db import Database
from apeiria.extensions.install.mutations import Mutations
from apeiria.extensions.inventory.catalog import Catalog
from apeiria.extensions.runtime.jobs import Jobs
from apeiria.extensions.service import Extensions
from apeiria.harness import AgentInspection, AgentSurface
from apeiria.logs import Logs
from apeiria.memory.service import Memories
from apeiria.messaging import AttachmentStore, MessageService
from apeiria.messaging.sender import Sender
from apeiria.models.catalog.service import ModelCatalog
from apeiria.models.ports import ModelAdministration
from apeiria.restart import Restart
from apeiria.retrieval.index import Retrieval
from apeiria.settings_save import ModelSettingsWriter
from apeiria.superusers.claims import Claims
from apeiria.superusers.service import Superusers
from apeiria.updates.service import Engine
from apeiria.web.auth import Auth
from apeiria.web.settings import WebSettingsWriter
from apeiria.webchat.ports import ChatService
from apeiria.webtools.ports import WebToolsService

if TYPE_CHECKING:
    from apeiria.assembly.state import AppState


def runtime(request: Request) -> AppState:
    """Return the one graph installed by ``assemble`` for this ASGI application."""
    value = getattr(request.app.state, "runtime", None)
    if value is None:
        message = "管理应用尚未安装 Apeiria 运行时"
        raise RuntimeError(message)
    return cast("AppState", value)


def root(request: Request) -> Path:
    """Return the instance root bound to this application."""
    return runtime(request).root


def config_revision(request: Request) -> str:
    """Return the configuration revision observed at application assembly."""
    return runtime(request).config_revision


def applied_config(request: Request) -> Config:
    """Return the configuration snapshot applied by the running process."""
    return runtime(request).applied_config


def database(request: Request) -> Database:
    """Return the process-owned database."""
    return runtime(request).database


def logs(request: Request) -> Logs:
    """Return the process-owned log reader."""
    return runtime(request).logs


def catalog(request: Request) -> Catalog:
    """Return the extension catalog owner."""
    return runtime(request).catalog


def credentials(request: Request) -> Credentials:
    """Return the process-owned credential store."""
    return runtime(request).credentials


def models(request: Request) -> ModelAdministration:
    """Return the always-assembled model service."""
    return runtime(request).models


def model_catalog(request: Request) -> ModelCatalog:
    """Return the model catalog owner."""
    return runtime(request).model_catalog


def settings_saves(request: Request) -> ModelSettingsWriter:
    """Return the ordered model settings writer."""
    return runtime(request).settings_saves


def access(request: Request) -> Access:
    """Return the message access policy owner."""
    return runtime(request).access


def messages(request: Request) -> MessageService:
    """Return the native message fact owner."""
    return runtime(request).messages


def sender(request: Request) -> Sender:
    """Return the one-shot native outbound owner."""
    return runtime(request).sender


def attachments(request: Request) -> AttachmentStore:
    """Return the native attachment owner."""
    return runtime(request).attachments


def chat(request: Request) -> ChatService:
    """Return the WebChat conversation owner."""
    return runtime(request).chat


def harness(request: Request) -> AgentSurface:
    """Return the process-owned agent control plane, enabled or not."""
    return runtime(request).harness


def inspection(request: Request) -> AgentInspection:
    """Return the process-owned execution read plane."""
    return runtime(request).inspection


def auth(request: Request) -> Auth:
    """Return the administrator session owner."""
    return runtime(request).auth


def jobs(request: Request) -> Jobs:
    """Return the transient extension job owner."""
    return runtime(request).jobs


def mutations(request: Request) -> Mutations:
    """Return the extension mutation gate."""
    return runtime(request).mutations


def extensions(request: Request) -> Extensions:
    """Return the extension management boundary sharing the assembled writer gate."""
    state = runtime(request)
    return Extensions(state.root, mutations=state.mutations)


def extension_revision(request: Request) -> str | None:
    """Return the extension project revision observed at assembly."""
    return runtime(request).extension_revision


def update_engine(request: Request) -> Engine:
    """Return the Git update engine used by the Web and CLI entries."""
    return runtime(request).engine


def webtools_saves(request: Request) -> WebSettingsWriter:
    """Return the ordered web settings writer."""
    return runtime(request).webtools_saves


def superusers(request: Request) -> Superusers:
    """Return the applied superuser identities."""
    return runtime(request).superusers


def claims(request: Request) -> Claims:
    """Return the claim-token owner."""
    return runtime(request).claims


def restart(request: Request) -> Restart:
    """Return the process restart owner."""
    return runtime(request).restart


def retrieval(request: Request) -> Retrieval:
    """Return the enabled retrieval capability or reject the request."""
    value = runtime(request).retrieval
    if value is None:
        raise HTTPException(503, "当前应用未启用 Agent 检索")
    return value


def memories(request: Request) -> Memories:
    """Return the enabled memory capability or reject the request."""
    value = runtime(request).memories
    if value is None:
        raise HTTPException(503, "当前应用未启用记忆管理")
    return value


def webtools(request: Request) -> WebToolsService:
    """Return the enabled web capability or require a restart after saving."""
    value = runtime(request).webtools
    if value is None:
        raise HTTPException(409, "网页能力尚未在当前进程启用，请保存设置并重启后测试")
    return value


RootDep = Annotated[Path, Depends(root)]
ConfigRevisionDep = Annotated[str, Depends(config_revision)]
AppliedConfigDep = Annotated[Config, Depends(applied_config)]
DatabaseDep = Annotated[Database, Depends(database)]
LogsDep = Annotated[Logs, Depends(logs)]
CatalogDep = Annotated[Catalog, Depends(catalog)]
CredentialsDep = Annotated[Credentials, Depends(credentials)]
ModelsDep = Annotated[ModelAdministration, Depends(models)]
ModelCatalogDep = Annotated[ModelCatalog, Depends(model_catalog)]
SettingsSavesDep = Annotated[ModelSettingsWriter, Depends(settings_saves)]
AccessDep = Annotated[Access, Depends(access)]
MessagesDep = Annotated[MessageService, Depends(messages)]
SenderDep = Annotated[Sender, Depends(sender)]
AttachmentsDep = Annotated[AttachmentStore, Depends(attachments)]
ChatDep = Annotated[ChatService, Depends(chat)]
HarnessDep = Annotated[AgentSurface, Depends(harness)]
InspectionDep = Annotated[AgentInspection, Depends(inspection)]
AuthDep = Annotated[Auth, Depends(auth)]
JobsDep = Annotated[Jobs, Depends(jobs)]
ExtensionsDep = Annotated[Extensions, Depends(extensions)]
ExtensionRevisionDep = Annotated[str | None, Depends(extension_revision)]
UpdateEngineDep = Annotated[Engine, Depends(update_engine)]
WebSettingsSavesDep = Annotated[WebSettingsWriter, Depends(webtools_saves)]
SuperusersDep = Annotated[Superusers, Depends(superusers)]
ClaimsDep = Annotated[Claims, Depends(claims)]
RestartDep = Annotated[Restart, Depends(restart)]
RetrievalDep = Annotated[Retrieval, Depends(retrieval)]
MemoriesDep = Annotated[Memories, Depends(memories)]
WebToolsDep = Annotated[WebToolsService, Depends(webtools)]
