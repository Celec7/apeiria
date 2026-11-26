"""Project conversation routes into the minimal Uninfo session vocabulary."""

from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any, cast, override

import nonebot
from nonebot.adapters import Bot, Event
from nonebot_plugin_uninfo import InfoFetcher, Member, Scene, SceneType, Session, User
from nonebot_plugin_uninfo.adapters import INFO_FETCHER_MAPPING
from nonebot_plugin_uninfo.model import BasicInfo

from apeiria.webchat.chat import Chat
from apeiria.webchat.event import Event as ChatEvent
from apeiria.webchat.types import BOT_ID

if TYPE_CHECKING:
    from nonebot_plugin_uninfo.constraint import SupportAdapter


class _Session(Session):
    """Preserve custom platform names in Uninfo's instance helpers."""

    @property
    @override
    def basic(self) -> BasicInfo:
        """Return the actual custom platform identity without coercing an enum."""
        return cast(
            "BasicInfo",
            {
                "self_id": self.self_id,
                "adapter": self.adapter,
                "scope": self.scope,
            },
        )

    @classmethod
    @override
    def load(cls, data: dict[str, Any]) -> _Session:
        """Restore a WebChat session while delegating nested values to Uninfo."""
        values = data.copy()
        if values.get("adapter") != "WebChat" or values.get("scope") != "WebChat":
            reason = "WebChat 会话的平台身份不匹配"
            raise ValueError(reason)
        for name, model in (
            ("scene", Scene),
            ("user", User),
            ("member", Member),
            ("operator", Member),
        ):
            if values.get(name) is not None:
                values[name] = model.load(values[name])
        return cls(**values)


class Fetcher(InfoFetcher):
    """Read the minimal session projection from the conversation owner."""

    def __init__(self, chat: Chat) -> None:
        """Bind detached identity queries without retaining database sessions."""
        super().__init__(cast("SupportAdapter", "WebChat"))
        self.chat = chat

    @override
    def parse(self, data: dict[str, Any]) -> Session:
        """Return an ordinary Uninfo value with custom-platform instance helpers."""
        return _Session(**vars(super().parse(data)))

    def supply_self(self, bot: Bot) -> BasicInfo:
        """Identify WebChat without using another platform's scope."""
        return cast(
            "BasicInfo",
            {"self_id": bot.self_id, "adapter": "WebChat", "scope": "WebChat"},
        )

    def extract_user(self, data: dict[str, Any]) -> User:
        """Read the derived conversation sender."""
        return data["user"]

    def extract_scene(self, data: dict[str, Any]) -> Scene:
        """Read the current private or group scene."""
        return data["scene"]

    @override
    def extract_member(self, data: dict[str, Any], user: User | None) -> Member | None:
        """Return membership without inventing administrator roles."""
        return data.get("member")

    async def fetch(self, bot: Bot, event: Event) -> Session:
        """Derive the author and scene without a user or membership registry."""
        if not isinstance(event, ChatEvent):
            raise NotImplementedError
        conversation = await self.chat.get(event.channel.target)
        if (
            conversation is None
            or conversation.key != event.channel
            or conversation.channel_id != event.channel_id
        ):
            reason = "WebChat 对话与原生事件地址不一致"
            raise ValueError(reason)
        actor = event.get_user_id()
        if actor not in {conversation.id, BOT_ID}:
            reason = "WebChat 事件包含未知会话参与者"
            raise ValueError(reason)
        user = User(actor, name="WebChat" if actor == BOT_ID else "用户")
        kind = SceneType.GROUP if conversation.kind == "group" else SceneType.PRIVATE
        return self.parse(
            {
                **self.supply_self(bot),
                "user": user,
                "scene": Scene(conversation.id, kind, name=conversation.name),
                "member": Member(user) if kind == SceneType.GROUP else None,
            }
        )

    @override
    async def query_user(self, bot: Bot, user_id: str) -> User | None:
        """Resolve a derived protocol sender without creating an identity resource."""
        if user_id == BOT_ID:
            return User(BOT_ID, name="WebChat")
        return (
            User(user_id, name="用户")
            if await self.chat.get(user_id) is not None
            else None
        )

    @override
    async def query_scene(
        self,
        bot: Bot,
        scene_type: SceneType,
        scene_id: str,
        *,
        parent_scene_id: str | None = None,
    ) -> Scene | None:
        """Read the actual conversation mode instead of inventing a second scene."""
        if parent_scene_id is not None or scene_type not in {
            SceneType.PRIVATE,
            SceneType.GROUP,
        }:
            return None
        value = await self.chat.get(scene_id)
        if value is None or (value.kind == "private") != (
            scene_type == SceneType.PRIVATE
        ):
            return None
        return Scene(value.id, scene_type, name=value.name)

    async def query_member(
        self, bot: Bot, scene_type: SceneType, parent_scene_id: str, user_id: str
    ) -> Member | None:
        """Resolve only the two protocol participants without simulated roles."""
        async for member in self.query_members(bot, scene_type, parent_scene_id):
            if member.id == user_id:
                return member
        return None

    @override
    async def fetch_member(
        self, bot: Bot, scene_type: SceneType, parent_scene_id: str, user_id: str
    ) -> Member | None:
        """Keep role-free member projection bound to the current conversation."""
        return await self.query_member(bot, scene_type, parent_scene_id, user_id)

    @override
    async def query_users(self, bot: Bot) -> AsyncGenerator[User]:
        """Enumerate derived protocol senders rather than independently stored users."""
        after = ""
        while page := await self.chat.conversations(after=after):
            for value in page:
                yield User(value.id, name="用户")
            after = page[-1].id

    async def query_scenes(
        self,
        bot: Bot,
        scene_type: SceneType | None = None,
        *,
        parent_scene_id: str | None = None,
    ) -> AsyncGenerator[Scene]:
        """Enumerate actual conversations in their immutable native modes."""
        if (
            bot.self_id != BOT_ID
            or parent_scene_id is not None
            or scene_type
            not in {
                None,
                SceneType.PRIVATE,
                SceneType.GROUP,
            }
        ):
            return
        kind = (
            None
            if scene_type is None
            else ("private" if scene_type == SceneType.PRIVATE else "group")
        )
        after = ""
        while page := await self.chat.conversations(after=after, kind=kind):
            for value in page:
                native = (
                    SceneType.PRIVATE if value.kind == "private" else SceneType.GROUP
                )
                yield Scene(value.id, native, name=value.name)
            after = page[-1].id

    @override
    async def query_members(
        self, bot: Bot, scene_type: SceneType, parent_scene_id: str
    ) -> AsyncGenerator[Member]:
        """Project the sender and Bot required by the protocol, without role state."""
        if scene_type != SceneType.GROUP:
            return
        value = await self.chat.get(parent_scene_id)
        if value is not None and value.kind == "group":
            yield Member(User(value.id, name="用户"))
            yield Member(User(BOT_ID, name="WebChat"))


def install(chat: Chat) -> None:
    """Install the Uninfo 0.11 fetcher after native adapter registration.

    Uninfo currently exposes no external adapter registration API. Keep its
    mapping access here; the dependency range and native integration tests bind
    this compatibility boundary to the supported release series.
    """
    fetcher = Fetcher(chat)
    INFO_FETCHER_MAPPING["WebChat"] = fetcher
    nonebot.get_driver().on_shutdown(fetcher.clean)
