from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from jarvis.config import Settings
from jarvis.storage import Storage


@dataclass(frozen=True)
class ToolContext:
    """Contesto passato ai plugin di Jarvis per ogni richiesta utente."""

    storage: Storage
    settings: Settings
    user_id: str
    channel: str

    def now(self) -> datetime:
        return datetime.now(self.settings.timezone)

    def parse_local_datetime(self, iso_value: str) -> datetime:
        cleaned = iso_value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=self.settings.timezone)
        else:
            dt = dt.astimezone(self.settings.timezone)
        return dt


ToolFunction = Callable[..., dict[str, Any]]
ToolBuilder = Callable[[ToolContext], list[ToolFunction]]
