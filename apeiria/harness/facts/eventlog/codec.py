"""Decode persisted Harness rows into validated, detached facts."""

from pydantic import ValidationError

from apeiria.db.models import AIEventRow
from apeiria.harness.types import AIEvent, HarnessError


def decode(row: AIEventRow) -> AIEvent:
    """Validate stored schema and detach a fact before exposing it to readers."""
    try:
        event = AIEvent.model_validate(
            {
                "id": row.id,
                "channel_id": row.channel_id,
                "seq": row.seq,
                "version": row.version,
                "created_at_ms": row.created_at_ms,
                "fact": row.payload,
            }
        )
    except ValidationError as exc:
        message = "AI 事件包含未知版本或无效事实，已停止依赖处理"
        raise HarnessError(message) from exc

    if row.run_id != getattr(event.fact, "run_id", None):
        message = "AI 事件索引与事实所属执行不一致"
        raise HarnessError(message)
    return event
