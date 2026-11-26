from __future__ import annotations

from typing import Any

from jarvis.tools.context import ToolContext, ToolFunction


def build_study_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Coach di Studio: gestisce gli argomenti di studio e il punteggio dei mini-quiz."""

    def aggiungi_argomento_studio(argomento: str, appunti: str = "") -> dict[str, Any]:
        """Aggiunge un argomento che l'utente sta studiando, così Jarvis potrà mandargli mini-quiz mirati.

        Args:
            argomento: Titolo dell'argomento (es. "Transazioni SQL e proprietà ACID", "Thread in Java").
            appunti: Riassunto o dettagli chiave opzionali (anche estratti da una foto di appunti!).
        """
        saved = ctx.storage.add_study_topic(user_id=ctx.user_id, topic=argomento, notes=appunti)
        return {"ok": True, **saved}

    def lista_argomenti_studio() -> dict[str, Any]:
        """Elenca gli argomenti di studio attivi dell'utente con il punteggio dei quiz (corrette/sbagliate)."""
        topics = ctx.storage.list_study_topics(user_id=ctx.user_id, only_active=True)
        items = [
            {
                "id": int(t["id"]),
                "argomento": str(t["topic"]),
                "appunti": str(t["notes"]),
                "domande_fatte": int(t["asked_count"]),
                "corrette": int(t["correct_count"]),
                "sbagliate": int(t["wrong_count"]),
            }
            for t in topics
        ]
        return {"ok": True, "totale": len(items), "argomenti": items}

    def registra_risposta_quiz(argomento_id: int, corretta: bool) -> dict[str, Any]:
        """Registra se l'utente ha risposto bene o male a un quiz di studio, così Jarvis insiste sui punti deboli.

        Args:
            argomento_id: ID numerico dell'argomento di studio.
            corretta: True se la risposta dell'utente era corretta, False se errata o incompleta.
        """
        updated = ctx.storage.record_study_answer(
            topic_id=int(argomento_id),
            user_id=ctx.user_id,
            correct=bool(corretta),
        )
        if not updated:
            return {"ok": False, "errore": f"Argomento #{argomento_id} non trovato."}
        return {
            "ok": True,
            "id": int(updated["id"]),
            "argomento": str(updated["topic"]),
            "corrette": int(updated["correct_count"]),
            "sbagliate": int(updated["wrong_count"]),
        }

    def rimuovi_argomento_studio(argomento_id: int) -> dict[str, Any]:
        """Archivia un argomento di studio già padroneggiato così Jarvis non fa più quiz su quello.

        Args:
            argomento_id: ID numerico dell'argomento da rimuovere.
        """
        ok = ctx.storage.deactivate_study_topic(topic_id=int(argomento_id), user_id=ctx.user_id)
        if not ok:
            return {"ok": False, "errore": f"Argomento #{argomento_id} non trovato."}
        return {"ok": True, "id": int(argomento_id), "stato": "archiviato"}

    return [
        aggiungi_argomento_studio,
        lista_argomenti_studio,
        registra_risposta_quiz,
        rimuovi_argomento_studio,
    ]
