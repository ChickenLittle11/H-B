from __future__ import annotations

from abc import ABC, abstractmethod


def format_reminder_text(
    title: str,
    *,
    repeat_interval_minutes: int = 0,
    attempt: int = 1,
    markdown: bool = False,
) -> str:
    """Formatta il messaggio del promemoria in base alla modalità (persistente o ad orario fisso)."""
    bold_start = "*" if markdown else ""
    bold_end = "*" if markdown else ""
    if repeat_interval_minutes > 0:
        header = f"🔔 {bold_start}Promemoria da Jarvis{bold_end} (avviso #{attempt})"
        footer = (
            f'👉 Rispondimi {bold_start}"fatto"{bold_end} per fermarlo '
            f"(altrimenti te lo ricordo tra {repeat_interval_minutes} min)."
        )
        return f"{header}\n\n{title}\n\n{footer}"

    header = f"🔔 {bold_start}Promemoria da Jarvis{bold_end}"
    footer = f'👉 L\'hai fatto? Rispondimi {bold_start}"fatto"{bold_end} per confermare (o dimmi se vuoi spostarlo).'
    return f"{header}\n\n{title}\n\n{footer}"


class Channel(ABC):
    """Interfaccia astratta per i canali di comunicazione di Jarvis (WhatsApp, Web, Telegram, ...)."""

    name: str

    @abstractmethod
    async def send_text(self, user_id: str, text: str) -> None:
        """Invia un messaggio di testo normale all'utente."""

    async def send_reminder(
        self,
        user_id: str,
        title: str,
        *,
        repeat_interval_minutes: int = 0,
        attempt: int = 1,
    ) -> None:
        """Invia un promemoria formattato all'utente."""
        text = format_reminder_text(
            title,
            repeat_interval_minutes=repeat_interval_minutes,
            attempt=attempt,
            markdown=False,
        )
        await self.send_text(user_id, text)
