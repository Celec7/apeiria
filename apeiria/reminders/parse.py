"""Parse reminder timestamps at the command boundary."""

from datetime import UTC, datetime

from apeiria.reminders.types import ReminderError

__all__ = ["parse_due_at"]


def parse_due_at(value: str) -> int:
    """Parse an ISO-8601 timestamp with an explicit UTC offset."""
    try:
        due = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ReminderError("时间格式应为带时区的 ISO-8601 时间。") from exc  # noqa: TRY003
    if due.tzinfo is None or due.utcoffset() is None:
        raise ReminderError("提醒时间必须明确包含时区偏移。")
    return int(due.astimezone(UTC).timestamp() * 1000)
