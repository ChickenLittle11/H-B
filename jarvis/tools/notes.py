from __future__ import annotations

from typing import Any

from jarvis.tools.context import ToolContext, ToolFunction


def build_notes_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Liste (spesa, to-do, film...) & Secondo Cervello (note ricercabili)."""

    def aggiungi_a_lista(elementi: str, lista: str = "spesa") -> dict[str, Any]:
        """Aggiunge uno o più elementi a una lista dell'utente (es. spesa, film, cose da fare).

        Args:
            elementi: Uno o più elementi separati da virgola (es. "pollo, riso, uova").
            lista: Nome della lista (default "spesa").
        """
        raw_items = [x.strip() for x in elementi.replace("\n", ",").split(",") if x.strip()]
        if not raw_items:
            return {"ok": False, "errore": "Specifica almeno un elemento da aggiungere."}
        added = ctx.storage.add_list_items(user_id=ctx.user_id, list_name=lista, items=raw_items)
        all_items = ctx.storage.get_list_items(user_id=ctx.user_id, list_name=lista)
        return {
            "ok": True,
            "lista": lista.strip().lower() or "spesa",
            "aggiunti": added,
            "totale_in_lista": len(all_items),
        }

    def leggi_lista(lista: str = "spesa") -> dict[str, Any]:
        """Legge gli elementi attivi in una lista (es. 'spesa') e mostra anche le altre liste esistenti.

        Args:
            lista: Nome della lista da leggere (default "spesa").
        """
        items = ctx.storage.get_list_items(user_id=ctx.user_id, list_name=lista)
        other_lists = ctx.storage.get_all_list_names(user_id=ctx.user_id)
        return {
            "ok": True,
            "lista": lista.strip().lower() or "spesa",
            "elementi": [i["elemento"] for i in items],
            "totale": len(items),
            "liste_attive": other_lists,
        }

    def rimuovi_da_lista(elemento: str, lista: str = "spesa") -> dict[str, Any]:
        """Rimuove (segna come comprato/fatto) un elemento da una lista.

        Args:
            elemento: Nome o parte del nome dell'elemento da rimuovere (es. "uova").
            lista: Nome della lista (default "spesa").
        """
        count = ctx.storage.remove_list_item(user_id=ctx.user_id, list_name=lista, keyword=elemento)
        if count == 0:
            return {"ok": False, "errore": f"Nessun elemento '{elemento}' trovato nella lista '{lista}'."}
        return {"ok": True, "lista": lista.strip().lower() or "spesa", "rimossi": count}

    def svuota_lista(lista: str = "spesa") -> dict[str, Any]:
        """Svuota completamente una lista (es. dopo aver fatto la spesa).

        Args:
            lista: Nome della lista da svuotare (default "spesa").
        """
        count = ctx.storage.clear_list(user_id=ctx.user_id, list_name=lista)
        return {"ok": True, "lista": lista.strip().lower() or "spesa", "elementi_rimossi": count}

    def salva_nota(titolo: str, contenuto: str) -> dict[str, Any]:
        """Salva o aggiorna una nota/informazione nel 'Secondo Cervello' dell'utente (es. codici, targhe, idee).

        Args:
            titolo: Titolo breve della nota (es. "Codice garage", "Targa auto", "Idea progetto").
            contenuto: Contenuto da memorizzare.
        """
        saved = ctx.storage.save_note(user_id=ctx.user_id, title=titolo, content=contenuto)
        return {"ok": True, **saved}

    def cerca_note(parola_chiave: str = "") -> dict[str, Any]:
        """Cerca tra le note salvate nel Secondo Cervello (lascia vuoto per vedere le ultime note).

        Args:
            parola_chiave: Parola da cercare nel titolo o nel contenuto (lascia vuoto per tutte le recenti).
        """
        notes = ctx.storage.search_notes(user_id=ctx.user_id, keyword=parola_chiave)
        return {"ok": True, "totale": len(notes), "note": notes}

    return [aggiungi_a_lista, leggi_lista, rimuovi_da_lista, svuota_lista, salva_nota, cerca_note]
