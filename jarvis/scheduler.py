from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from jarvis.channels.base import Channel, format_reminder_text
from jarvis.storage import Storage

logger = logging.getLogger(__name__)

_WEEKDAY_MAP: dict[str, int] = {
    "mon": 0, "lun": 0, "lunedì": 0, "lunedi": 0,
    "tue": 1, "mar": 1, "martedì": 1, "martedi": 1,
    "wed": 2, "mer": 2, "mercoledì": 2, "mercoledi": 2,
    "thu": 3, "gio": 3, "giovedì": 3, "giovedi": 3,
    "fri": 4, "ven": 4, "venerdì": 4, "venerdi": 4,
    "sat": 5, "sab": 5, "sabato": 5,
    "sun": 6, "dom": 6, "domenica": 6,
}


def _parse_hhmm(value: str, fallback: time) -> time:
    try:
        parts = value.strip().split(":")
        return time(hour=int(parts[0]), minute=int(parts[1]))
    except Exception:
        return fallback


def compute_next_reminder_slot(
    now_local: datetime,
    interval_minutes: int,
    *,
    quiet_start: str = "22:30",
    quiet_end: str = "08:30",
) -> datetime:
    """Calcola il prossimo invio di un promemoria persistente evitando la fascia notturna."""
    candidate = now_local + timedelta(minutes=max(1, interval_minutes))
    q_start = _parse_hhmm(quiet_start, time(22, 30))
    q_end = _parse_hhmm(quiet_end, time(8, 30))

    cand_t = candidate.time()
    if q_start > q_end:
        if cand_t >= q_start:
            next_day = candidate.date() + timedelta(days=1)
            candidate = datetime.combine(next_day, q_end, tzinfo=candidate.tzinfo)
        elif cand_t < q_end:
            candidate = datetime.combine(candidate.date(), q_end, tzinfo=candidate.tzinfo)
    elif q_start < q_end:
        if q_start <= cand_t < q_end:
            candidate = datetime.combine(candidate.date(), q_end, tzinfo=candidate.tzinfo)

    return candidate


def compute_next_recurring_slot(
    scheduled_local: datetime,
    now_local: datetime,
    recurrence: str,
) -> datetime | None:
    """Calcola la prossima occorrenza di un promemoria ricorrente (daily, weekdays, weekly:mon,thu)."""
    rec = (recurrence or "").strip().lower()
    if not rec:
        return None

    target_time = scheduled_local.time().replace(second=0, microsecond=0)
    allowed_days: set[int]
    if rec == "daily":
        allowed_days = {0, 1, 2, 3, 4, 5, 6}
    elif rec == "weekdays":
        allowed_days = {0, 1, 2, 3, 4}
    elif rec.startswith("weekly:"):
        raw = rec[len("weekly:") :]
        parsed = {_WEEKDAY_MAP[p.strip()] for p in raw.split(",") if p.strip() in _WEEKDAY_MAP}
        if not parsed:
            return None
        allowed_days = parsed
    else:
        return None

    base_date = max(scheduled_local.date(), now_local.date())
    for delta in range(0, 15):
        cand_date = base_date + timedelta(days=delta)
        if cand_date.weekday() not in allowed_days:
            continue
        cand_dt = datetime.combine(cand_date, target_time, tzinfo=now_local.tzinfo)
        if cand_dt > now_local + timedelta(seconds=30):
            return cand_dt
    return None


def _days_until(event_date_str: str, today: date, recurring_yearly: bool) -> tuple[int | None, str]:
    """Restituisce (giorni_mancanti, anno_occorrenza_str)."""
    try:
        ev = date.fromisoformat(event_date_str)
    except ValueError:
        return None, ""
    if not recurring_yearly:
        return (ev - today).days, str(ev.year)
    for offset in (0, 1):
        y = today.year + offset
        try:
            cand = date(y, ev.month, ev.day)
        except ValueError:
            cand = date(y, 2, 28)
        diff = (cand - today).days
        if diff >= 0:
            return diff, str(y)
    return None, ""


class ReminderScheduler:
    """Motore proattivo di Jarvis: promemoria, briefing, scadenze, check-in, report domenica, pioggia e quiz studio."""

    def __init__(
        self,
        *,
        storage: Storage,
        channels: dict[str, Channel],
        brain: Any | None = None,
        poll_seconds: int = 15,
        timezone_name: str = "Europe/Rome",
        quiet_hours_start: str = "22:30",
        quiet_hours_end: str = "08:30",
    ) -> None:
        self.storage = storage
        self.channels = channels
        self.brain = brain
        self.poll_seconds = max(5, poll_seconds)
        self.tz = ZoneInfo(timezone_name)
        self.quiet_hours_start = quiet_hours_start
        self.quiet_hours_end = quiet_hours_end
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._rain_last_checked: dict[str, float] = {}

    async def _send_proactive(self, *, user_id: str, channel_name: str, text: str) -> bool:
        channel = self.channels.get(channel_name)
        if channel is None:
            return False
        await channel.send_text(user_id, text)
        if channel_name != "web":
            self.storage.add_message(user_id=user_id, channel=channel_name, role="reminder", content=text)
        return True

    # ------------------------------------------------------------------
    # 1. Briefing mattutino giornaliero
    # ------------------------------------------------------------------

    async def process_due_briefings(self) -> int:
        from jarvis.tools.weather import fetch_weather_summary

        now_local = datetime.now(timezone.utc).astimezone(self.tz)
        today_str = now_local.strftime("%Y-%m-%d")
        now_hhmm = now_local.strftime("%H:%M")

        sent_count = 0
        for b in self.storage.get_enabled_briefings():
            if b.last_sent_date == today_str or now_hhmm < b.send_time:
                continue
            if b.channel not in self.channels:
                continue
            if not self.storage.claim_briefing_for_date(user_id=b.user_id, date_str=today_str):
                continue

            try:
                weather = await asyncio.to_thread(fetch_weather_summary, b.city)
                active_rems = self.storage.list_active_reminders(user_id=b.user_id, limit=15)
                shop_items = self.storage.get_list_items(user_id=b.user_id, list_name="spesa")

                lines = [f"☀️ *Buongiorno!* Ecco il tuo briefing del {now_local.strftime('%d/%m/%Y')}:"]
                if weather.get("ok"):
                    adesso = weather["adesso"]
                    oggi = (weather.get("previsioni") or [{}])[0]
                    lines.append(
                        f"\n🌤️ *Meteo {weather['citta']}*: {adesso.get('condizione')}, "
                        f"{adesso.get('temperatura_c')}°C "
                        f"(oggi {oggi.get('min_c')}°–{oggi.get('max_c')}°C, pioggia {oggi.get('prob_pioggia_pct')}%)"
                    )

                if active_rems:
                    lines.append("\n📌 *Promemoria attivi:*")
                    for rem in active_rems[:8]:
                        try:
                            dt = datetime.fromisoformat(rem.remind_at).astimezone(self.tz)
                            when = dt.strftime("%d/%m %H:%M")
                        except ValueError:
                            when = rem.remind_at
                        lines.append(f"• {rem.title} ({when})")
                else:
                    lines.append("\n📌 Nessun promemoria in sospeso per ora.")

                if shop_items:
                    lines.append(f"\n🛒 *Lista spesa:* {len(shop_items)} elementi in lista.")

                await self._send_proactive(user_id=b.user_id, channel_name=b.channel, text="\n".join(lines))
                sent_count += 1
                logger.info("Briefing mattutino inviato a %s via %s", b.user_id, b.channel)
            except Exception:
                logger.exception("Errore invio briefing mattutino per %s", b.user_id)

        return sent_count

    # ------------------------------------------------------------------
    # 2. Scadenze & Compleanni (7 giorni prima e mattina stessa alle 09:00)
    # ------------------------------------------------------------------

    async def process_due_important_dates(self, *, now_local: datetime | None = None) -> int:
        now = now_local or datetime.now(timezone.utc).astimezone(self.tz)
        if now.strftime("%H:%M") < "09:00":
            return 0

        today = now.date()
        sent = 0
        for row in self.storage.list_important_dates():
            rec = bool(row["recurring_yearly"])
            days_left, year_key = _days_until(str(row["event_date"]), today, rec)
            if days_left not in (0, 7) or not year_key:
                continue

            alert_type = "0d" if days_left == 0 else "7d"
            col_key = "last_warned_0d_year" if alert_type == "0d" else "last_warned_7d_year"
            if str(row.get(col_key) or "") == year_key:
                continue
            if not self.storage.claim_important_date_alert(
                date_id=int(row["id"]),
                alert_type=alert_type,
                year_key=year_key,
            ):
                continue

            title = str(row["title"])
            kind = str(row["kind"])
            notes = str(row.get("notes") or "")
            note_line = f"\n📝 Note: {notes}" if notes else ""

            if kind == "compleanno":
                if days_left == 7:
                    msg = (
                        f"🎂 *Tra 7 giorni è: {title}* ({row['event_date']})!{note_line}\n\n"
                        "Hai ancora una settimana per pensare a un regalo o organizzarti."
                    )
                else:
                    msg = (
                        f"🎉 *Oggi è: {title}!*{note_line}\n\n"
                        "💡 *Idea auguri pronta da copiare:*\n"
                        "Tantissimi auguri di buon compleanno! Spero tu stia passando una giornata fantastica 🎉🎂"
                    )
            else:
                if days_left == 7:
                    msg = f"📅 *Scadenza tra 7 giorni:* {title} ({row['event_date']}){note_line}"
                else:
                    msg = f"🚨 *Scadenza OGGI:* {title}!{note_line}\nNon dimenticarla!"

            try:
                if await self._send_proactive(
                    user_id=str(row["user_id"]),
                    channel_name=str(row["channel"]),
                    text=msg,
                ):
                    sent += 1
                    logger.info("Avviso scadenza/compleanno (%s) inviato per #%s", alert_type, row["id"])
            except Exception:
                logger.exception("Errore invio avviso scadenza #%s", row["id"])

        return sent

    # ------------------------------------------------------------------
    # 3. Automazioni Proattive (Check-in, Report domenica, Pioggia, Quiz Studio)
    # ------------------------------------------------------------------

    def _build_weekly_report(self, *, user_id: str, now_local: datetime) -> str:
        since_dt = now_local - timedelta(days=7)
        since_date = since_dt.strftime("%Y-%m-%d")
        since_iso = since_dt.astimezone(timezone.utc).isoformat()

        logs = self.storage.list_daily_logs_since(user_id=user_id, since_date=since_date)
        studied_days = sum(1 for l in logs if int(l.get("studied") or 0) > 0)
        workout_days = sum(1 for l in logs if int(l.get("worked_out") or 0) > 0)

        expenses = self.storage.list_expenses_since(user_id=user_id, since_ts=since_dt.timestamp())
        total_spent = round(sum(float(e["importo"]) for e in expenses), 2)
        by_cat: dict[str, float] = defaultdict(float)
        for e in expenses:
            by_cat[str(e["categoria"])] += float(e["importo"])
        top_cats = sorted(by_cat.items(), key=lambda kv: -kv[1])[:4]

        rem_counts = self.storage.count_reminders_by_status_since(user_id=user_id, since_iso=since_iso)
        completed_rems = rem_counts.get("completed", 0)
        open_rems = len(self.storage.list_active_reminders(user_id=user_id))

        topics = self.storage.list_study_topics(user_id=user_id, only_active=True)
        quiz_ok = sum(int(t["correct_count"]) for t in topics)
        quiz_err = sum(int(t["wrong_count"]) for t in topics)

        lines = [f"📊 *Report della settimana — Jarvis* ({since_dt.strftime('%d/%m')}–{now_local.strftime('%d/%m')})"]
        lines.append(
            f"\n🎯 *Costanza (check-in registrati: {len(logs)}/7):*\n"
            f"• Giorni di studio: *{studied_days}*\n"
            f"• Giorni di allenamento: *{workout_days}*"
        )
        if total_spent > 0:
            cats_str = ", ".join(f"{c}: {v:.2f}€" for c, v in top_cats)
            lines.append(f"\n💸 *Spese settimana:* *{total_spent:.2f}€* ({len(expenses)} voci)\n• {cats_str}")
        else:
            lines.append("\n💸 *Spese settimana:* nessuna spesa registrata.")

        lines.append(f"\n✅ *Promemoria:* {completed_rems} completati, {open_rems} ancora attivi.")
        if quiz_ok + quiz_err > 0:
            lines.append(f"📚 *Coach di Studio:* {quiz_ok} risposte corrette, {quiz_err} da ripassare.")

        lines.append("\nPronto a spaccare la prossima settimana? Dimmi se vuoi programmare qualcosa per domani!")
        return "\n".join(lines)

    async def process_due_automations(self, *, now_local: datetime | None = None) -> int:
        from jarvis.tools.weather import check_upcoming_rain

        now = now_local or datetime.now(timezone.utc).astimezone(self.tz)
        today_str = now.strftime("%Y-%m-%d")
        now_hhmm = now.strftime("%H:%M")
        week_key = now.strftime("%G-W%V")
        now_ts = now.timestamp()

        sent = 0
        for auto in self.storage.list_automations(only_enabled=True):
            user_id = str(auto["user_id"])
            kind = str(auto["kind"])
            channel = str(auto["channel"])
            sched = str(auto.get("schedule_time") or "")
            last_run_key = str(auto.get("last_run_key") or "")

            if channel not in self.channels:
                continue

            # --- A. Check-in serale ---
            if kind == "evening_checkin":
                target = sched or "21:30"
                if last_run_key == today_str or now_hhmm < target:
                    continue
                if not self.storage.claim_automation_run(user_id=user_id, kind=kind, run_key=today_str):
                    continue
                msg = (
                    "🌙 *Check-in serale — Jarvis*\n\n"
                    "Com'è andata oggi? Sei riuscito a studiare o allenarti? "
                    "Mandami un messaggio o un vocale veloce di 10 secondi e aggiorno il diario + preparo i promemoria di domani!"
                )
                try:
                    await self._send_proactive(user_id=user_id, channel_name=channel, text=msg)
                    sent += 1
                except Exception:
                    logger.exception("Errore invio check-in serale per %s", user_id)

            # --- B. Report della domenica sera ---
            elif kind == "weekly_report":
                target = sched or "20:00"
                if now.weekday() != 6 or last_run_key == week_key or now_hhmm < target:
                    continue
                if not self.storage.claim_automation_run(user_id=user_id, kind=kind, run_key=week_key):
                    continue
                try:
                    report = self._build_weekly_report(user_id=user_id, now_local=now)
                    await self._send_proactive(user_id=user_id, channel_name=channel, text=report)
                    sent += 1
                except Exception:
                    logger.exception("Errore invio report domenicale per %s", user_id)

            # --- C. Allerta pioggia intelligente (solo giorno, check max ogni 30 min, cooldown 4 ore) ---
            elif kind == "rain_alert":
                if not ("07:30" <= now_hhmm <= "21:30"):
                    continue
                try:
                    last_alert_ts = float(last_run_key) if last_run_key else 0.0
                except ValueError:
                    last_alert_ts = 0.0
                if now_ts - last_alert_ts < 4 * 3600:
                    continue
                if now_ts - self._rain_last_checked.get(user_id, 0.0) < 30 * 60:
                    continue
                self._rain_last_checked[user_id] = now_ts

                try:
                    cfg_data = json.loads(str(auto.get("config_json") or "{}"))
                except json.JSONDecodeError:
                    cfg_data = {}
                city = str(cfg_data.get("city") or "").strip()
                min_prob = int(cfg_data.get("min_prob") or 60)
                if not city:
                    continue

                rain = await asyncio.to_thread(check_upcoming_rain, city, hours_ahead=3, min_prob=min_prob)
                if not rain.get("rain_expected"):
                    continue

                run_key = str(int(now_ts))
                if not self.storage.claim_automation_run(user_id=user_id, kind=kind, run_key=run_key):
                    continue
                msg = (
                    f"☔ *Allerta pioggia a {rain['citta']}!*\n\n"
                    f"Verso le *{rain['ora']}* è prevista *{rain['condizione'].lower()}* "
                    f"(probabilità {rain['prob_pct']}%, ~{rain['mm']} mm).\n"
                    "Prendi l'ombrello prima di uscire!"
                )
                try:
                    await self._send_proactive(user_id=user_id, channel_name=channel, text=msg)
                    sent += 1
                except Exception:
                    logger.exception("Errore invio allerta pioggia per %s", user_id)

            # --- D. Coach di Studio (Mini-Quiz proattivi negli slot configurati) ---
            elif kind == "study_quiz":
                slots = [s.strip() for s in (sched or "13:00,17:30").split(",") if s.strip()]
                due_slot = ""
                for slot in sorted(slots):
                    # Attiva lo slot entro una finestra di 45 minuti dall'orario previsto
                    slot_t = _parse_hhmm(slot, time(13, 0))
                    slot_dt = datetime.combine(now.date(), slot_t, tzinfo=now.tzinfo)
                    if slot_dt <= now <= slot_dt + timedelta(minutes=45):
                        due_slot = slot
                        break
                if not due_slot:
                    continue

                run_key = f"{today_str}@{due_slot}"
                if last_run_key == run_key:
                    continue

                topics = self.storage.list_study_topics(user_id=user_id, only_active=True)
                if not topics:
                    continue

                if not self.storage.claim_automation_run(user_id=user_id, kind=kind, run_key=run_key):
                    continue

                chosen = topics[0]
                topic_id = int(chosen["id"])
                topic_name = str(chosen["topic"])
                topic_notes = str(chosen.get("notes") or "")

                try:
                    if self.brain is not None:
                        question = await self.brain.generate_study_quiz(topic_name, topic_notes)
                    else:
                        question = f"Spiegami in 2 righe i punti chiave di *{topic_name}*!"
                    self.storage.mark_study_topic_asked(topic_id=topic_id)
                    msg = f"📚 *Mini-Quiz Jarvis* (Argomento #{topic_id}: *{topic_name}*)\n\n{question}"
                    await self._send_proactive(user_id=user_id, channel_name=channel, text=msg)
                    sent += 1
                except Exception:
                    logger.exception("Errore invio quiz di studio per %s", user_id)

        return sent

    # ------------------------------------------------------------------
    # Ciclo principale (chiamato sia dal loop interno sia da /api/cron/tick)
    # ------------------------------------------------------------------

    async def process_due_reminders(self) -> dict[str, int]:
        now_utc = datetime.now(timezone.utc)
        now_local = now_utc.astimezone(self.tz)
        due = self.storage.claim_due_reminders(now_utc.timestamp())
        sent = 0
        failed = 0

        for reminder in due:
            channel = self.channels.get(reminder.channel)
            if channel is None:
                err = f"Canale sconosciuto: {reminder.channel}"
                logger.error("Promemoria #%s fallito: %s", reminder.id, err)
                self.storage.mark_reminder_failed(reminder.id, err)
                failed += 1
                continue

            attempt = reminder.reminder_count + 1
            try:
                await channel.send_reminder(
                    reminder.user_id,
                    reminder.title,
                    repeat_interval_minutes=reminder.repeat_interval_minutes,
                    attempt=attempt,
                )

                if reminder.channel != "web":
                    summary = format_reminder_text(
                        reminder.title,
                        repeat_interval_minutes=reminder.repeat_interval_minutes,
                        attempt=attempt,
                        markdown=False,
                    )
                    self.storage.add_message(
                        user_id=reminder.user_id,
                        channel=reminder.channel,
                        role="reminder",
                        content=summary,
                    )

                if reminder.recurrence:
                    try:
                        sched_dt = datetime.fromisoformat(reminder.remind_at).astimezone(self.tz)
                    except ValueError:
                        sched_dt = now_local
                    next_dt = compute_next_recurring_slot(sched_dt, now_local, reminder.recurrence)
                    if next_dt is not None:
                        self.storage.reschedule_persistent_reminder(
                            reminder_id=reminder.id,
                            next_remind_at_iso=next_dt.isoformat(),
                            next_remind_at_ts=next_dt.timestamp(),
                        )
                    else:
                        self.storage.mark_reminder_awaiting_confirmation(reminder.id)
                elif reminder.repeat_interval_minutes > 0:
                    next_dt = compute_next_reminder_slot(
                        now_local,
                        reminder.repeat_interval_minutes,
                        quiet_start=self.quiet_hours_start,
                        quiet_end=self.quiet_hours_end,
                    )
                    self.storage.reschedule_persistent_reminder(
                        reminder_id=reminder.id,
                        next_remind_at_iso=next_dt.isoformat(),
                        next_remind_at_ts=next_dt.timestamp(),
                    )
                else:
                    self.storage.mark_reminder_awaiting_confirmation(reminder.id)
                sent += 1
            except Exception as exc:
                logger.exception("Errore invio promemoria #%s", reminder.id)
                self.storage.mark_reminder_failed(reminder.id, str(exc))
                failed += 1

        briefings_sent = await self.process_due_briefings()
        dates_alerted = await self.process_due_important_dates(now_local=now_local)
        automations_sent = await self.process_due_automations(now_local=now_local)
        return {
            "checked": len(due),
            "sent": sent,
            "failed": failed,
            "briefings": briefings_sent,
            "dates_alerted": dates_alerted,
            "automations_sent": automations_sent,
        }

    async def _loop(self) -> None:
        logger.info("Scheduler interno di Jarvis avviato (controllo ogni %ss)", self.poll_seconds)
        while not self._stop_event.is_set():
            try:
                await self.process_due_reminders()
            except Exception:
                logger.exception("Errore nel ciclo dello scheduler")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                pass
        logger.info("Scheduler interno di Jarvis arrestato.")

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="jarvis-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
