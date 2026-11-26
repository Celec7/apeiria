"""Project bounded local identity candidates without a separate address book."""

from typing import Literal

from sqlalchemy import func, or_, select

from apeiria.db import DbWriteGate
from apeiria.db.models import ChannelRow, MessageRow
from apeiria.messaging._parse import CHANNEL_KIND
from apeiria.messaging.subjects.types import Subject, Subjects
from apeiria.messaging.types import MessageError


async def search(
    gate: DbWriteGate,
    query: str,
    *,
    kind: Literal["user", "channel"],
    platform: str | None,
    bot: str | None,
    limit: int,
) -> Subjects:
    """Read known addresses or latest retained human-author name snapshots."""
    if (
        kind not in {"user", "channel"}
        or len(query) > 256  # noqa: PLR2004
        or not 1 <= limit <= 100  # noqa: PLR2004
        or (platform is not None and not 1 <= len(platform) <= 64)  # noqa: PLR2004
        or (bot is not None and not 1 <= len(bot) <= 256)  # noqa: PLR2004
    ):
        raise MessageError("主体搜索参数无效")
    filters = []
    if platform is not None:
        filters.append(ChannelRow.platform == platform)
    if bot is not None:
        filters.append(ChannelRow.bot == bot)
    if kind == "channel":
        statement = select(ChannelRow).where(*filters)
        if query:
            statement = statement.where(
                or_(
                    *(
                        column.contains(query, autoescape=True)
                        for column in (
                            ChannelRow.target,
                            ChannelRow.platform,
                            ChannelRow.bot,
                            ChannelRow.parent,
                        )
                    )
                )
            )
        async with gate.read() as session:
            rows = await session.scalars(
                statement.order_by(
                    ChannelRow.platform,
                    ChannelRow.bot,
                    ChannelRow.kind,
                    ChannelRow.parent,
                    ChannelRow.target,
                ).limit(limit + 1)
            )
            values = tuple(
                Subject(
                    type="channel",
                    platform=row.platform,
                    bot=row.bot,
                    id=row.target,
                    kind=CHANNEL_KIND.validate_python(row.kind),
                    parent=row.parent,
                )
                for row in rows
            )
    else:
        latest = (
            select(
                ChannelRow.platform,
                ChannelRow.bot,
                MessageRow.sender,
                func.max(MessageRow.id).label("latest_id"),
            )
            .join(MessageRow, MessageRow.channel_id == ChannelRow.id)
            .where(
                *filters,
                MessageRow.sender_kind == "user",
                MessageRow.sender != "",
                MessageRow.cleared.is_(False),
            )
            .group_by(ChannelRow.platform, ChannelRow.bot, MessageRow.sender)
            .subquery()
        )
        statement = select(
            latest.c.platform,
            latest.c.bot,
            latest.c.sender,
            MessageRow.sender_name,
        ).join(MessageRow, MessageRow.id == latest.c.latest_id)
        if query:
            statement = statement.where(
                or_(
                    *(
                        column.contains(query, autoescape=True)
                        for column in (
                            latest.c.platform,
                            latest.c.bot,
                            latest.c.sender,
                            MessageRow.sender_name,
                        )
                    )
                )
            )
        async with gate.read() as session:
            rows = await session.execute(
                statement.order_by(
                    latest.c.platform,
                    latest.c.bot,
                    latest.c.sender,
                ).limit(limit + 1)
            )
            values = tuple(
                Subject(type="user", platform=platform, bot=bot, id=sender, name=name)
                for platform, bot, sender, name in rows
            )
    return Subjects(items=values[:limit], more=len(values) > limit)
