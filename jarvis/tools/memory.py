from __future__ import annotations

from typing import Any

from jarvis.tools.context import ToolContext, ToolFunction


def build_memory_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Memoria: permette a Jarvis di ricordare abitudini e preferenze dell'utente."""

    def salva_preferenza(chiave: str, valore: str) -> dict[str, Any]:
        """Salva una preferenza o abitudine ricorrente dell'utente per il futuro.

        Args:
            chiave: Nome breve della preferenza (es. "orario_palestra", "orario_studio", "citta").
            valore: Valore da ricordare (es. "19:30", "15:00", "Milano").
        """
        ctx.storage.set_preference(user_id=ctx.user_id, key=chiave, value=valore)
        return {"ok": True, "chiave": chiave.strip().lower(), "valore": valore.strip()}

    def leggi_preferenze() -> dict[str, Any]:
        """Restituisce tutte le preferenze e abitudini memorizzate per l'utente."""
        prefs = ctx.storage.get_preferences(user_id=ctx.user_id)
        return {"ok": True, "preferenze": prefs}

    return [salva_preferenza, leggi_preferenze]
