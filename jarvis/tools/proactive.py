from __future__ import annotations

import json
from datetime import date
from typing import Any

from jarvis.tools.context import ToolContext, ToolFunction

_AUTOMATION_DEFAULTS: dict[str, tuple[str, str]] = {
    "evening_checkin": ("21:30", "Check-in serale giornaliero"),
    "weekly_report": ("20:00", "Report settimanale della domenica sera"),
    "rain_alert": ("07:30-21:30", "Allerta pioggia intelligente (prossime 2-3 ore)"),
    "study_quiz": ("13:00,17:30", "Mini-quiz di studio su WhatsApp"),
}

_ALIASES: dict[str, str] = {
    "checkin": "evening_checkin",
    "check-in": "evening_checkin",
    "checkin_serale": "evening_checkin",
    "evening_checkin": "evening_checkin",
    "report": "weekly_report",
    "report_domenicale": "weekly_report",
    "report_settimanale": "weekly_report",
    "weekly_report": "weekly_report",
    "pioggia": "rain_alert",
    "allerta_pioggia": "rain_alert",
    "rain_alert": "rain_alert",
    "quiz": "study_quiz",
    "studio": "study_quiz",
    "quiz_studio": "study_quiz",
    "study_quiz": "study_quiz",
}


def _normalize_hhmm_list(raw: str, default: str) -> str:
    if not raw.strip():
        return default
    parts: list[str] = []
    for chunk in raw.replace(";", ",").split(","):
        c = chunk.strip()
        if not c:
            continue
        if len(c) == 4 and c[1] == ":":
            c = "0" + c
        hh, mm = c.split(":")
        h_i, m_i = int(hh), int(mm)
        if not (0 <= h_i <= 23 and 0 <= m_i <= 59):
            raise ValueError(f"Orario fuori range: {c}")
        parts.append(f"{h_i:02d}:{m_i:02d}")
    return ",".join(parts) if parts else default


def _days_until_event(event_date_str: str, today: date, recurring_yearly: bool) -> int | None:
    try:
        ev = date.fromisoformat(event_date_str)
    except ValueError:
        return None
    if not recurring_yearly:
        return (ev - today).days
    # Gestisce anche il 29 febbraio sugli anni non bisestili
    for year_offset in (0, 1):
        y = today.year + year_offset
        try:
            cand = date(y, ev.month, ev.day)
        except ValueError:
            cand = date(y, 2, 28)
        diff = (cand - today).days
        if diff >= 0:
            return diff
    return None


def build_proactive_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Proattivo: scadenze/compleanni, check-in serale, report domenica e allerta pioggia."""

    def salva_scadenza(
        titolo: str,
        data_yyyy_mm_dd: str,
        tipo: str = "scadenza",
        annuale: bool = False,
        note: str = "",
    ) -> dict[str, Any]:
        """Salva un compleanno o una scadenza importante (bollo, assicurazione, revisione, abbonamento).
        Jarvis avviserà automaticamente 7 giorni prima e la mattina stessa!

        Args:
            titolo: Descrizione (es. "Compleanno Luca", "Bollo auto", "Assicurazione auto").
            data_yyyy_mm_dd: Data in formato YYYY-MM-DD (es. "2026-12-15").
            tipo: "compleanno" oppure "scadenza".
            annuale: True se si ripete ogni anno (per i compleanni è sempre True).
            note: Note opzionali (es. importo, targa, idea regalo).
        """
        try:
            date.fromisoformat(data_yyyy_mm_dd.strip())
        except ValueError:
            return {"ok": False, "errore": f"Data non valida: '{data_yyyy_mm_dd}'. Usa formato YYYY-MM-DD."}

        saved = ctx.storage.add_important_date(
            user_id=ctx.user_id,
            channel=ctx.channel,
            title=titolo,
            event_date=data_yyyy_mm_dd.strip(),
            kind=tipo,
            recurring_yearly=bool(annuale),
            notes=note,
        )
        return {"ok": True, **saved, "avvisi": "7 giorni prima e la mattina stessa alle 09:00"}

    def lista_scadenze() -> dict[str, Any]:
        """Elenca tutti i compleanni e le scadenze importanti salvate con i giorni mancanti."""
        today = ctx.now().date()
        rows = ctx.storage.list_important_dates(user_id=ctx.user_id)
        items = []
        for r in rows:
            rec = bool(r["recurring_yearly"])
            days_left = _days_until_event(str(r["event_date"]), today, rec)
            items.append(
                {
                    "id": int(r["id"]),
                    "titolo": str(r["title"]),
                    "tipo": str(r["kind"]),
                    "data": str(r["event_date"]),
                    "annuale": rec,
                    "giorni_mancanti": days_left,
                    "note": str(r.get("notes") or ""),
                }
            )
        items.sort(key=lambda x: (99999 if x["giorni_mancanti"] is None else x["giorni_mancanti"]))
        return {"ok": True, "totale": len(items), "scadenze": items}

    def elimina_scadenza(scadenza_id: int) -> dict[str, Any]:
        """Elimina un compleanno o una scadenza tramite il suo ID numerico.

        Args:
            scadenza_id: ID numerico della scadenza da rimuovere.
        """
        ok = ctx.storage.delete_important_date(date_id=int(scadenza_id), user_id=ctx.user_id)
        if not ok:
            return {"ok": False, "errore": f"Scadenza #{scadenza_id} non trovata."}
        return {"ok": True, "id": int(scadenza_id), "stato": "eliminata"}

    def salva_checkin_giornaliero(
        studiato: bool = False,
        allenato: bool = False,
        riassunto: str = "",
    ) -> dict[str, Any]:
        """Registra il check-in della giornata di oggi (usato quando l'utente racconta com'è andata la giornata).

        Args:
            studiato: True se l'utente oggi ha studiato.
            allenato: True se l'utente oggi si è allenato / andato in palestra.
            riassunto: Breve nota su com'è andata la giornata.
        """
        today_str = ctx.now().strftime("%Y-%m-%d")
        saved = ctx.storage.upsert_daily_log(
            user_id=ctx.user_id,
            log_date=today_str,
            studied=bool(studiato),
            worked_out=bool(allenato),
            summary=riassunto,
        )
        return {"ok": True, **saved}

    def imposta_automazione(
        tipo: str,
        attivo: bool = True,
        orario: str = "",
        citta: str = "",
    ) -> dict[str, Any]:
        """Attiva, modifica o disattiva uno o tutti i messaggi automatici proattivi di Jarvis.

        Args:
            tipo: "checkin_serale", "report_domenicale", "allerta_pioggia", "quiz_studio", oppure "tutte".
            attivo: True per attivare, False per disattivare.
            orario: Orario opzionale in formato HH:MM (per quiz_studio anche multipli es. "13:00,17:30").
            citta: Città per l'allerta pioggia (se vuota usa la città memorizzata).
        """
        key = tipo.strip().lower()
        targets: list[str]
        if key in {"tutte", "tutto", "all"}:
            targets = ["evening_checkin", "weekly_report", "rain_alert", "study_quiz"]
        else:
            mapped = _ALIASES.get(key)
            if not mapped:
                return {
                    "ok": False,
                    "errore": (
                        f"Tipo '{tipo}' non riconosciuto. Usa: checkin_serale, report_domenicale, "
                        "allerta_pioggia, quiz_studio oppure tutte."
                    ),
                }
            targets = [mapped]

        chosen_city = citta.strip()
        if not chosen_city:
            prefs = ctx.storage.get_preferences(user_id=ctx.user_id)
            chosen_city = prefs.get("citta", "") or ctx.settings.default_city
        if chosen_city:
            ctx.storage.set_preference(user_id=ctx.user_id, key="citta", value=chosen_city)

        updated_list: list[dict[str, Any]] = []
        for kind in targets:
            default_time, label = _AUTOMATION_DEFAULTS[kind]
            cfg_dict: dict[str, Any] = {}
            sched = default_time

            if kind == "rain_alert":
                if attivo and not chosen_city:
                    return {
                        "ok": False,
                        "errore": "Dimmi anche la tua città per attivare l'allerta pioggia intelligente!",
                    }
                cfg_dict = {"city": chosen_city, "min_prob": 60}
                sched = default_time
            else:
                try:
                    sched = _normalize_hhmm_list(orario if len(targets) == 1 else "", default_time)
                except ValueError as exc:
                    return {"ok": False, "errore": str(exc)}

            res = ctx.storage.upsert_automation(
                user_id=ctx.user_id,
                kind=kind,
                channel=ctx.channel,
                enabled=bool(attivo),
                schedule_time=sched,
                config_json=json.dumps(cfg_dict, ensure_ascii=False),
            )
            updated_list.append({"nome": label, **res})

        return {"ok": True, "aggiornate": updated_list}

    def stato_automazioni() -> dict[str, Any]:
        """Mostra lo stato di tutte le automazioni proattive attive/disattive per l'utente."""
        rows = ctx.storage.list_automations(user_id=ctx.user_id)
        by_kind = {str(r["kind"]): r for r in rows}
        items = []
        for kind, (default_time, label) in _AUTOMATION_DEFAULTS.items():
            row = by_kind.get(kind)
            items.append(
                {
                    "tipo": kind,
                    "nome": label,
                    "attivo": bool(row["enabled"]) if row else False,
                    "orario": str(row["schedule_time"]) if row else default_time,
                }
            )
        return {"ok": True, "automazioni": items}

    return [
        salva_scadenza,
        lista_scadenze,
        elimina_scadenza,
        salva_checkin_giornaliero,
        imposta_automazione,
        stato_automazioni,
    ]
