from __future__ import annotations

from typing import Any

from jarvis.scheduler import compute_next_reminder_slot
from jarvis.tools.context import ToolContext, ToolFunction


def build_reminder_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Promemoria: orario fisso (con conferma), ricorrenti (giornalieri/settimanali) e persistenti."""

    def crea_promemoria(
        testo: str,
        data_ora_iso: str = "",
        ripeti_ogni_minuti: int = 0,
        ricorrenza: str = "",
    ) -> dict[str, Any]:
        """Crea e programma un nuovo promemoria per l'utente.

        Args:
            testo: Cosa ricordare (chiaro e conciso, es. "Bere tanto", "Palestra", "Vitamine").
            data_ora_iso: Data e ora esatte in formato ISO 8601 nel fuso orario locale
                (es. "2026-11-25T19:30:00+01:00"). LASCIA VUOTO ("") se l'utente NON ha specificato un orario:
                in quel caso diventa persistente (si ripete finché non risponde 'fatto').
            ripeti_ogni_minuti: Intervallo in minuti per promemoria persistenti (0 per orario fisso o ricorrente).
            ricorrenza: Per promemoria ricorrenti a calendario: "" (nessuna), "daily" (ogni giorno),
                "weekdays" (lunedì-venerdì), oppure "weekly:mon,thu" (giorni specifici: mon,tue,wed,thu,fri,sat,sun).
        """
        repeat_mins = max(0, int(ripeti_ogni_minuti or 0))
        rec = (ricorrenza or "").strip().lower()
        cleaned_iso = (data_ora_iso or "").strip()

        if not cleaned_iso:
            if repeat_mins <= 0:
                repeat_mins = ctx.settings.default_repeat_minutes
            dt = compute_next_reminder_slot(
                ctx.now(),
                repeat_mins,
                quiet_start=ctx.settings.quiet_hours_start,
                quiet_end=ctx.settings.quiet_hours_end,
            )
        else:
            try:
                dt = ctx.parse_local_datetime(cleaned_iso)
            except ValueError:
                return {
                    "ok": False,
                    "errore": f"Formato data_ora_iso non valido: '{data_ora_iso}'. Usa ISO 8601, es. 2026-11-25T19:30:00.",
                }

        if rec:
            # I promemoria ricorrenti usano la ricorrenza a calendario, non il loop ogni N minuti
            repeat_mins = 0

        reminder = ctx.storage.create_reminder(
            user_id=ctx.user_id,
            channel=ctx.channel,
            title=testo,
            remind_at_iso=dt.isoformat(),
            remind_at_ts=dt.timestamp(),
            repeat_interval_minutes=repeat_mins,
            recurrence=rec,
        )

        if rec:
            modalita = f"ricorrente ({rec})"
        elif repeat_mins > 0:
            modalita = "persistente_fino_a_conferma"
        else:
            modalita = "orario_fisso_con_conferma"

        return {
            "ok": True,
            "id": reminder.id,
            "testo": reminder.title,
            "modalita": modalita,
            "ricorrenza": rec,
            "ripeti_ogni_minuti": repeat_mins,
            "prossimo_avviso": dt.strftime("%d/%m/%Y %H:%M"),
            "data_ora_iso": reminder.remind_at,
        }

    def lista_promemoria() -> dict[str, Any]:
        """Elenca tutti i promemoria attivi (programmati, ricorrenti, persistenti e in attesa di conferma 'fatto')."""
        reminders = ctx.storage.list_active_reminders(user_id=ctx.user_id)
        items = []
        for rem in reminders:
            try:
                dt = ctx.parse_local_datetime(rem.remind_at)
                formatted = dt.strftime("%d/%m/%Y %H:%M")
            except ValueError:
                formatted = rem.remind_at

            if rem.status == "awaiting_confirmation":
                stato = "in_attesa_di_conferma_fatto"
            elif rem.recurrence:
                stato = f"ricorrente_{rem.recurrence}"
            elif rem.repeat_interval_minutes > 0:
                stato = f"persistente_ogni_{rem.repeat_interval_minutes}_min"
            else:
                stato = "programmato"

            items.append(
                {
                    "id": rem.id,
                    "testo": rem.title,
                    "stato": stato,
                    "avvisi_inviati": rem.reminder_count,
                    "data_ora": formatted,
                    "ripeti_ogni_minuti": rem.repeat_interval_minutes,
                    "ricorrenza": rem.recurrence,
                }
            )
        return {"ok": True, "totale": len(items), "promemoria": items}

    def completa_promemoria(promemoria_id: int) -> dict[str, Any]:
        """Segna un promemoria come COMPLETATO/FATTO (ferma i persistenti e chiude quelli in attesa di conferma).

        Args:
            promemoria_id: ID numerico del promemoria completato dall'utente.
        """
        done = ctx.storage.complete_reminder(reminder_id=int(promemoria_id), user_id=ctx.user_id)
        if not done:
            return {"ok": False, "errore": f"Promemoria #{promemoria_id} non trovato o già chiuso."}
        return {"ok": True, "id": done.id, "testo": done.title, "stato": "completato"}

    def modifica_promemoria(
        promemoria_id: int,
        nuovo_testo: str = "",
        nuova_data_ora_iso: str = "",
        nuovo_ripeti_ogni_minuti: int = -1,
        nuova_ricorrenza: str = "__KEEP__",
    ) -> dict[str, Any]:
        """Modifica testo, orario, ripetizione o ricorrenza di un promemoria attivo o in attesa di conferma.

        Args:
            promemoria_id: ID numerico del promemoria da modificare.
            nuovo_testo: Nuovo testo (lascia vuoto per non cambiarlo).
            nuova_data_ora_iso: Nuova data e ora ISO 8601 (lascia vuoto per non cambiarla).
            nuovo_ripeti_ogni_minuti: Nuovo intervallo in minuti (0 = una sola volta, >0 = persistente, -1 = non cambiare).
            nuova_ricorrenza: Nuova ricorrenza ("daily", "weekdays", "weekly:mon,thu", "" per toglierla).
        """
        new_iso: str | None = None
        new_ts: float | None = None
        if nuova_data_ora_iso.strip():
            try:
                dt = ctx.parse_local_datetime(nuova_data_ora_iso)
            except ValueError:
                return {"ok": False, "errore": f"Formato data non valido: '{nuova_data_ora_iso}'."}
            new_iso = dt.isoformat()
            new_ts = dt.timestamp()

        new_repeat = int(nuovo_ripeti_ogni_minuti) if int(nuovo_ripeti_ogni_minuti) >= 0 else None
        new_rec = None if nuova_ricorrenza == "__KEEP__" else nuova_ricorrenza

        updated = ctx.storage.update_reminder(
            reminder_id=int(promemoria_id),
            user_id=ctx.user_id,
            title=nuovo_testo.strip() or None,
            remind_at_iso=new_iso,
            remind_at_ts=new_ts,
            repeat_interval_minutes=new_repeat,
            recurrence=new_rec,
        )
        if not updated:
            return {"ok": False, "errore": f"Promemoria #{promemoria_id} non trovato o già chiuso."}

        dt_out = ctx.parse_local_datetime(updated.remind_at)
        return {
            "ok": True,
            "id": updated.id,
            "testo": updated.title,
            "data_ora": dt_out.strftime("%d/%m/%Y %H:%M"),
            "ripeti_ogni_minuti": updated.repeat_interval_minutes,
            "ricorrenza": updated.recurrence,
        }

    def elimina_promemoria(promemoria_id: int) -> dict[str, Any]:
        """Cancella/elimina un promemoria attivo o ricorrente tramite il suo ID numerico.

        Args:
            promemoria_id: ID numerico del promemoria da cancellare.
        """
        cancelled = ctx.storage.cancel_reminder(reminder_id=int(promemoria_id), user_id=ctx.user_id)
        if not cancelled:
            return {"ok": False, "errore": f"Promemoria #{promemoria_id} non trovato o già chiuso."}
        return {"ok": True, "id": int(promemoria_id), "stato": "cancellato"}

    return [crea_promemoria, lista_promemoria, completa_promemoria, modifica_promemoria, elimina_promemoria]
