from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from jarvis.tools.context import ToolContext, ToolFunction


def build_expense_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Spese: registra spese al volo e produce riepiloghi per periodo e categoria."""

    def registra_spesa(importo: float, categoria: str, descrizione: str = "") -> dict[str, Any]:
        """Registra una spesa dell'utente (es. benzina, ristorante, spesa, bollette, palestra).

        Args:
            importo: Importo in euro (es. 45.50).
            categoria: Categoria breve (es. "benzina", "cibo", "spesa", "uscite", "casa", "altro").
            descrizione: Nota opzionale sulla spesa (es. "Pieno Eni", "Cena pizzeria").
        """
        val = float(importo)
        if val <= 0:
            return {"ok": False, "errore": "L'importo deve essere maggiore di zero."}
        now = ctx.now()
        saved = ctx.storage.add_expense(
            user_id=ctx.user_id,
            amount=val,
            category=categoria,
            description=descrizione or categoria,
            spent_at_iso=now.isoformat(),
            spent_ts=now.timestamp(),
        )
        return {"ok": True, **saved, "data": now.strftime("%d/%m/%Y %H:%M")}

    def riepilogo_spese(periodo: str = "mese") -> dict[str, Any]:
        """Calcola il riepilogo delle spese per categoria in un periodo.

        Args:
            periodo: "oggi", "settimana", "mese" (default) oppure "tutto".
        """
        now = ctx.now()
        p = (periodo or "mese").strip().lower()
        if p == "oggi":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        elif p == "settimana":
            start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        elif p == "tutto":
            start = now.replace(year=2000, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            p = "mese"
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        items = ctx.storage.list_expenses_since(user_id=ctx.user_id, since_ts=start.timestamp())
        by_cat: dict[str, float] = defaultdict(float)
        total = 0.0
        for item in items:
            amt = float(item["importo"])
            total += amt
            by_cat[item["categoria"]] += amt

        breakdown = {k: round(v, 2) for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])}
        return {
            "ok": True,
            "periodo": p,
            "totale_euro": round(total, 2),
            "numero_spese": len(items),
            "per_categoria": breakdown,
            "ultime_spese": items[:10],
        }

    return [registra_spesa, riepilogo_spese]
