"""Patch the installed QQ adapter with official fields missing upstream."""

from __future__ import annotations


class _State:
    installed = False


def install() -> None:
    """Install idempotent QQ event and Bot supplements before adapters start."""
    if _State.installed:
        return
    from nonebot.adapters.qq.event import (
        C2CMessageCreateEvent,
        GroupAtMessageCreateEvent,
        GroupMessageCreateEvent,
    )
    from nonebot.adapters.qq.models.qq import FriendAuthor, GroupMemberAuthor

    class _GroupAuthor(GroupMemberAuthor):
        avatar: str | None = None
        member_nickname: str | None = None

    class _FriendAuthor(FriendAuthor):
        avatar: str | None = None
        bot: bool | None = None

    if "avatar" not in GroupMemberAuthor.model_fields:
        GroupMessageCreateEvent.model_fields["author"].annotation = _GroupAuthor
        GroupMessageCreateEvent.model_rebuild(force=True)
        GroupAtMessageCreateEvent.model_rebuild(force=True)
    if "avatar" not in FriendAuthor.model_fields:
        C2CMessageCreateEvent.model_fields["author"].annotation = _FriendAuthor
        C2CMessageCreateEvent.model_rebuild(force=True)
    _State.installed = True


__all__ = ["install"]
