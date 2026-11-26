from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "si", "sì"}


def _parse_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    # AI (Gemini Fast + Smart routing) + Backup gratuito opzionale (Groq)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_smart_model: str = "gemini-4-hydrogen"
    gemini_fallback_models: tuple[str, ...] = (
        "gemini-4-hydrogen",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.7-flash",
        "gemini-3.8-flash",
    )
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # Ricerca Web AI di alta qualità (opzionali, entrambi GRATIS senza carta!)
    tavily_api_key: str = ""
    serper_api_key: str = ""

    # Database (SQLite locale di default, PostgreSQL nel cloud se DATABASE_URL è impostato)
    database_url: str = ""
    sqlite_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "jarvis.db")

    # Fuso orario, abitudini, promemoria persistenti e fascia silenziosa notturna
    timezone_name: str = "Europe/Rome"
    user_name: str = "Mario"
    default_city: str = ""
    default_morning_time: str = "09:00"
    default_afternoon_time: str = "15:00"
    default_evening_time: str = "19:30"
    default_repeat_minutes: int = 60
    quiet_hours_start: str = "22:30"
    quiet_hours_end: str = "08:30"

    # Voce Cinema ElevenLabs (opzionale, 10k char/mese gratis) + fallback Microsoft HD
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "6WwXjDDEMyNmFG95zycZ"  # Eldrin — Crisp British Baritone stile J.A.R.V.I.S.
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    default_tts_voice: str = "elevenlabs:jarvis"
    whatsapp_voice_replies: bool = True

    # WhatsApp Cloud API (Meta)
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "jarvis-verifica-2026"
    whatsapp_api_version: str = "v21.0"
    whatsapp_allowed_numbers: tuple[str, ...] = ()
    whatsapp_reminder_template: str = ""

    # Sicurezza Web App & Scheduler
    web_access_pin: str = ""
    cron_secret: str = ""
    enable_internal_scheduler: bool = True
    scheduler_poll_seconds: int = 15

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.strip())

    @property
    def whatsapp_configured(self) -> bool:
        return bool(self.whatsapp_access_token.strip() and self.whatsapp_phone_number_id.strip())

    @property
    def elevenlabs_configured(self) -> bool:
        return bool(self.elevenlabs_api_key.strip())

    @property
    def database_backend(self) -> str:
        return "postgresql" if self.database_url.strip() else "sqlite"

    @classmethod
    def from_env(cls) -> Settings:
        raw_db_url = os.getenv("DATABASE_URL", "").strip()
        if raw_db_url.startswith("postgres://"):
            raw_db_url = "postgresql://" + raw_db_url[len("postgres://") :]

        sqlite_env = os.getenv("SQLITE_PATH", "").strip()
        sqlite_path = Path(sqlite_env) if sqlite_env else (PROJECT_ROOT / "data" / "jarvis.db")

        return cls(
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
            gemini_smart_model=os.getenv("GEMINI_SMART_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen",
            gemini_fallback_models=_parse_csv(
                os.getenv(
                    "GEMINI_FALLBACK_MODELS",
                    "gemini-4-hydrogen,gemini-3.1-flash-lite,gemini-3.5-flash,gemini-3.7-flash,gemini-3.8-flash",
                )
            ),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
            tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
            serper_api_key=os.getenv("SERPER_API_KEY", "").strip(),
            database_url=raw_db_url,
            sqlite_path=sqlite_path,
            timezone_name=os.getenv("TIMEZONE", "Europe/Rome").strip() or "Europe/Rome",
            user_name=os.getenv("USER_NAME", "Mario").strip() or "Mario",
            default_city=os.getenv("DEFAULT_CITY", "").strip(),
            default_morning_time=os.getenv("DEFAULT_MORNING_TIME", "09:00").strip() or "09:00",
            default_afternoon_time=os.getenv("DEFAULT_AFTERNOON_TIME", "15:00").strip() or "15:00",
            default_evening_time=os.getenv("DEFAULT_EVENING_TIME", "19:30").strip() or "19:30",
            default_repeat_minutes=max(1, int(os.getenv("DEFAULT_REPEAT_MINUTES", "60"))),
            quiet_hours_start=os.getenv("QUIET_HOURS_START", "22:30").strip() or "22:30",
            quiet_hours_end=os.getenv("QUIET_HOURS_END", "08:30").strip() or "08:30",
            elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", "").strip(),
            elevenlabs_voice_id=os.getenv("ELEVENLABS_VOICE_ID", "6WwXjDDEMyNmFG95zycZ").strip()
            or "6WwXjDDEMyNmFG95zycZ",
            elevenlabs_model_id=os.getenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2").strip()
            or "eleven_multilingual_v2",
            default_tts_voice=os.getenv("DEFAULT_TTS_VOICE", "elevenlabs:jarvis").strip() or "elevenlabs:jarvis",
            whatsapp_voice_replies=_parse_bool(os.getenv("WHATSAPP_VOICE_REPLIES"), default=True),
            whatsapp_access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip(),
            whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "jarvis-verifica-2026").strip(),
            whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0").strip() or "v21.0",
            whatsapp_allowed_numbers=_parse_csv(os.getenv("WHATSAPP_ALLOWED_NUMBERS")),
            whatsapp_reminder_template=os.getenv("WHATSAPP_REMINDER_TEMPLATE", "").strip(),
            web_access_pin=os.getenv("WEB_ACCESS_PIN", "").strip(),
            cron_secret=os.getenv("CRON_SECRET", "").strip(),
            enable_internal_scheduler=_parse_bool(os.getenv("ENABLE_INTERNAL_SCHEDULER"), default=True),
            scheduler_poll_seconds=max(5, int(os.getenv("SCHEDULER_POLL_SECONDS", "15"))),
            host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=int(os.getenv("PORT", "8000")),
        )
