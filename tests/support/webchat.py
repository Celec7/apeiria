"""Read WebChat dispatch state through the production batch endpoint."""

from httpx import Client


def dispatch_status(client: Client, message_id: int) -> str | None:
    """Return one message's claimed dispatch status, or None when unclaimed."""
    rows = client.get(
        "/api/webchat/dispatches", params={"message_ids": message_id}
    ).json()
    return rows[0]["status"] if rows else None
