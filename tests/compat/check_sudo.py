"""Exercise the production sudo bridge with two physical SDK transports."""

import asyncio
import sys
from collections.abc import Iterable
from contextvars import Context
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, override

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import nonebot
from nonebot.adapters import Bot, Event, Message
from nonebot.adapters.milky import Adapter as MilkyAdapter
from nonebot.adapters.milky import Bot as MilkyBot
from nonebot.adapters.milky.config import ClientInfo
from nonebot.adapters.onebot.v11 import Adapter as OneAdapter
from nonebot.adapters.onebot.v11 import Bot as OneBot
from nonebot.adapters.onebot.v11 import GroupMessageEvent
from nonebot.adapters.onebot.v11 import Message as OneMessage
from nonebot.drivers import Driver
from nonebot.message import handle_event

from apeiria.db import Database, initialize
from apeiria.messaging import ChannelKey, NewMessage
from apeiria.messaging.accessors import bind
from apeiria.messaging.messages import Messages

sends: list[tuple[str, int, str]] = []
quotes: list[tuple[str, int, str]] = []


def _record(adapter: str, data: dict[str, Any]) -> int:
    target = data.get("group_id") or data["user_id"]
    message = data["message"]
    text = (
        message.extract_plain_text()
        if isinstance(message, Message)
        else "".join(part["data"]["text"] for part in message if part["type"] == "text")
    )
    sends.append((adapter, target, text))
    for part in message:
        kind, payload = (
            (part.type, part.data)
            if isinstance(message, Message)
            else (part["type"], part["data"])
        )
        if kind == "reply":
            quotes.append(
                (adapter, target, str(payload.get("id", payload.get("message_seq"))))
            )
    return len(sends)


class _One(OneAdapter):
    """Use the installed OneBot exporter without reaching a real account."""

    @override
    async def _call_api(self, bot: OneBot, api: str, **data: Any) -> Any:
        if api == "get_group_info":
            return {"group_id": data["group_id"], "group_name": "target"}
        if api == "get_group_member_info":
            return {
                "user_id": data["user_id"],
                "nickname": "actor",
                "card": "",
                "role": "admin",
                "sex": "unknown",
            }
        assert api == "send_msg"
        message_id = _record(self.get_name(), data)
        if sends[-1][1:] == (300, "explicit"):
            # The native event may arrive over a separate connection before the API ack.
            await asyncio.create_task(
                handle_event(bot, _one_event(bot, int(bot.self_id), message_id)),
                context=Context(),
            )
        return {"message_id": message_id}


class _Milky(MilkyAdapter):
    """Use the installed Milky exporter without reaching a real account."""

    @override
    async def call_http(
        self, info: ClientInfo, action: str, data: dict[str, Any] | None = None
    ) -> Any:
        assert data is not None
        if action == "get_group_info":
            return {
                "group": {
                    "group_id": data["group_id"],
                    "group_name": "target",
                    "member_count": 3,
                    "max_member_count": 100,
                }
            }
        if action == "get_group_member_info":
            return {
                "member": {
                    "user_id": data["user_id"],
                    "group_id": data["group_id"],
                    "nickname": "actor",
                    "card": "",
                    "role": "admin",
                    "sex": "unknown",
                    "title": "",
                    "level": 1,
                    "join_time": 1,
                    "last_sent_time": 1,
                }
            }
        assert action in {"send_private_message", "send_group_message"}
        return {"message_seq": _record(self.get_name(), data), "time": 1700000000}


def _bots(driver: Driver) -> Iterable[tuple[str, Bot]]:
    one = _One(driver)
    onebot = OneBot(one, "801")
    one.bot_connect(onebot)
    yield "onebot.v11", onebot
    milky = _Milky(driver)
    milkybot = MilkyBot(milky, "802", ClientInfo())
    milky.bot_connect(milkybot)
    yield "milky", milkybot


def _one_event(bot: Bot, user: int, message_id: int) -> GroupMessageEvent:
    return GroupMessageEvent(
        time=1700000000,
        self_id=int(bot.self_id),
        post_type="message",
        message_type="group",
        sub_type="normal",
        message_id=message_id,
        user_id=user,
        group_id=300,
        message=OneMessage("explicit"),
        raw_message="explicit",
        font=0,
        sender={"user_id": user},  # ty: ignore[invalid-argument-type] - native model input.
    )


async def main() -> None:  # noqa: PLR0915 - isolated native fixture and assertions.
    """Verify native routing, permissions and concurrent sends in a clean process."""
    nonebot.init(_env_file=())
    driver = nonebot.get_driver()
    driver.register_adapter(_One)
    driver.register_adapter(_Milky)
    nonebot.require("nonebot_plugin_alconna")
    nonebot.require("nonebot_plugin_uninfo")
    assert nonebot.load_plugin("apeiria.plugins.sudo") is not None

    from arclet.alconna import Alconna
    from nonebot_plugin_alconna import on_alconna
    from nonebot_plugin_alconna.uniseg import MsgTarget, UniMessage
    from nonebot_plugin_uninfo import ADMIN, Uninfo

    from apeiria.messaging.native.hooks import install as observe
    from apeiria.plugins.sudo.operations import Operations
    from apeiria.plugins.sudo.resolve import prepare

    probe = on_alconna(Alconna("/sudo-probe"), permission=ADMIN(), block=False)
    plain = nonebot.on_command("sudo-probe", priority=0, block=False)
    native = nonebot.on_command("sudo-probe", priority=0, block=False)
    echoed = nonebot.on_fullmatch("explicit", block=False)
    heard: list[str] = []

    @echoed.handle()
    async def _heard(event: Event) -> None:
        heard.append(event.get_user_id())

    @native.handle()
    async def _typed(event: GroupMessageEvent) -> None:
        pytest_fail = f"Unexpected platform-specific event {event.get_event_name()}"
        raise AssertionError(pytest_fail)

    @plain.handle()
    async def _plain() -> None:
        await plain.finish("plain")

    @probe.handle()
    async def _exercise(session: Uninfo, target: MsgTarget) -> None:
        assert session.scene.id == target.id == "300"
        assert session.member is not None and session.member.id == session.user.id
        await target.send("explicit")
        await UniMessage.text("implicit").send(reply_to=True)
        await probe.finish(f"actor={session.user.id}")

    with TemporaryDirectory() as directory:
        db_path = Path(directory) / "test.db"
        initialize(db_path)
        db = Database(db_path)
        try:
            messages = Messages(db.gate)
            bind(messages)
            observe(messages)
            operations = Operations(db.gate)

            async def run(platform: str, bot: Bot, user: str | None) -> None:
                origin = ChannelKey(
                    platform=platform, bot=bot.self_id, kind="private", target="201"
                )
                target = ChannelKey(
                    platform=platform, bot=bot.self_id, kind="group", target="300"
                )
                await messages.ensure_channel(target)
                inbound = await messages.record(
                    NewMessage(
                        channel=origin,
                        direction="in",
                        sender="201",
                        sender_kind="user",
                        external_id=f"{2001 if user is None else 2002}",
                        text="/sudo -c 300 -- /sudo-probe",
                    )
                )
                prepared = await prepare(
                    inbound.message,
                    UniMessage.text("/sudo-probe"),
                    user=user,
                    channel="300",
                )
                result = await operations.execute(prepared)
                assert result.status == "returned", result
                replies = await messages.history(
                    inbound.message.channel_id, origin_ref=f"sudo:{result.operation_id}"
                )
                assert {message.text for message in replies} == {
                    "plain",
                    "implicit",
                    f"actor={user or bot.self_id}",
                }, replies

            bots = tuple(_bots(driver))
            await asyncio.gather(*(run(platform, bot, None) for platform, bot in bots))
            await asyncio.gather(*(run(platform, bot, "42") for platform, bot in bots))
            for _, bot in bots:
                observed = [
                    (target, text)
                    for adapter, target, text in sends
                    if adapter == bot.type
                ]
                assert observed == [
                    (201, "plain"),
                    (300, "explicit"),
                    (201, "implicit"),
                    (201, f"actor={bot.self_id}"),
                    (201, "plain"),
                    (300, "explicit"),
                    (201, "implicit"),
                    (201, "actor=42"),
                ], observed
                assert [
                    (target, reference)
                    for adapter, target, reference in quotes
                    if adapter == bot.type
                ] == [(201, "2001"), (201, "2002")]
            one = bots[0][1]
            group = (
                await messages.channels("onebot.v11", bot=one.self_id, target="300")
            )[0]
            published = await messages.history(group.id)
            assert published[-1].external_id is not None
            assert published[-1].origin.ref is not None
            assert {
                item.kind for item in await messages.observations(published[-1].id)
            } == {"api", "event"}
            message_id = int(published[-1].external_id)
            await handle_event(one, _one_event(one, int(one.self_id), message_id))
            await handle_event(one, _one_event(one, 42, message_id + 1))
            assert heard == ["42"]
        finally:
            await db.close()


if __name__ == "__main__":
    asyncio.run(main())
