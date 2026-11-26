"""Exercise fixed reminder commands through the native WebChat lifecycle."""

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx

from apeiria import config, db
from apeiria.admin import set_password

PASSWORD = "reminders-native-test-password"


def test_reminder_commands_use_the_committed_human_source(
    tmp_path, native_server
) -> None:
    """Create, list and cancel reminders without enabling Harness."""
    config.initialize(tmp_path / "data/config.yaml")
    set_password(tmp_path / "data/admin.json", "admin", PASSWORD, create=True)
    db.initialize(tmp_path / "data/apeiria.db")
    due = (datetime.now(UTC) + timedelta(minutes=15)).isoformat(timespec="seconds")

    with (
        native_server(tmp_path) as address,
        httpx.Client(base_url=address, timeout=5) as client,
    ):
        client.post(
            "/api/auth/login",
            json={"username": "admin", "password": PASSWORD},
        ).raise_for_status()
        created = client.post(
            "/api/webchat/conversations",
            json={"id": "reminder", "name": "Reminder"},
        )
        created.raise_for_status()
        channel_id = created.json()["channel_id"]

        def send(text: str) -> list[dict]:
            """Submit one native command and await its durable reply."""
            client.post(
                "/api/webchat/send",
                json={
                    "conversation_id": "reminder",
                    "request_id": str(uuid4()),
                    "text": text,
                },
            ).raise_for_status()
            deadline = time.monotonic() + 5
            history: list[dict] = []
            while time.monotonic() < deadline:
                history = client.get(
                    "/api/messages/history", params={"channel_id": channel_id}
                ).json()
                if len(history) >= 2 and history[-1]["direction"] == "out":
                    return history
                time.sleep(0.02)
            return history

        history = send(f"/remind add {due} Check the meeting room")
        assert "已创建提醒" in history[-1]["text"], history
        with sqlite3.connect(tmp_path / "data/apeiria.db") as connection:
            task_id, state, channel, creator = connection.execute(
                "SELECT id, state, channel_id, creator FROM reminder_tasks"
            ).fetchone()
        assert state == "scheduled"
        assert channel == channel_id
        assert creator == "reminder"

        history = send("/remind list")
        assert task_id in history[-1]["text"], history
        history = send(f"/remind cancel {task_id}")
        assert "已取消提醒" in history[-1]["text"], history
        with sqlite3.connect(tmp_path / "data/apeiria.db") as connection:
            occurrence_state = connection.execute(
                "SELECT state FROM reminder_occurrences WHERE task_id = ?",
                (task_id,),
            ).fetchone()[0]
        assert occurrence_state == "cancelled"
