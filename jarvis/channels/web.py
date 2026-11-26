from __future__ import annotations

from jarvis.channels.base import Channel, format_reminder_text
from jarvis.storage import Storage


class WebChannel(Channel):
    """Canale Web locale/cloud: consegna i messaggi e i promemoria nella chat web di Jarvis."""

    name = "web"

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def send_text(self, user_id: str, text: str) -> None:
        self.storage.add_message(user_id=user_id, channel=self.name, role="assistant", content=text)

    async def send_reminder(
        self,
        user_id: str,
        title: str,
        *,
        repeat_interval_minutes: int = 0,
        attempt: int = 1,
    ) -> None:
        content = format_reminder_text(
            title,
            repeat_interval_minutes=repeat_interval_minutes,
            attempt=attempt,
            markdown=False,
        )
        self.storage.add_message(
            user_id=user_id,
            channel=self.name,
            role="reminder",
            content=content,
        )
