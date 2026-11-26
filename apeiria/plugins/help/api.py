"""Expose bounded, context-filtered information from loaded native plugins."""

from typing import Literal

import nonebot
from nonebot.adapters import Bot
from nonebot.plugin import Plugin as NativePlugin
from pydantic import BaseModel, ConfigDict, Field

from apeiria.access import Context as AccessContext
from apeiria.messaging import Channel, Message
from apeiria.platforms import PlatformIdentity
from apeiria.superusers.service import Superusers

from .config import Config
from .discover import details, discover
from .menu import _visible as native_visible
from .menu import policy
from .overrides import Plugin as MenuOverride
from .overrides import current
from .presentation import Item, item

MAX_QUERY_LENGTH = 128
MAX_OFFSET = 10_000
MAX_PAGE_SIZE = 50
MAX_MODULE_LENGTH = 512
INVALID_QUERY = "插件查询范围无效"
INVALID_MODULE = "插件模块标识无效"
BOT_DISCONNECTED = "当前 Bot 已断开，无法确定插件适用范围"


class PluginInfoError(ValueError):
    """Report why native plugin information cannot be read in this context."""


class _Value(BaseModel):
    """Keep help query values immutable and independent from execution owners."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class PluginMetadataInfo(_Value):
    """Preserve author-provided metadata separately from menu presentation."""

    name: str = Field(max_length=256)
    description: str = Field(max_length=4096)
    usage: str = Field(max_length=8192)
    homepage: str | None = Field(default=None, max_length=2048)
    type: str | None = Field(default=None, max_length=128)
    supported_adapters: tuple[str, ...] | None = Field(default=None, max_length=64)


class PluginMenuInfo(_Value):
    """Report help-menu presentation, marking administrator overrides explicitly."""

    name: str = Field(max_length=256)
    description: str = Field(max_length=4096)
    group: str | None = Field(default=None, max_length=128)
    entries: tuple[str, ...] = Field(max_length=128)
    customized: bool
    name_source: Literal["metadata", "custom_override"]
    description_source: Literal["metadata", "custom_override"]


class PluginSummary(_Value):
    """Return the bounded user-visible identity and entry points for one plugin."""

    id: str = Field(max_length=512)
    module: str = Field(max_length=512)
    metadata_name: str = Field(max_length=256)
    name: str = Field(max_length=256)
    description: str = Field(max_length=4096)
    entries: tuple[str, ...] = Field(max_length=128)
    customized: bool


class PluginPage(_Value):
    """Return one deterministic page from the currently visible plugin set."""

    items: tuple[PluginSummary, ...] = Field(max_length=50)
    query: str = Field(max_length=128)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)
    next_offset: int | None = Field(default=None, ge=0)


class PluginDetails(_Value):
    """Separate native metadata, menu overrides, and registered command help."""

    id: str = Field(max_length=512)
    module: str = Field(max_length=512)
    metadata: PluginMetadataInfo | None
    menu: PluginMenuInfo
    commands: tuple[str, ...] = Field(max_length=128)
    menu_replaced: bool


class PluginDirectory:
    """Read loaded plugin details using the same visibility rules as native help."""

    def __init__(self, superusers: Superusers) -> None:
        """Bind the shared authority used to identify privileged requesters."""
        self._superusers = superusers

    async def list(
        self,
        channel: Channel,
        requester: Message,
        *,
        query: str = "",
        offset: int = 0,
        limit: int = 20,
    ) -> PluginPage:
        """Search the eligible loaded plugin set and return one bounded page.

        Args:
            channel: Current Messaging channel, captured before model execution.
            requester: A persisted human input resolved by the caller.
            query: Optional case-insensitive name, module, or description search.
            offset: Number of matching entries to skip.
            limit: Maximum number of entries, from 1 through 50.

        Returns:
            A stable page containing only plugins visible in this channel.
        """
        query = query.strip()
        if (
            len(query) > MAX_QUERY_LENGTH
            or not 0 <= offset <= MAX_OFFSET
            or not 1 <= limit <= MAX_PAGE_SIZE
        ):
            raise PluginInfoError(INVALID_QUERY)
        _, _, values = await self._entries(channel, requester)
        normalized = query.casefold()
        matches = [
            (plugin, value)
            for plugin, value, _ in values
            if not normalized
            or normalized
            in " ".join(
                (
                    plugin.id_,
                    plugin.module_name,
                    value.name,
                    value.description,
                    *(
                        (plugin.metadata.name, plugin.metadata.description)
                        if plugin.metadata
                        else ("", "")
                    ),
                )
            ).casefold()
        ]
        page = matches[offset : offset + limit]
        items = tuple(self._summary(plugin, value) for plugin, value in page)
        end = offset + len(items)
        return PluginPage(
            items=items,
            query=query,
            offset=offset,
            total=len(matches),
            next_offset=end if end < len(matches) else None,
        )

    async def get(
        self, channel: Channel, requester: Message, module: str
    ) -> PluginDetails | None:
        """Return details by exact loaded module name or plugin identity.

        Args:
            channel: Current Messaging channel, captured before model execution.
            requester: A persisted human input resolved by the caller.
            module: Exact module name or native plugin identity from the directory.

        Returns:
            Visible plugin details, or ``None`` when no exact visible entry exists.
        """
        if not module or len(module) > MAX_MODULE_LENGTH:
            raise PluginInfoError(INVALID_MODULE)
        _, owner, values = await self._entries(channel, requester)
        for plugin, value, override in values:
            if module not in {plugin.module_name, plugin.id_}:
                continue
            metadata = plugin.metadata
            metadata_info = (
                PluginMetadataInfo(
                    name=metadata.name[:256],
                    description=metadata.description[:4096],
                    usage=metadata.usage[:8192],
                    homepage=metadata.homepage[:2048] if metadata.homepage else None,
                    type=metadata.type[:128] if metadata.type else None,
                    supported_adapters=(
                        tuple(sorted(metadata.supported_adapters)[:64])
                        if metadata.supported_adapters is not None
                        else None
                    ),
                )
                if metadata
                else None
            )
            excluded = (
                {key for key, entry in override.entries.items() if entry.hidden}
                if override
                else None
            )
            commands = tuple(
                details(
                    plugin.id_,
                    owner=owner,
                    hidden=False,
                    excluded=excluded,
                )
            )
            return PluginDetails(
                id=plugin.id_,
                module=plugin.module_name,
                metadata=metadata_info,
                menu=self._menu(value, override),
                commands=tuple(command[:8192] for command in commands[:128]),
                menu_replaced=bool(override and override.replace),
            )
        return None

    async def _entries(
        self, channel: Channel, requester: Message
    ) -> tuple[Bot, bool, tuple[tuple[NativePlugin, Item, MenuOverride | None], ...]]:
        """Resolve current bot, actor and policy once for one directory operation."""
        self._validate_requester(channel, requester)
        bot = nonebot.get_bots().get(channel.bot)
        if bot is None:
            raise PluginInfoError(BOT_DISCONNECTED)
        owner = self._superusers.allows(
            PlatformIdentity(channel.platform, requester.sender)
        )
        context = AccessContext(
            platform=channel.platform,
            bot=channel.bot,
            kind=channel.kind,
            parent=channel.parent,
            channel=channel.target,
            user=requester.sender,
        )
        snapshot = await policy()
        options = nonebot.get_plugin_config(Config).help
        overlay = current()
        discovered = discover(owner=owner, hidden=False)
        values: list[tuple[NativePlugin, Item, MenuOverride | None]] = []
        for plugin in nonebot.get_loaded_plugins():
            override = overlay.plugins.get(plugin.module_name)
            triggers = discovered.get(plugin.id_, [])
            if override and override.hidden:
                continue
            if not plugin.metadata and not triggers:
                continue
            if (
                snapshot
                and snapshot.applies(plugin.module_name)
                and not snapshot.decide(plugin.module_name, context).allowed
            ):
                continue
            if not native_visible(plugin, bot, owner=owner, hidden=set(options.hidden)):
                continue
            values.append((plugin, item(plugin, triggers, override), override))
        values.sort(
            key=lambda value: (
                value[1].group or "",
                value[1].order,
                value[1].name.casefold(),
                value[0].module_name,
            )
        )
        return bot, owner, tuple(values)

    @staticmethod
    def _validate_requester(channel: Channel, requester: Message) -> None:
        """Require the exact current inbound human source without model identity."""
        if (
            requester.channel_id != channel.id
            or requester.channel.platform != channel.platform
            or requester.channel.bot != channel.bot
            or requester.channel.kind != channel.kind
            or requester.channel.target != channel.target
            or requester.channel.parent != channel.parent
            or requester.direction != "in"
            or requester.sender_kind != "user"
            or requester.origin.kind not in {"human", "unknown"}
        ):
            raise PluginInfoError("插件信息只能依据当前会话中的用户消息读取")

    @staticmethod
    def _summary(plugin: NativePlugin, value: Item) -> PluginSummary:
        """Convert a native plugin and effective menu entry into detached values."""
        return PluginSummary(
            id=plugin.id_,
            module=plugin.module_name,
            metadata_name=(
                plugin.metadata.name[:256] if plugin.metadata else plugin.module_name
            ),
            name=value.name[:256],
            description=value.description[:4096],
            entries=tuple(entry[:1024] for entry in value.entries[:32]),
            customized=value.custom,
        )

    @staticmethod
    def _menu(value: Item, override: MenuOverride | None) -> PluginMenuInfo:
        """Mark the source of custom names and descriptions for the agent."""
        return PluginMenuInfo(
            name=value.name[:256],
            description=value.description[:4096],
            group=value.group[:128] if value.group else None,
            entries=tuple(entry[:1024] for entry in value.entries[:128]),
            customized=value.custom,
            name_source=(
                "custom_override"
                if override and override.name is not None
                else "metadata"
            ),
            description_source=(
                "custom_override"
                if override and override.description is not None
                else "metadata"
            ),
        )
