"""Resolve one sudo request through Messaging and the physical Uninfo provider."""

from dataclasses import dataclass, replace

import nonebot
from nonebot.adapters import Bot
from nonebot_plugin_alconna.uniseg import At, Target, UniMessage
from nonebot_plugin_uninfo import SceneType, Session
from nonebot_plugin_uninfo.params import get_interface

from apeiria.messaging import ChannelKey, Message, MessageError, get_messages
from apeiria.messaging.native.session import self_id
from apeiria.platforms import PlatformIdentity, platform_for_adapter


@dataclass(frozen=True, slots=True)
class Prepared:
    """Carry validated native inputs from authorization to the dispatch boundary."""

    bot: Bot
    source: Message
    caller: PlatformIdentity
    actor: PlatformIdentity
    target_channel: ChannelKey
    origin: Target
    target: Target
    session: Session
    message: UniMessage

    @property
    def addressed(self) -> bool:
        """Recognize an explicit mention of the physical Bot."""
        return self.target.private or any(
            part.flag == "user" and part.target == self_id(self.bot)
            for part in self.message[At]
        )


def _target(bot: Bot, channel: ChannelKey, *, source: str = "") -> Target:
    return Target(
        channel.target,
        parent_id=channel.parent,
        channel=channel.kind == "channel",
        private=channel.kind == "private",
        source=source,
        self_id=bot.self_id,
        adapter=bot.type,
        selector=None,
    )


async def prepare(
    source: Message,
    message: UniMessage,
    *,
    user: str | None = None,
    channel: str | None = None,
    origin: Target | None = None,
) -> Prepared:
    """Resolve explicit or default identities without inferring missing permissions."""
    if (
        source.direction != "in"
        or source.sender_kind != "user"
        or source.sender_bot_confirmed
    ):
        reason = "sudo 需要有效的用户来源"
        raise MessageError(reason)
    if not message or not any(
        not part.is_text() or str(part).strip() for part in message
    ):
        reason = "请在 -- 后输入消息"
        raise MessageError(reason)
    bot = nonebot.get_bots().get(source.channel.bot)
    if bot is None:
        reason = "当前 Bot 未连接"
        raise MessageError(reason)
    native_platform = getattr(bot, "platform", None)
    platform = platform_for_adapter(
        bot.type, native_platform if isinstance(native_platform, str) else None
    )
    caller = PlatformIdentity(platform, source.sender)
    actor = PlatformIdentity(platform, self_id(bot) if user is None else user)
    target_channel = source.channel
    if channel is not None:
        resolved = await get_messages().channels(
            source.channel.platform, bot=source.channel.bot, target=channel, limit=2
        )
        if len(resolved) != 1:
            reason = "目标会话不存在或不唯一"
            raise MessageError(reason)
        target_channel = resolved[0]
    session = await _session(bot, target_channel, actor.subject)
    reply_target = (
        origin
        if origin is not None
        else _target(bot, source.channel, source=source.external_id or "")
    )
    execution_target = (
        reply_target
        if target_channel.model_dump(exclude={"id", "last_seq"})
        == source.channel.model_dump()
        else _target(bot, target_channel)
    )
    return Prepared(
        bot,
        source,
        caller,
        actor,
        target_channel,
        reply_target,
        execution_target,
        session,
        message,
    )


async def _session(bot: Bot, channel: ChannelKey, actor: str) -> Session:
    interface = get_interface(bot)
    if interface is None:
        reason = "当前平台无法核实 sudo 会话"
        raise MessageError(reason)
    scene_type = {
        "private": SceneType.PRIVATE,
        "group": SceneType.GROUP,
        "guild": SceneType.GUILD,
        "channel": SceneType.CHANNEL_TEXT,
    }[channel.kind]
    scene = await interface.get_scene(
        scene_type, channel.target, parent_scene_id=channel.parent or None
    )
    if scene is None or str(scene.id) != channel.target or scene.type != scene_type:
        reason = "无法核实目标会话"
        raise MessageError(reason)
    scene = replace(scene, id=channel.target)
    if scene.is_private:
        if actor not in {channel.target, self_id(bot)}:
            reason = "执行用户与私聊不匹配"
            raise MessageError(reason)
        member = None
        user = await interface.get_user(actor)
    else:
        membership = scene.parent if scene.parent is not None else scene
        member = await interface.fetcher.query_member(
            bot, membership.type, str(membership.id), actor
        )
        user = member.user if member is not None else None
    if user is None or str(user.id) != actor:
        reason = "无法核实目标会话中的执行用户"
        raise MessageError(reason)
    user = replace(user, id=actor)
    if member is not None:
        member = replace(member, user=user)
    return Session(
        **interface.basic_info(),
        scene=scene,
        user=user,
        member=member,
    )
