from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_REMINDER_COLS = (
    "id, user_id, channel, title, remind_at, remind_at_ts, status, "
    "created_at, sent_at, error_message, repeat_interval_minutes, reminder_count, recurrence"
)


@dataclass
class Reminder:
    id: int
    user_id: str
    channel: str
    title: str
    remind_at: str
    remind_at_ts: float
    status: str  # "pending" | "sending" | "awaiting_confirmation" | "completed" | "sent" | "cancelled" | "failed"
    created_at: str
    sent_at: str | None = None
    error_message: str | None = None
    repeat_interval_minutes: int = 0
    reminder_count: int = 0
    recurrence: str = ""  # "" | "daily" | "weekdays" | "weekly:mon,thu"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "channel": self.channel,
            "title": self.title,
            "remind_at": self.remind_at,
            "remind_at_ts": self.remind_at_ts,
            "status": self.status,
            "created_at": self.created_at,
            "sent_at": self.sent_at,
            "error_message": self.error_message,
            "repeat_interval_minutes": self.repeat_interval_minutes,
            "reminder_count": self.reminder_count,
            "recurrence": self.recurrence,
        }


@dataclass
class ChatMessage:
    id: int
    user_id: str
    channel: str
    role: str  # "user" | "assistant" | "reminder"
    content: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "channel": self.channel,
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
        }


@dataclass
class BriefingConfig:
    user_id: str
    channel: str
    city: str
    send_time: str  # "HH:MM"
    enabled: bool
    last_sent_date: str


class Storage:
    """Layer di persistenza unificato: SQLite in locale, PostgreSQL nel cloud (Neon/Supabase)."""

    def __init__(self, database_url: str = "", sqlite_path: Path | None = None) -> None:
        self.database_url = database_url.strip()
        self.sqlite_path = sqlite_path or Path("data/jarvis.db")
        self.is_postgres = bool(self.database_url)
        self._ph = "%s" if self.is_postgres else "?"

        if not self.is_postgres:
            self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)

        self._init_schema()

    def _sql(self, query: str) -> str:
        if self.is_postgres:
            return query.replace("?", "%s")
        return query

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            conn = psycopg.connect(self.database_url, row_factory=dict_row)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        else:
            conn = sqlite3.connect(self.sqlite_path, timeout=30.0)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        id_col = "SERIAL PRIMARY KEY" if self.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        statements = [
            f"""
            CREATE TABLE IF NOT EXISTS reminders (
                id {id_col},
                user_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                title TEXT NOT NULL,
                remind_at TEXT NOT NULL,
                remind_at_ts DOUBLE PRECISION NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                sent_at TEXT,
                error_message TEXT,
                repeat_interval_minutes INTEGER NOT NULL DEFAULT 0,
                reminder_count INTEGER NOT NULL DEFAULT 0,
                recurrence TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (status, remind_at_ts)",
            "CREATE INDEX IF NOT EXISTS idx_reminders_user ON reminders (user_id, status, remind_at_ts)",
            """
            CREATE TABLE IF NOT EXISTS preferences (
                user_id TEXT NOT NULL,
                pref_key TEXT NOT NULL,
                pref_value TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, pref_key)
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS messages (
                id {id_col},
                user_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_messages_user ON messages (user_id, id)",
            """
            CREATE TABLE IF NOT EXISTS processed_webhooks (
                message_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS list_items (
                id {id_col},
                user_id TEXT NOT NULL,
                list_name TEXT NOT NULL,
                item_text TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_list_items_user ON list_items (user_id, list_name, done)",
            f"""
            CREATE TABLE IF NOT EXISTS notes (
                id {id_col},
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_notes_user ON notes (user_id, updated_at)",
            f"""
            CREATE TABLE IF NOT EXISTS expenses (
                id {id_col},
                user_id TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                spent_at TEXT NOT NULL,
                spent_ts DOUBLE PRECISION NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_expenses_user ON expenses (user_id, spent_ts)",
            """
            CREATE TABLE IF NOT EXISTS briefings (
                user_id TEXT PRIMARY KEY,
                channel TEXT NOT NULL,
                city TEXT NOT NULL,
                send_time TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_sent_date TEXT NOT NULL DEFAULT ''
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS important_dates (
                id {id_col},
                user_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                title TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'scadenza',
                event_date TEXT NOT NULL,
                recurring_yearly INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                last_warned_7d_year TEXT NOT NULL DEFAULT '',
                last_warned_0d_year TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_important_dates_user ON important_dates (user_id)",
            f"""
            CREATE TABLE IF NOT EXISTS daily_logs (
                id {id_col},
                user_id TEXT NOT NULL,
                log_date TEXT NOT NULL,
                studied INTEGER NOT NULL DEFAULT 0,
                worked_out INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (user_id, log_date)
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS study_topics (
                id {id_col},
                user_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                asked_count INTEGER NOT NULL DEFAULT 0,
                correct_count INTEGER NOT NULL DEFAULT 0,
                wrong_count INTEGER NOT NULL DEFAULT 0,
                last_asked_at TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_study_topics_user ON study_topics (user_id, active)",
            """
            CREATE TABLE IF NOT EXISTS automations (
                user_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                channel TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                schedule_time TEXT NOT NULL DEFAULT '',
                config_json TEXT NOT NULL DEFAULT '{}',
                last_run_key TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (user_id, kind)
            )
            """,
        ]
        with self._connection() as conn:
            cur = conn.cursor()
            for stmt in statements:
                cur.execute(stmt)
            self._ensure_reminder_columns(cur)

    def _ensure_reminder_columns(self, cur: Any) -> None:
        """Migrazione sicura e idempotente per DB già esistenti (Neon PostgreSQL e SQLite)."""
        if self.is_postgres:
            cur.execute(
                "ALTER TABLE reminders ADD COLUMN IF NOT EXISTS repeat_interval_minutes INTEGER NOT NULL DEFAULT 0"
            )
            cur.execute(
                "ALTER TABLE reminders ADD COLUMN IF NOT EXISTS reminder_count INTEGER NOT NULL DEFAULT 0"
            )
            cur.execute(
                "ALTER TABLE reminders ADD COLUMN IF NOT EXISTS recurrence TEXT NOT NULL DEFAULT ''"
            )
        else:
            cur.execute("PRAGMA table_info(reminders)")
            existing = {row["name"] for row in cur.fetchall()}
            if "repeat_interval_minutes" not in existing:
                cur.execute("ALTER TABLE reminders ADD COLUMN repeat_interval_minutes INTEGER NOT NULL DEFAULT 0")
            if "reminder_count" not in existing:
                cur.execute("ALTER TABLE reminders ADD COLUMN reminder_count INTEGER NOT NULL DEFAULT 0")
            if "recurrence" not in existing:
                cur.execute("ALTER TABLE reminders ADD COLUMN recurrence TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _row_to_reminder(row: Any) -> Reminder:
        data = dict(row)
        return Reminder(
            id=int(data["id"]),
            user_id=str(data["user_id"]),
            channel=str(data["channel"]),
            title=str(data["title"]),
            remind_at=str(data["remind_at"]),
            remind_at_ts=float(data["remind_at_ts"]),
            status=str(data["status"]),
            created_at=str(data["created_at"]),
            sent_at=data.get("sent_at"),
            error_message=data.get("error_message"),
            repeat_interval_minutes=int(data.get("repeat_interval_minutes") or 0),
            reminder_count=int(data.get("reminder_count") or 0),
            recurrence=str(data.get("recurrence") or ""),
        )

    @staticmethod
    def _row_to_message(row: Any) -> ChatMessage:
        data = dict(row)
        return ChatMessage(
            id=int(data["id"]),
            user_id=str(data["user_id"]),
            channel=str(data["channel"]),
            role=str(data["role"]),
            content=str(data["content"]),
            created_at=str(data["created_at"]),
        )

    # ------------------------------------------------------------------
    # Promemoria (Reminders)
    # ------------------------------------------------------------------

    def create_reminder(
        self,
        *,
        user_id: str,
        channel: str,
        title: str,
        remind_at_iso: str,
        remind_at_ts: float,
        repeat_interval_minutes: int = 0,
        recurrence: str = "",
    ) -> Reminder:
        created_at = self._now_iso()
        repeat_val = max(0, int(repeat_interval_minutes))
        rec_val = (recurrence or "").strip().lower()
        query = self._sql(
            f"""
            INSERT INTO reminders (
                user_id, channel, title, remind_at, remind_at_ts, status, created_at,
                repeat_interval_minutes, reminder_count, recurrence
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, 0, ?)
            RETURNING {_REMINDER_COLS}
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                query,
                (user_id, channel, title.strip(), remind_at_iso, remind_at_ts, created_at, repeat_val, rec_val),
            )
            row = cur.fetchone()
        return self._row_to_reminder(row)

    def list_reminders(
        self,
        *,
        user_id: str,
        status: str | None = "pending",
        limit: int = 50,
    ) -> list[Reminder]:
        with self._connection() as conn:
            cur = conn.cursor()
            if status:
                query = self._sql(
                    f"""
                    SELECT {_REMINDER_COLS}
                    FROM reminders
                    WHERE user_id = ? AND status = ?
                    ORDER BY remind_at_ts ASC
                    LIMIT ?
                    """
                )
                cur.execute(query, (user_id, status, limit))
            else:
                query = self._sql(
                    f"""
                    SELECT {_REMINDER_COLS}
                    FROM reminders
                    WHERE user_id = ?
                    ORDER BY remind_at_ts DESC
                    LIMIT ?
                    """
                )
                cur.execute(query, (user_id, limit))
            rows = cur.fetchall()
        return [self._row_to_reminder(r) for r in rows]

    def list_active_reminders(self, *, user_id: str, limit: int = 50) -> list[Reminder]:
        query = self._sql(
            f"""
            SELECT {_REMINDER_COLS}
            FROM reminders
            WHERE user_id = ? AND status IN ('pending', 'awaiting_confirmation')
            ORDER BY CASE WHEN status = 'awaiting_confirmation' THEN 0 ELSE 1 END, remind_at_ts ASC
            LIMIT ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, limit))
            rows = cur.fetchall()
        return [self._row_to_reminder(r) for r in rows]

    def update_reminder(
        self,
        *,
        reminder_id: int,
        user_id: str,
        title: str | None = None,
        remind_at_iso: str | None = None,
        remind_at_ts: float | None = None,
        repeat_interval_minutes: int | None = None,
        recurrence: str | None = None,
    ) -> Reminder | None:
        fields: list[str] = []
        params: list[Any] = []
        if title is not None:
            fields.append("title = ?")
            params.append(title.strip())
        if remind_at_iso is not None and remind_at_ts is not None:
            fields.append("remind_at = ?")
            fields.append("remind_at_ts = ?")
            fields.append("status = 'pending'")
            params.extend([remind_at_iso, remind_at_ts])
        if repeat_interval_minutes is not None:
            fields.append("repeat_interval_minutes = ?")
            params.append(max(0, int(repeat_interval_minutes)))
        if recurrence is not None:
            fields.append("recurrence = ?")
            params.append(recurrence.strip().lower())
        if not fields:
            return None

        params.extend([reminder_id, user_id])
        query = self._sql(
            f"""
            UPDATE reminders
            SET {', '.join(fields)}
            WHERE id = ? AND user_id = ? AND status IN ('pending', 'awaiting_confirmation')
            RETURNING {_REMINDER_COLS}
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, tuple(params))
            row = cur.fetchone()
        return self._row_to_reminder(row) if row else None

    def complete_reminder(self, *, reminder_id: int, user_id: str) -> Reminder | None:
        query = self._sql(
            f"""
            UPDATE reminders
            SET status = 'completed'
            WHERE id = ? AND user_id = ? AND status IN ('pending', 'awaiting_confirmation')
            RETURNING {_REMINDER_COLS}
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (reminder_id, user_id))
            row = cur.fetchone()
        return self._row_to_reminder(row) if row else None

    def cancel_reminder(self, *, reminder_id: int, user_id: str) -> bool:
        query = self._sql(
            """
            UPDATE reminders
            SET status = 'cancelled'
            WHERE id = ? AND user_id = ? AND status IN ('pending', 'awaiting_confirmation')
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (reminder_id, user_id))
            return cur.rowcount > 0

    def claim_due_reminders(self, now_ts: float) -> list[Reminder]:
        query = self._sql(
            f"""
            UPDATE reminders
            SET status = 'sending'
            WHERE status = 'pending' AND remind_at_ts <= ?
            RETURNING {_REMINDER_COLS}
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (now_ts,))
            rows = cur.fetchall()
        reminders = [self._row_to_reminder(r) for r in rows]
        reminders.sort(key=lambda r: r.remind_at_ts)
        return reminders

    def mark_reminder_sent(self, reminder_id: int) -> None:
        query = self._sql(
            """
            UPDATE reminders
            SET status = 'sent', sent_at = ?, reminder_count = reminder_count + 1, error_message = NULL
            WHERE id = ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (self._now_iso(), reminder_id))

    def mark_reminder_awaiting_confirmation(self, reminder_id: int) -> None:
        query = self._sql(
            """
            UPDATE reminders
            SET status = 'awaiting_confirmation', sent_at = ?, reminder_count = reminder_count + 1, error_message = NULL
            WHERE id = ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (self._now_iso(), reminder_id))

    def reschedule_persistent_reminder(
        self,
        *,
        reminder_id: int,
        next_remind_at_iso: str,
        next_remind_at_ts: float,
    ) -> None:
        query = self._sql(
            """
            UPDATE reminders
            SET status = 'pending',
                sent_at = ?,
                reminder_count = reminder_count + 1,
                remind_at = ?,
                remind_at_ts = ?,
                error_message = NULL
            WHERE id = ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (self._now_iso(), next_remind_at_iso, next_remind_at_ts, reminder_id))

    def mark_reminder_failed(self, reminder_id: int, error_message: str) -> None:
        query = self._sql(
            """
            UPDATE reminders
            SET status = 'failed', error_message = ?
            WHERE id = ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (error_message[:500], reminder_id))

    # ------------------------------------------------------------------
    # Liste (spesa, to-do, film...)
    # ------------------------------------------------------------------

    def add_list_items(self, *, user_id: str, list_name: str, items: list[str]) -> list[str]:
        norm_list = list_name.strip().lower() or "spesa"
        now = self._now_iso()
        added: list[str] = []
        query = self._sql(
            """
            INSERT INTO list_items (user_id, list_name, item_text, done, created_at)
            VALUES (?, ?, ?, 0, ?)
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            for item in items:
                cleaned = item.strip()
                if cleaned:
                    cur.execute(query, (user_id, norm_list, cleaned, now))
                    added.append(cleaned)
        return added

    def get_list_items(self, *, user_id: str, list_name: str) -> list[dict[str, Any]]:
        norm_list = list_name.strip().lower() or "spesa"
        query = self._sql(
            """
            SELECT id, item_text, created_at
            FROM list_items
            WHERE user_id = ? AND list_name = ? AND done = 0
            ORDER BY id ASC
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, norm_list))
            rows = cur.fetchall()
        return [{"id": int(dict(r)["id"]), "elemento": str(dict(r)["item_text"])} for r in rows]

    def get_all_list_names(self, *, user_id: str) -> list[str]:
        query = self._sql(
            """
            SELECT DISTINCT list_name
            FROM list_items
            WHERE user_id = ? AND done = 0
            ORDER BY list_name ASC
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id,))
            return [str(dict(r)["list_name"]) for r in cur.fetchall()]

    def remove_list_item(self, *, user_id: str, list_name: str, keyword: str) -> int:
        norm_list = list_name.strip().lower() or "spesa"
        pattern = f"%{keyword.strip().lower()}%"
        query = self._sql(
            """
            UPDATE list_items
            SET done = 1
            WHERE user_id = ? AND list_name = ? AND done = 0 AND LOWER(item_text) LIKE ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, norm_list, pattern))
            return int(cur.rowcount)

    def clear_list(self, *, user_id: str, list_name: str) -> int:
        norm_list = list_name.strip().lower() or "spesa"
        query = self._sql(
            """
            UPDATE list_items
            SET done = 1
            WHERE user_id = ? AND list_name = ? AND done = 0
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, norm_list))
            return int(cur.rowcount)

    # ------------------------------------------------------------------
    # Note & Secondo Cervello
    # ------------------------------------------------------------------

    def save_note(self, *, user_id: str, title: str, content: str) -> dict[str, Any]:
        now = self._now_iso()
        clean_title = title.strip()
        clean_content = content.strip()
        # Se esiste già una nota con lo stesso titolo (case-insensitive), la aggiorna
        find_q = self._sql(
            "SELECT id FROM notes WHERE user_id = ? AND LOWER(title) = LOWER(?) LIMIT 1"
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(find_q, (user_id, clean_title))
            existing = cur.fetchone()
            if existing:
                note_id = int(dict(existing)["id"])
                upd_q = self._sql(
                    "UPDATE notes SET title = ?, content = ?, updated_at = ? WHERE id = ?"
                )
                cur.execute(upd_q, (clean_title, clean_content, now, note_id))
            else:
                ins_q = self._sql(
                    """
                    INSERT INTO notes (user_id, title, content, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    RETURNING id
                    """
                )
                cur.execute(ins_q, (user_id, clean_title, clean_content, now, now))
                note_id = int(dict(cur.fetchone())["id"])
        return {"id": note_id, "titolo": clean_title, "contenuto": clean_content}

    def search_notes(self, *, user_id: str, keyword: str = "", limit: int = 20) -> list[dict[str, Any]]:
        kw = keyword.strip().lower()
        with self._connection() as conn:
            cur = conn.cursor()
            if kw:
                pattern = f"%{kw}%"
                q = self._sql(
                    """
                    SELECT id, title, content, updated_at
                    FROM notes
                    WHERE user_id = ? AND (LOWER(title) LIKE ? OR LOWER(content) LIKE ?)
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """
                )
                cur.execute(q, (user_id, pattern, pattern, limit))
            else:
                q = self._sql(
                    """
                    SELECT id, title, content, updated_at
                    FROM notes
                    WHERE user_id = ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """
                )
                cur.execute(q, (user_id, limit))
            rows = cur.fetchall()
        return [
            {
                "id": int(dict(r)["id"]),
                "titolo": str(dict(r)["title"]),
                "contenuto": str(dict(r)["content"]),
                "aggiornata": str(dict(r)["updated_at"]),
            }
            for r in rows
        ]

    def delete_note(self, *, user_id: str, note_id: int) -> bool:
        q = self._sql("DELETE FROM notes WHERE id = ? AND user_id = ?")
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (note_id, user_id))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Spese (Expenses Tracker)
    # ------------------------------------------------------------------

    def add_expense(
        self,
        *,
        user_id: str,
        amount: float,
        category: str,
        description: str,
        spent_at_iso: str,
        spent_ts: float,
    ) -> dict[str, Any]:
        q = self._sql(
            """
            INSERT INTO expenses (user_id, amount, category, description, spent_at, spent_ts, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            RETURNING id
            """
        )
        cat = category.strip().lower() or "altro"
        desc = description.strip() or cat
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, round(float(amount), 2), cat, desc, spent_at_iso, spent_ts, self._now_iso()))
            exp_id = int(dict(cur.fetchone())["id"])
        return {"id": exp_id, "importo": round(float(amount), 2), "categoria": cat, "descrizione": desc}

    def list_expenses_since(self, *, user_id: str, since_ts: float, limit: int = 200) -> list[dict[str, Any]]:
        q = self._sql(
            """
            SELECT id, amount, category, description, spent_at
            FROM expenses
            WHERE user_id = ? AND spent_ts >= ?
            ORDER BY spent_ts DESC
            LIMIT ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, since_ts, limit))
            rows = cur.fetchall()
        return [
            {
                "id": int(dict(r)["id"]),
                "importo": round(float(dict(r)["amount"]), 2),
                "categoria": str(dict(r)["category"]),
                "descrizione": str(dict(r)["description"]),
                "data": str(dict(r)["spent_at"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Briefing Mattutino automatico
    # ------------------------------------------------------------------

    def upsert_briefing(
        self,
        *,
        user_id: str,
        channel: str,
        city: str,
        send_time: str,
        enabled: bool = True,
    ) -> BriefingConfig:
        q = self._sql(
            """
            INSERT INTO briefings (user_id, channel, city, send_time, enabled, last_sent_date)
            VALUES (?, ?, ?, ?, ?, '')
            ON CONFLICT (user_id)
            DO UPDATE SET channel = excluded.channel,
                          city = excluded.city,
                          send_time = excluded.send_time,
                          enabled = excluded.enabled
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, channel, city.strip(), send_time.strip(), 1 if enabled else 0))
        return BriefingConfig(
            user_id=user_id,
            channel=channel,
            city=city.strip(),
            send_time=send_time.strip(),
            enabled=enabled,
            last_sent_date="",
        )

    def get_enabled_briefings(self) -> list[BriefingConfig]:
        q = "SELECT user_id, channel, city, send_time, enabled, last_sent_date FROM briefings WHERE enabled = 1"
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q)
            rows = cur.fetchall()
        result: list[BriefingConfig] = []
        for r in rows:
            d = dict(r)
            result.append(
                BriefingConfig(
                    user_id=str(d["user_id"]),
                    channel=str(d["channel"]),
                    city=str(d["city"]),
                    send_time=str(d["send_time"]),
                    enabled=bool(d["enabled"]),
                    last_sent_date=str(d.get("last_sent_date") or ""),
                )
            )
        return result

    def claim_briefing_for_date(self, *, user_id: str, date_str: str) -> bool:
        """Prenota atomicamente il briefing giornaliero per evitare invii doppi."""
        q = self._sql(
            """
            UPDATE briefings
            SET last_sent_date = ?
            WHERE user_id = ? AND enabled = 1 AND last_sent_date <> ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (date_str, user_id, date_str))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Preferenze / Memoria a lungo termine
    # ------------------------------------------------------------------

    def set_preference(self, *, user_id: str, key: str, value: str) -> None:
        query = self._sql(
            """
            INSERT INTO preferences (user_id, pref_key, pref_value, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (user_id, pref_key)
            DO UPDATE SET pref_value = excluded.pref_value, updated_at = excluded.updated_at
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, key.strip().lower(), value.strip(), self._now_iso()))

    def get_preferences(self, *, user_id: str) -> dict[str, str]:
        query = self._sql(
            """
            SELECT pref_key, pref_value
            FROM preferences
            WHERE user_id = ?
            ORDER BY pref_key ASC
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id,))
            rows = cur.fetchall()
        return {str(dict(r)["pref_key"]): str(dict(r)["pref_value"]) for r in rows}

    # ------------------------------------------------------------------
    # Cronologia messaggi (memoria breve + feed per la chat web)
    # ------------------------------------------------------------------

    def add_message(self, *, user_id: str, channel: str, role: str, content: str) -> ChatMessage:
        created_at = self._now_iso()
        query = self._sql(
            """
            INSERT INTO messages (user_id, channel, role, content, created_at)
            VALUES (?, ?, ?, ?, ?)
            RETURNING id, user_id, channel, role, content, created_at
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, channel, role, content, created_at))
            row = cur.fetchone()
        return self._row_to_message(row)

    def get_recent_messages(self, *, user_id: str, limit: int = 20) -> list[ChatMessage]:
        query = self._sql(
            """
            SELECT id, user_id, channel, role, content, created_at
            FROM messages
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (user_id, limit))
            rows = cur.fetchall()
        messages = [self._row_to_message(r) for r in rows]
        messages.reverse()
        return messages

    # ------------------------------------------------------------------
    # Scadenze & Compleanni (important_dates)
    # ------------------------------------------------------------------

    def add_important_date(
        self,
        *,
        user_id: str,
        channel: str,
        title: str,
        event_date: str,
        kind: str = "scadenza",
        recurring_yearly: bool = False,
        notes: str = "",
    ) -> dict[str, Any]:
        q = self._sql(
            """
            INSERT INTO important_dates (
                user_id, channel, title, kind, event_date, recurring_yearly, notes,
                last_warned_7d_year, last_warned_0d_year, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, '', '', ?)
            RETURNING id
            """
        )
        clean_kind = "compleanno" if "compleann" in kind.lower() else "scadenza"
        is_yearly = 1 if (recurring_yearly or clean_kind == "compleanno") else 0
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                q,
                (user_id, channel, title.strip(), clean_kind, event_date.strip(), is_yearly, notes.strip(), self._now_iso()),
            )
            row_id = int(dict(cur.fetchone())["id"])
        return {
            "id": row_id,
            "titolo": title.strip(),
            "tipo": clean_kind,
            "data": event_date.strip(),
            "annuale": bool(is_yearly),
            "note": notes.strip(),
        }

    def list_important_dates(self, *, user_id: str | None = None) -> list[dict[str, Any]]:
        with self._connection() as conn:
            cur = conn.cursor()
            if user_id is not None:
                q = self._sql(
                    """
                    SELECT id, user_id, channel, title, kind, event_date, recurring_yearly, notes,
                           last_warned_7d_year, last_warned_0d_year
                    FROM important_dates
                    WHERE user_id = ?
                    ORDER BY event_date ASC
                    """
                )
                cur.execute(q, (user_id,))
            else:
                cur.execute(
                    """
                    SELECT id, user_id, channel, title, kind, event_date, recurring_yearly, notes,
                           last_warned_7d_year, last_warned_0d_year
                    FROM important_dates
                    ORDER BY id ASC
                    """
                )
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def delete_important_date(self, *, date_id: int, user_id: str) -> bool:
        q = self._sql("DELETE FROM important_dates WHERE id = ? AND user_id = ?")
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (date_id, user_id))
            return cur.rowcount > 0

    def claim_important_date_alert(self, *, date_id: int, alert_type: str, year_key: str) -> bool:
        """Prenota atomicamente l'avviso 7 giorni prima ('7d') o giorno stesso ('0d') per l'anno dato."""
        col = "last_warned_7d_year" if alert_type == "7d" else "last_warned_0d_year"
        q = self._sql(f"UPDATE important_dates SET {col} = ? WHERE id = ? AND {col} <> ?")
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (year_key, date_id, year_key))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Diario serale (daily_logs) & Statistiche settimanali
    # ------------------------------------------------------------------

    def upsert_daily_log(
        self,
        *,
        user_id: str,
        log_date: str,
        studied: bool = False,
        worked_out: bool = False,
        summary: str = "",
    ) -> dict[str, Any]:
        q = self._sql(
            """
            INSERT INTO daily_logs (user_id, log_date, studied, worked_out, summary, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (user_id, log_date)
            DO UPDATE SET studied = excluded.studied,
                          worked_out = excluded.worked_out,
                          summary = excluded.summary
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, log_date, 1 if studied else 0, 1 if worked_out else 0, summary.strip(), self._now_iso()))
        return {
            "data": log_date,
            "studiato": bool(studied),
            "allenato": bool(worked_out),
            "riassunto": summary.strip(),
        }

    def list_daily_logs_since(self, *, user_id: str, since_date: str) -> list[dict[str, Any]]:
        q = self._sql(
            """
            SELECT log_date, studied, worked_out, summary
            FROM daily_logs
            WHERE user_id = ? AND log_date >= ?
            ORDER BY log_date ASC
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, since_date))
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def count_reminders_by_status_since(self, *, user_id: str, since_iso: str) -> dict[str, int]:
        q = self._sql(
            """
            SELECT status, COUNT(*) AS cnt
            FROM reminders
            WHERE user_id = ? AND created_at >= ?
            GROUP BY status
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, since_iso))
            rows = cur.fetchall()
        return {str(dict(r)["status"]): int(dict(r)["cnt"]) for r in rows}

    # ------------------------------------------------------------------
    # Coach di Studio (study_topics)
    # ------------------------------------------------------------------

    def add_study_topic(self, *, user_id: str, topic: str, notes: str = "") -> dict[str, Any]:
        q = self._sql(
            """
            INSERT INTO study_topics (
                user_id, topic, notes, asked_count, correct_count, wrong_count, last_asked_at, active, created_at
            )
            VALUES (?, ?, ?, 0, 0, 0, '', 1, ?)
            RETURNING id
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, topic.strip(), notes.strip(), self._now_iso()))
            row_id = int(dict(cur.fetchone())["id"])
        return {"id": row_id, "argomento": topic.strip(), "appunti": notes.strip()}

    def list_study_topics(self, *, user_id: str, only_active: bool = True) -> list[dict[str, Any]]:
        with self._connection() as conn:
            cur = conn.cursor()
            if only_active:
                q = self._sql(
                    """
                    SELECT id, topic, notes, asked_count, correct_count, wrong_count, last_asked_at
                    FROM study_topics
                    WHERE user_id = ? AND active = 1
                    ORDER BY (wrong_count - correct_count) DESC, last_asked_at ASC, id ASC
                    """
                )
            else:
                q = self._sql(
                    """
                    SELECT id, topic, notes, asked_count, correct_count, wrong_count, last_asked_at, active
                    FROM study_topics
                    WHERE user_id = ?
                    ORDER BY id DESC
                    """
                )
            cur.execute(q, (user_id,))
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def mark_study_topic_asked(self, *, topic_id: int) -> None:
        q = self._sql(
            "UPDATE study_topics SET asked_count = asked_count + 1, last_asked_at = ? WHERE id = ?"
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (self._now_iso(), topic_id))

    def record_study_answer(self, *, topic_id: int, user_id: str, correct: bool) -> dict[str, Any] | None:
        col = "correct_count" if correct else "wrong_count"
        q = self._sql(
            f"""
            UPDATE study_topics
            SET {col} = {col} + 1
            WHERE id = ? AND user_id = ? AND active = 1
            RETURNING id, topic, asked_count, correct_count, wrong_count
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (topic_id, user_id))
            row = cur.fetchone()
        return dict(row) if row else None

    def deactivate_study_topic(self, *, topic_id: int, user_id: str) -> bool:
        q = self._sql("UPDATE study_topics SET active = 0 WHERE id = ? AND user_id = ? AND active = 1")
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (topic_id, user_id))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Automazioni Proattive (evening_checkin, weekly_report, rain_alert, study_quiz)
    # ------------------------------------------------------------------

    def upsert_automation(
        self,
        *,
        user_id: str,
        kind: str,
        channel: str,
        enabled: bool = True,
        schedule_time: str = "",
        config_json: str = "{}",
    ) -> dict[str, Any]:
        q = self._sql(
            """
            INSERT INTO automations (user_id, kind, channel, enabled, schedule_time, config_json, last_run_key)
            VALUES (?, ?, ?, ?, ?, ?, '')
            ON CONFLICT (user_id, kind)
            DO UPDATE SET channel = excluded.channel,
                          enabled = excluded.enabled,
                          schedule_time = excluded.schedule_time,
                          config_json = excluded.config_json
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (user_id, kind.strip(), channel, 1 if enabled else 0, schedule_time.strip(), config_json))
        return {
            "tipo": kind.strip(),
            "attivo": bool(enabled),
            "orario": schedule_time.strip(),
            "config": config_json,
        }

    def list_automations(self, *, user_id: str | None = None, only_enabled: bool = False) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if only_enabled:
            clauses.append("enabled = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        q = self._sql(
            f"""
            SELECT user_id, kind, channel, enabled, schedule_time, config_json, last_run_key
            FROM automations
            {where}
            ORDER BY kind ASC
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, tuple(params))
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def claim_automation_run(self, *, user_id: str, kind: str, run_key: str) -> bool:
        """Prenota atomicamente l'esecuzione di un'automazione per evitare invii duplicati."""
        q = self._sql(
            """
            UPDATE automations
            SET last_run_key = ?
            WHERE user_id = ? AND kind = ? AND enabled = 1 AND last_run_key <> ?
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(q, (run_key, user_id, kind, run_key))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Deduplicazione webhook WhatsApp
    # ------------------------------------------------------------------

    def register_webhook_message(self, message_id: str) -> bool:
        if not message_id:
            return True
        query = self._sql(
            """
            INSERT INTO processed_webhooks (message_id, created_at)
            VALUES (?, ?)
            ON CONFLICT (message_id) DO NOTHING
            """
        )
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(query, (message_id, self._now_iso()))
            return cur.rowcount > 0
