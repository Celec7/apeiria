"""Verify Help exposes only persisted requester-scoped information to Harness."""

import asyncio
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any, Literal

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import BaseModel

from apeiria.harness.api import NoticeProvider
from apeiria.harness.tools import ToolContext
from apeiria.messaging import Channel, ChannelKey, Message, MessageRef, Origin
from apeiria.superusers.service import Superusers
from tests.support.tool_context import context as tool_context


class Registration:
    """Capture the exact public declarations and handlers supplied by Help."""

    def __init__(self) -> None:
        """Create an empty registration set for one test."""
        self.values: dict[
            str, tuple[type[BaseModel], Any, str, type[BaseModel] | None]
        ] = {}

    def declare[P: BaseModel, T: BaseModel](  # noqa: PLR0913 - public mirror.
        self,
        name: str,
        *,
        description: str,
        handler: Callable[[P, ToolContext], Awaitable[Any]],
        effects: Literal["read", "action"],
        required_role: str | Callable[[P], str] = "user",
        review: bool | Callable[[P], bool] = False,
        render: Callable[[T], str] | None = None,
        background: bool = False,
        repeatable: bool = False,
        exclusive: bool = False,
        available: bool | Callable[[], Awaitable[bool]] = True,
        notice: NoticeProvider[P] | None = None,
    ) -> str:
        """Capture one declaration and adapt it for direct execution assertions."""
        from apeiria.harness.tools.contract import adapt_handler, parse_tool_contract

        assert handler.__module__ == "apeiria.plugins.help.tools"
        assert effects == "read"
        assert required_role == "user"
        assert review is False and render is None
        assert not background and not repeatable and not exclusive
        assert available is True
        assert notice is None
        contract = parse_tool_contract(name, handler)
        self.values[name] = (
            contract.parameters,
            adapt_handler(handler, contract),
            description,
            contract.output,
        )
        return name


def _register(plugin_tools: Any, provider: Any) -> Registration:
    """Capture decorator declarations while retaining real provider handlers."""
    from apeiria.harness import api as harness_api

    registrations = Registration()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(harness_api, "_declare", registrations.declare)
        plugin_tools.register_plugin_info(provider)
    return registrations


class Directory:
    """Record the scope and requester passed by the registered read tools."""

    def __init__(self, page_type: type[BaseModel]) -> None:
        """Initialize captured arguments and a bounded example directory page."""
        self.request: tuple[Channel, Message] | None = None
        self.query: tuple[str, int, int] | None = None
        self.module: str | None = None
        self.page = page_type(items=(), query="", offset=0, total=0)

    async def list(
        self,
        channel: Channel,
        requester: Message,
        *,
        query: str = "",
        offset: int = 0,
        limit: int = 20,
    ) -> Any:
        """Return the page after recording trusted scope and bounded arguments."""
        self.request = channel, requester
        self.query = query, offset, limit
        return self.page.model_copy(update={"query": query, "offset": offset})

    async def get(self, channel: Channel, requester: Message, module: str) -> None:
        """Return no details while retaining the exact request for the test."""
        self.request = channel, requester
        self.module = module


def _message(
    identifier: int,
    sequence: int,
    sender: str,
    *,
    direction: Literal["in", "out"],
    sender_kind: Literal["user", "bot"],
    origin: Literal["human", "plugin", "ai"],
) -> Message:
    """Build a committed message fixture with an explicit producer identity."""
    return Message(
        channel=ChannelKey(
            platform="onebot.v11",
            bot="100",
            kind="group",
            target="group-1",
        ),
        direction=direction,
        sender=sender,
        sender_kind=sender_kind,
        text="help",
        origin=Origin(kind=origin),
        id=identifier,
        channel_id=7,
        seq=sequence,
        created_at_ms=sequence,
    )


def _channel() -> Channel:
    """Build the exact persisted channel supplied to plugin information tools."""
    return Channel(
        id=7,
        last_seq=3,
        platform="onebot.v11",
        bot="100",
        kind="group",
        target="group-1",
    )


async def check_plugin_directory_uses_latest_persisted_human_requester(
    help_plugin_modules: tuple[Any, Any],
) -> None:
    """Never take a tool's claimed identity when reading current plugin scope."""
    source = _message(1, 1, "alice", direction="in", sender_kind="user", origin="human")
    bot_output = _message(2, 2, "100", direction="out", sender_kind="bot", origin="ai")
    latest = _message(3, 3, "bob", direction="in", sender_kind="user", origin="human")
    by_id = {message.id: message for message in (source, bot_output, latest)}
    channel = _channel()
    api, plugin_tools = help_plugin_modules
    directory = Directory(api.PluginPage)
    registrations = _register(plugin_tools, directory)

    async def read(reference: MessageRef) -> Message:
        """Resolve each requested reference from the test's committed facts."""
        return by_id[reference.id]

    context = tool_context(
        run_id="run-1",
        call_id="call-1",
        channel=channel,
        inputs=tuple(message.ref for message in (source, bot_output, latest)),
        deadline=time.monotonic() + 30,
        read=read,
    )
    parameters, handler, description, output = registrations.values["find_plugins"]
    assert parameters is plugin_tools.FindPlugins
    assert output is api.PluginPage
    assert "Search currently loaded" in description
    result = await handler(plugin_tools.FindPlugins(query="media", offset=10), context)

    assert result.status == "success"
    assert result.data == {
        "items": [],
        "query": "media",
        "offset": 10,
        "total": 0,
        "next_offset": None,
    }
    assert directory.request is not None
    assert directory.request[0] == channel
    assert directory.request[1].sender == "bob"
    assert directory.query == ("media", 10, 20)


async def check_plugin_help_hides_missing_plugin_without_losing_request_scope(
    help_plugin_modules: tuple[Any, Any],
) -> None:
    """Return a non-enumerating failure while preserving current request identity."""
    plugin = _message(4, 1, "alice", direction="in", sender_kind="user", origin="human")
    channel = _channel()
    api, plugin_tools = help_plugin_modules
    directory = Directory(api.PluginPage)
    registrations = _register(plugin_tools, directory)

    async def read(reference: MessageRef) -> Message:
        """Resolve only the committed message reference passed by Harness."""
        assert reference == plugin.ref
        return plugin

    context = tool_context(
        run_id="run-2",
        call_id="call-2",
        channel=channel,
        inputs=(plugin.ref,),
        deadline=time.monotonic() + 30,
        read=read,
    )
    parameters, handler, _, output = registrations.values["plugin_help"]
    assert parameters is plugin_tools.PluginHelp
    assert output is api.PluginDetails
    result = await handler(plugin_tools.PluginHelp(module="missing.plugin"), context)

    assert result.status == "failed"
    assert result.error is not None and result.error.code == "plugin_not_visible"
    assert directory.request is not None
    assert directory.request == (channel, plugin)
    assert directory.module == "missing.plugin"


async def check_plugin_info_rejects_runs_without_a_human_source(
    help_plugin_modules: tuple[Any, Any],
) -> None:
    """Plugin or AI outputs alone cannot authorize a contextual information query."""
    output = _message(5, 1, "100", direction="out", sender_kind="bot", origin="ai")
    api, plugin_tools = help_plugin_modules
    registrations = _register(plugin_tools, Directory(api.PluginPage))

    async def read(reference: MessageRef) -> Message:
        """Return the committed nonhuman source and nothing else."""
        assert reference == output.ref
        return output

    context = tool_context(
        run_id="run-3",
        call_id="call-3",
        channel=_channel(),
        inputs=(output.ref,),
        deadline=time.monotonic() + 30,
        read=read,
    )
    _, handler, _, _ = registrations.values["find_plugins"]
    result = await handler(plugin_tools.FindPlugins(), context)
    assert result.status == "failed"
    assert result.error is not None
    assert result.error.code == "requester_unavailable"


async def check_visibility_rules(
    help_plugin_modules: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep access, native metadata, commands and menu customization distinct."""
    import nonebot
    from nonebot.plugin import PluginMetadata

    from apeiria.access import Rule, Scope, Snapshot
    from apeiria.plugins.help.discover import Trigger
    from apeiria.plugins.help.overrides import Entry, Menu

    api, _ = help_plugin_modules
    channel = _channel()
    alice = _message(6, 1, "alice", direction="in", sender_kind="user", origin="human")
    metadata = PluginMetadata(
        name="Sample plugin",
        description="Native description",
        usage="/sample --help",
        homepage="https://example.test/plugin",
        type="application",
    )
    plugin = SimpleNamespace(
        id_="sample-plugin-id",
        module_name="sample.plugin",
        metadata=metadata,
    )
    shown = api.Item(
        plugin=plugin,
        name="Curated name",
        description="Curated description",
        group="Tools",
        order=1,
        entries=("/sample（自定义）",),
        search=("sample",),
        custom=True,
    )
    override = api.MenuOverride(
        name="Curated name",
        description="Curated description",
        group="Tools",
        entries={"sample": Entry(name="/sample")},
    )
    bot = SimpleNamespace(
        adapter=SimpleNamespace(get_name=lambda: "OneBot V11"),
        config=SimpleNamespace(superusers={"onebot.v11:alice"}),
        self_id="100",
    )
    snapshot = Snapshot(
        revision=3,
        rules=(
            Rule(
                id="hide-bob",
                plugin="sample.plugin",
                action="deny",
                scope=Scope(platform=channel.platform, user="bob"),
            ),
        ),
    )

    async def access_policy() -> Snapshot:
        """Return a committed scope that hides the plugin from another user."""
        return snapshot

    monkeypatch.setattr(nonebot, "get_bots", lambda: {"100": bot})
    monkeypatch.setattr(nonebot, "get_loaded_plugins", lambda: [plugin])
    monkeypatch.setattr(
        nonebot,
        "get_plugin_config",
        lambda _config: SimpleNamespace(help=SimpleNamespace(hidden=())),
    )
    monkeypatch.setattr(api, "policy", access_policy)
    monkeypatch.setattr(
        api,
        "current",
        lambda: Menu(plugins={"sample.plugin": override}),
    )
    monkeypatch.setattr(
        api,
        "discover",
        lambda **_kwargs: {"sample-plugin-id": [Trigger("sample", ("/sample",))]},
    )
    monkeypatch.setattr(api, "native_visible", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(api, "item", lambda *_args, **_kwargs: shown)
    monkeypatch.setattr(
        api,
        "details",
        lambda _plugin, *, owner, hidden, excluded: [
            "/sample --help" if owner and not hidden and excluded == set() else ""
        ],
    )

    directory = api.PluginDirectory(Superusers(["onebot.v11:alice"]))
    details = await directory.get(channel, alice, "sample.plugin")

    assert details is not None
    assert details.metadata is not None
    assert details.metadata.name == "Sample plugin"
    assert details.metadata.homepage == "https://example.test/plugin"
    assert details.menu.name == "Curated name"
    assert details.menu.name_source == "custom_override"
    assert details.menu.description_source == "custom_override"
    assert details.commands == ("/sample --help",)
    assert not details.menu_replaced

    bob = alice.model_copy(update={"sender": "bob"})
    assert await directory.get(channel, bob, "sample.plugin") is None


async def main() -> None:
    """Run the checks in a fresh native NoneBot process and data directory."""
    import nonebot

    with TemporaryDirectory() as localstore:
        nonebot.init(_env_file=(), localstore_data_dir=localstore)
        nonebot.require("nonebot_plugin_alconna")
        nonebot.require("nonebot_plugin_localstore")
        assert nonebot.load_plugin("apeiria.plugins.help") is not None
        from apeiria.plugins.help import api, tools

        modules = api, tools
        monkeypatch = pytest.MonkeyPatch()
        try:
            await check_plugin_directory_uses_latest_persisted_human_requester(modules)
            await check_plugin_help_hides_missing_plugin_without_losing_request_scope(
                modules
            )
            await check_plugin_info_rejects_runs_without_a_human_source(modules)
            await check_visibility_rules(modules, monkeypatch)
        finally:
            monkeypatch.undo()


if __name__ == "__main__":
    asyncio.run(main())
