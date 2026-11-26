"""Deliver one restart completion notice to a verified native conversation."""

import asyncio
import re
import time
from pathlib import Path
from uuid import uuid4

import nonebot
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot_plugin_alconna.uniseg import Target, UniMessage, get_target
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apeiria.files import write
from apeiria.restart import Restart

_DIRECTORY = Path("data/restart-notices")
_LIFETIME = 600
_TIMEOUT = 30
_MAX_RECORD_SIZE = 16384
_lock = asyncio.Lock()
_ready = False
_pending: Notice | None = None


class Notice(BaseModel):
    """Keep only the original source and its recoverable destination."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    token: str = Field(pattern=r"^[0-9a-f]{32}$")
    adapter: str = Field(min_length=1)
    bot: str = Field(min_length=1)
    platform: str = ""
    target: str = Field(min_length=1)
    parent: str = ""
    private: bool = False
    channel: bool = False
    started: float = Field(allow_inf_nan=False)


def _path(token: str) -> Path:
    """Address only files created for valid random restart identities."""
    if re.fullmatch(r"[0-9a-f]{32}", token) is None:
        reason = "重启通知标识无效"
        raise ValueError(reason)
    return _DIRECTORY / f"{token}.json"


def prepare(bot: Bot, event: Event) -> str | None:
    """Persist a destination only when native routing can restore the same scene."""
    try:
        target = get_target(event, bot)
    except Exception:  # noqa: BLE001 - unsupported adapters retain the restart command.
        logger.info("Restart notice unavailable: cannot resolve native target")
        return None
    adapter = bot.type
    if adapter not in {"WebChat", "OneBot V11", "Satori"} or not target.id:
        return None
    if adapter == "OneBot V11" and (
        not target.id.isdecimal()
        or (target.private and getattr(event, "sub_type", None) != "friend")
    ):
        return None
    if adapter == "Satori" and target.private:
        # UniSeg's private target id is the user, while parent_id is the actual DM.
        if not target.parent_id:
            return None
        target_id, parent, private, channel = target.parent_id, "", False, True
    else:
        target_id, parent = target.id, target.parent_id
        private, channel = target.private, target.channel
    if adapter == "WebChat" and (parent or channel):
        return None
    platform_value = getattr(bot, "platform", None)
    platform = platform_value if isinstance(platform_value, str) else ""
    value = Notice(
        token=uuid4().hex,
        adapter=adapter,
        bot=bot.self_id,
        platform=platform,
        target=target_id,
        parent=parent,
        private=private,
        channel=channel,
        started=time.time(),
    )
    write(_path(value.token), value.model_dump_json().encode(), replace=False)
    return value.token


def discard(token: str) -> None:
    """Remove an unscheduled request's own notification record."""
    _path(token).unlink(missing_ok=True)


def _load(token: str) -> Notice | None:
    """Read only the record associated with this process replacement."""
    try:
        with _path(token).open("rb") as source:
            raw = source.read(_MAX_RECORD_SIZE + 1)
        if len(raw) > _MAX_RECORD_SIZE:
            reason = "重启通知记录过大"
            raise ValueError(reason)  # noqa: TRY301 - invalid records share one path.
        value = Notice.model_validate_json(raw)
    except OSError, ValueError, ValidationError:
        logger.warning("Restart notice record is unavailable or invalid")
        return None
    if value.token != token:
        logger.warning("Restart notice identity does not match the new process")
        return None
    return value


def _expire() -> None:
    """Prune stale owned records without touching unrelated files."""
    if not _DIRECTORY.exists():
        return
    now = time.time()
    for path in _DIRECTORY.glob("*.json"):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
            continue
        try:
            if now - path.stat().st_mtime > _LIFETIME:
                path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Cannot clean expired restart notice {}", path.name)


async def resume(restart: Restart) -> None:
    """Admit the successor token after all native startup callbacks registered."""
    global _ready, _pending  # noqa: PLW0603 - one native plugin per application.
    try:
        _expire()
        _pending = _load(restart.notice) if restart.notice else None
    except OSError, ValueError:
        logger.exception("Restart notification recovery failed; startup continues")
        _pending = None
    _ready = True
    for bot in nonebot.get_bots().values():
        await connected(bot)


@nonebot.get_driver().on_bot_connect
async def connected(bot: Bot) -> None:
    """Claim and send only when the original Bot and platform have reconnected."""
    global _pending  # noqa: PLW0603 - single one-shot notice owner.
    async with _lock:
        value = _pending
        if not _ready or value is None:
            return
        elapsed = time.time() - value.started
        if elapsed < 0 or elapsed > _LIFETIME:
            try:
                discard(value.token)
            except OSError:
                logger.exception("Cannot remove expired restart notice")
            _pending = None
            logger.info("Restart notice expired or clock changed; not sent")
            return
        platform_value = getattr(bot, "platform", None)
        platform = platform_value if isinstance(platform_value, str) else ""
        if (
            bot.type != value.adapter
            or bot.self_id != value.bot
            or platform != value.platform
        ):
            return
        try:
            _path(value.token).unlink()
        except OSError:
            logger.exception("Restart notice could not be claimed; not sent")
            _pending = None
            return
        _pending = None
    try:
        target = Target(
            value.target,
            parent_id=value.parent,
            private=value.private,
            channel=value.channel,
            adapter=value.adapter,
            self_id=value.bot,
            selector=None,
        )
        async with asyncio.timeout(_TIMEOUT):
            await UniMessage.text(f"重启完成，耗时 {elapsed:.1f} 秒。").send(
                target, bot=bot, fallback=False
            )
    except Exception:  # noqa: BLE001 - delivery outcome may be unknown; do not retry.
        logger.exception("Restart completion notice failed or unconfirmed; no retry")
