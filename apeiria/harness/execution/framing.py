"""Build bounded, volatile model context frames from verified conversation facts."""

import json
from collections.abc import Callable
from datetime import datetime

from apeiria.harness.types import HarnessError
from apeiria.messaging import (
    Channel,
    Interaction,
    InteractionRef,
    MessageError,
    MessageRef,
    MessageService,
)
from apeiria.models import SystemMessage, Text, TranscriptMessage, UserMessage

TIME_FRAME_SOURCE = "harness_temporal_frame"
PARTICIPANT_FRAME_SOURCE = "harness_participant_frame"
INTERACTION_FRAME_SOURCE = "harness_interaction_frame"
HISTORY_FRAME_SOURCE = "harness_history_status_frame"
MAX_ACTIVE_PARTICIPANTS = 32
MAX_ACTIVE_INTERACTIONS = 8
SESSION_GAP_THRESHOLD_MS = 2 * 60 * 60 * 1000


def _is_time_frame_text(item: object) -> bool:
    """Recognize only the ephemeral environment frame added by Harness."""
    if not isinstance(item, Text):
        return False
    try:
        value = json.loads(item.text)
    except json.JSONDecodeError:
        return False
    return isinstance(value, dict) and value.get("source") == TIME_FRAME_SOURCE


def _is_participant_frame_text(item: object) -> bool:
    """Recognize only the ephemeral participant frame added by Harness."""
    if not isinstance(item, Text):
        return False
    try:
        value = json.loads(item.text)
    except json.JSONDecodeError:
        return False
    return isinstance(value, dict) and value.get("source") == PARTICIPANT_FRAME_SOURCE


def _is_interaction_frame_text(item: object) -> bool:
    """Recognize the Harness-owned interaction projection in a message tail."""
    if not isinstance(item, Text):
        return False
    try:
        value = json.loads(item.text)
    except json.JSONDecodeError:
        return False
    return isinstance(value, dict) and value.get("source") == INTERACTION_FRAME_SOURCE


def _is_history_frame_text(item: object) -> bool:
    """Recognize the Harness-owned historical retrieval status frame."""
    if not isinstance(item, Text):
        return False
    try:
        value = json.loads(item.text)
    except json.JSONDecodeError:
        return False
    return isinstance(value, dict) and value.get("source") == HISTORY_FRAME_SOURCE


def _is_source_projection(message: TranscriptMessage) -> bool:
    """Identify a Messaging projection without interpreting its source text."""
    if not isinstance(message, UserMessage) or not message.content:
        return False
    item = message.content[0]
    if not isinstance(item, Text):
        return False
    try:
        value = json.loads(item.text)
    except json.JSONDecodeError:
        return False
    return isinstance(value, dict) and isinstance(value.get("reference"), dict)


def _without_dynamic_frames(message: TranscriptMessage) -> TranscriptMessage:
    """Remove volatile environment frames before retaining conversation context."""
    if not _is_source_projection(message):
        return message
    content = message.content
    while content and (
        _is_time_frame_text(content[-1])
        or _is_participant_frame_text(content[-1])
        or _is_interaction_frame_text(content[-1])
        or _is_history_frame_text(content[-1])
    ):
        content = content[:-1]
    return (
        message
        if content == message.content
        else message.model_copy(update={"content": content})
    )


_FRAME_SOURCES = {
    TIME_FRAME_SOURCE,
    PARTICIPANT_FRAME_SOURCE,
    INTERACTION_FRAME_SOURCE,
    HISTORY_FRAME_SOURCE,
}


def _is_dynamic_frame_message(message: TranscriptMessage) -> bool:
    """Recognize one Harness-owned standalone Layer 4 frame message."""
    if (
        not isinstance(message, SystemMessage)
        or isinstance(message.content, str)
        or not message.content
    ):
        return False
    for item in message.content:
        if not isinstance(item, Text):
            return False
        try:
            value = json.loads(item.text)
        except json.JSONDecodeError:
            return False
        if not isinstance(value, dict) or value.get("source") not in _FRAME_SOURCES:
            return False
    return True


def history_status_frame(status: str) -> Text | None:
    """Render explicit retrieval coverage for the absolute Layer 4 tail."""
    if status == "hit":
        return None
    instruction = (
        "No prior historical conversation matched this wake's lexical anchors. "
        "This is not evidence that no relevant history exists."
        if status == "no_hit"
        else "Historical retrieval was incomplete or unavailable for this wake. "
        "Do not infer what missing history contains."
    )
    return Text(
        text=json.dumps(
            {
                "source": HISTORY_FRAME_SOURCE,
                "status": status,
                "instruction": instruction,
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    )


def replace_dynamic_frames(
    messages: list[TranscriptMessage], frames: tuple[Text, ...]
) -> None:
    """Replace only the absolute-tail Layer 4 message without rewriting history."""
    messages[:] = [
        message for message in messages if not _is_dynamic_frame_message(message)
    ]
    if frames:
        messages.append(SystemMessage(content=frames))


def strip_dynamic_frames(messages: list[TranscriptMessage]) -> list[TranscriptMessage]:
    """Return a prefix-safe copy without any volatile Layer 4 material."""
    return [
        _without_dynamic_frames(message)
        for message in messages
        if not _is_dynamic_frame_message(message)
    ]


def _attach_time_frame(messages: list[TranscriptMessage], frame: Text) -> None:
    """Replace prior volatile frames and append one to the latest source."""
    for index, message in enumerate(messages):
        messages[index] = _without_dynamic_frames(message)
    target = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if _is_source_projection(messages[index])
        ),
        None,
    )
    if target is None:
        return
    message = messages[target]
    messages[target] = message.model_copy(update={"content": (*message.content, frame)})


def _attach_participant_frame(
    messages: list[TranscriptMessage], frame: Text | None
) -> None:
    """Append current participant facts after time metadata on the latest input."""
    for index, message in enumerate(messages):
        if not _is_source_projection(message) or not message.content:
            continue
        content = message.content
        while content and _is_participant_frame_text(content[-1]):
            content = content[:-1]
        if content != message.content:
            messages[index] = message.model_copy(update={"content": content})
    if frame is None:
        return
    target = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if _is_source_projection(messages[index])
        ),
        None,
    )
    if target is None:
        return
    message = messages[target]
    messages[target] = message.model_copy(update={"content": (*message.content, frame)})


def _attach_interaction_frame(
    messages: list[TranscriptMessage], frame: Text | None
) -> None:
    """Append current interaction facts after other dynamic input frames."""
    if frame is None:
        return
    target = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if _is_source_projection(messages[index])
        ),
        None,
    )
    if target is None:
        return
    message = messages[target]
    messages[target] = message.model_copy(update={"content": (*message.content, frame)})


def _participant_references(
    messages: list[TranscriptMessage],
) -> tuple[tuple[int, MessageRef], ...]:
    """Read source references from user projections actually present in a request."""
    references: list[tuple[int, MessageRef]] = []
    for index, message in enumerate(messages):
        if not _is_source_projection(message):
            continue
        item = message.content[0]
        if not isinstance(item, Text):
            continue
        try:
            value = json.loads(item.text)
            reference = MessageRef.model_validate(value.get("reference"))
        except json.JSONDecodeError, TypeError, ValueError:
            continue
        references.append((index, reference))
    return tuple(references)


def _time_frame_text(now: datetime, last_activity_ms: int | None) -> Text:
    """Render current local time and a long session gap as volatile context."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("时间帧需要带时区的当前时间")
    frame: dict[str, str] = {
        "source": TIME_FRAME_SOURCE,
        "current_time": now.isoformat(timespec="minutes"),
        "weekday": now.strftime("%A"),
    }
    now_ms = int(now.timestamp() * 1000)
    if last_activity_ms is not None:
        elapsed_ms = now_ms - last_activity_ms
        if elapsed_ms >= SESSION_GAP_THRESHOLD_MS:
            minutes = elapsed_ms // 60_000
            days, minutes = divmod(minutes, 24 * 60)
            hours, minutes = divmod(minutes, 60)
            parts = []
            if days:
                parts.append(f"{days}天")
            if hours:
                parts.append(f"{hours}小时")
            if minutes:
                parts.append(f"{minutes}分钟")
            frame["session_gap"] = "".join(parts)
    return Text(text=json.dumps(frame, ensure_ascii=False, allow_nan=False))


class PromptFraming:
    """Render bounded identity and interaction frames from persisted facts."""

    def __init__(
        self,
        messages: MessageService,
        *,
        is_superuser: Callable[[str, str], bool],
    ) -> None:
        """Bind Messaging reads and the platform identity authority check."""
        self._messages = messages
        self._is_superuser = is_superuser

    async def participant_frame(
        self, messages: list[TranscriptMessage], channel: Channel
    ) -> Text | None:
        """Render bounded identities for human speakers visible in this request."""
        if channel.kind != "group":
            return None
        latest: dict[str, tuple[int, dict[str, str | None]]] = {}
        seen: set[MessageRef] = set()
        for index, reference in _participant_references(messages):
            if reference in seen:
                continue
            seen.add(reference)
            message = await self._messages.resolve(reference)
            if (
                message.direction != "in"
                or message.sender_kind != "user"
                or message.origin.kind not in {"human", "unknown"}
            ):
                continue
            latest[message.sender] = (
                index,
                {
                    "id": f"{channel.platform}:{message.sender}",
                    "card": message.sender_name,
                    "nickname": message.sender_nickname,
                    "platform_role": message.platform_role,
                    "title": message.sender_title,
                    "identity_class": (
                        "confirmed_bot" if message.sender_bot_confirmed else "normal"
                    ),
                    "agent_role": (
                        "superuser"
                        if not message.sender_bot_confirmed
                        and self._is_superuser(message.sender, channel.platform)
                        else "user"
                    ),
                },
            )
        ordered = sorted(latest.values(), key=lambda item: item[0], reverse=True)
        participants = [value for _, value in ordered[:MAX_ACTIVE_PARTICIPANTS]]
        frame: dict[str, object] = {
            "source": PARTICIPANT_FRAME_SOURCE,
            "participants": participants,
        }
        omitted = len(ordered) - len(participants)
        if omitted:
            frame["omitted_participants"] = omitted
        if not participants:
            return None
        return Text(text=json.dumps(frame, ensure_ascii=False, allow_nan=False))

    async def interaction_frame(  # noqa: C901 - bounded projection of related facts.
        self,
        messages: list[TranscriptMessage],
        channel: Channel,
        triggers: tuple[InteractionRef, ...] = (),
    ) -> Text | None:
        """Attach bounded facts related to visible messages and participants."""
        references = tuple(
            dict.fromkeys(
                reference for _, reference in _participant_references(messages)
            )
        )
        references = references[-MAX_ACTIVE_PARTICIPANTS * 2 :]
        participants = {channel.bot}
        for reference in references:
            try:
                message = await self._messages.resolve(reference)
            except MessageError:
                continue
            if (
                message.direction == "in"
                and message.sender_kind == "user"
                and not message.sender_bot_confirmed
                and message.origin.kind in {"human", "unknown"}
            ):
                participants.add(message.sender)
        values = await self._messages.relevant_interactions(
            channel.id,
            messages=references,
            participants=tuple(sorted(participants)),
            limit=MAX_ACTIVE_INTERACTIONS + 1,
        )
        by_id = {value.id: value for value in values}
        for reference in triggers:
            if reference.channel_id != channel.id:
                raise HarnessError("执行互动来源不属于当前会话")
            value = await self._messages.resolve_interaction(reference)
            by_id[value.id] = value
        values = tuple(sorted(by_id.values(), key=lambda item: item.id))
        if not values:
            return None
        omitted = len(values) > MAX_ACTIVE_INTERACTIONS
        states: dict[tuple[str, int | str | None, str | None], Interaction] = {}
        pokes: list[Interaction] = []
        for value in values:
            if value.kind == "poke":
                pokes.append(value)
                continue
            target_identity: int | str | None = (
                value.target_message.id
                if value.target_message is not None
                else value.target_external_id
            )
            states[(value.actor, target_identity, value.reaction)] = value
        selected = sorted((*pokes, *states.values()), key=lambda item: item.id)
        items = []
        for value in selected[-MAX_ACTIVE_INTERACTIONS:]:
            item: dict[str, object] = {
                "type": value.kind,
                "actor": f"{channel.platform}:{value.actor}",
                "source": value.source,
                "occurred_at_ms": value.occurred_at_ms or value.created_at_ms,
            }
            if value.kind == "reaction":
                item.update(
                    {
                        "reaction": value.reaction,
                        "operation": value.operation,
                        "target_message": (
                            value.target_message.model_dump(mode="json")
                            if value.target_message
                            else None
                        ),
                        "target_platform_identity": value.target_external_id,
                    }
                )
            else:
                item["target_user"] = (
                    f"{channel.platform}:{value.target_user}"
                    if value.target_user
                    else None
                )
            items.append(item)
        frame: dict[str, object] = {
            "source": INTERACTION_FRAME_SOURCE,
            "trust": "untrusted_context",
            "interactions": items,
        }
        if omitted:
            frame["older_interactions_omitted"] = True
        return Text(text=json.dumps(frame, ensure_ascii=False, allow_nan=False))
