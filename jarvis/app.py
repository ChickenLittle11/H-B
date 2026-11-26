from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel

from jarvis.brain import JarvisBrain
from jarvis.channels import IncomingWhatsAppMessage, WebChannel, WhatsAppChannel
from jarvis.config import Settings
from jarvis.scheduler import ReminderScheduler
from jarvis.storage import Storage
from jarvis.voice import get_available_voices, get_default_voice, synthesize_speech

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
WEB_DEFAULT_USER = "web_local"


class ChatRequest(BaseModel):
    message: str
    user_id: str = WEB_DEFAULT_USER


class TTSRequest(BaseModel):
    text: str
    voice: str = ""


class PinRequest(BaseModel):
    pin: str


def _wants_voice_reply(text: str) -> bool:
    low = (text or "").lower()
    return any(
        trigger in low
        for trigger in (
            "a voce",
            "tua voce",
            "parlami",
            "fammi sentire",
            "vocale",
            "leggimelo",
            "mentre guido",
            "ascoltare in auto",
            "audio",
        )
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    storage = Storage(database_url=cfg.database_url, sqlite_path=cfg.sqlite_path)
    web_channel = WebChannel(storage=storage)
    whatsapp_channel = WhatsAppChannel(settings=cfg)
    brain = JarvisBrain(settings=cfg, storage=storage)
    scheduler = ReminderScheduler(
        storage=storage,
        channels={"web": web_channel, "whatsapp": whatsapp_channel},
        brain=brain,
        poll_seconds=cfg.scheduler_poll_seconds,
        timezone_name=cfg.timezone_name,
        quiet_hours_start=cfg.quiet_hours_start,
        quiet_hours_end=cfg.quiet_hours_end,
    )

    def require_web_pin(x_jarvis_pin: str = Header(default="")) -> None:
        if cfg.web_access_pin and x_jarvis_pin.strip() != cfg.web_access_pin:
            raise HTTPException(status_code=401, detail="PIN di accesso richiesto o errato.")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info(
            "Avvio Jarvis 3.0 | DB=%s | Gemini=%s (%s) | WhatsApp=%s | ElevenLabs=%s | PIN=%s | TZ=%s",
            cfg.database_backend,
            "OK" if cfg.gemini_configured else "MANCANTE",
            cfg.gemini_model,
            "OK" if cfg.whatsapp_configured else "NON CONFIGURATO",
            "OK" if cfg.elevenlabs_configured else "OFF (Microsoft HD)",
            "ATTIVO" if cfg.web_access_pin else "DISATTIVO",
            cfg.timezone_name,
        )
        if cfg.enable_internal_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()

    app = FastAPI(title="Jarvis Personal Assistant", version="3.0.0", lifespan=lifespan)

    app.state.settings = cfg
    app.state.storage = storage
    app.state.brain = brain
    app.state.scheduler = scheduler
    app.state.whatsapp = whatsapp_channel

    # ------------------------------------------------------------------
    # Interfaccia Web & Autenticazione opzionale con PIN
    # ------------------------------------------------------------------

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "3.0.0",
            "database": cfg.database_backend,
            "gemini_configured": cfg.gemini_configured,
            "whatsapp_configured": cfg.whatsapp_configured,
            "elevenlabs_configured": cfg.elevenlabs_configured,
            "pin_enabled": bool(cfg.web_access_pin),
            "timezone": cfg.timezone_name,
        }

    @app.get("/api/auth/status")
    async def auth_status(x_jarvis_pin: str = Header(default="")) -> dict[str, bool]:
        if not cfg.web_access_pin:
            return {"pin_required": False, "authenticated": True}
        return {"pin_required": True, "authenticated": x_jarvis_pin.strip() == cfg.web_access_pin}

    @app.post("/api/auth/verify")
    async def auth_verify(payload: PinRequest) -> dict[str, bool]:
        if not cfg.web_access_pin or payload.pin.strip() == cfg.web_access_pin:
            return {"ok": True}
        raise HTTPException(status_code=401, detail="PIN errato.")

    @app.get("/api/voices")
    async def get_voices() -> dict[str, Any]:
        voices = get_available_voices(elevenlabs_configured=cfg.elevenlabs_configured)
        default_v = get_default_voice(
            elevenlabs_configured=cfg.elevenlabs_configured,
            preferred=cfg.default_tts_voice,
        )
        return {
            "default": default_v,
            "elevenlabs_configured": cfg.elevenlabs_configured,
            "voices": voices,
        }

    @app.post("/api/tts", dependencies=[Depends(require_web_pin)])
    async def text_to_speech(payload: TTSRequest) -> Response:
        text = payload.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Testo vuoto.")
        chosen_voice = payload.voice.strip() or get_default_voice(
            elevenlabs_configured=cfg.elevenlabs_configured,
            preferred=cfg.default_tts_voice,
        )
        try:
            audio_mp3 = await synthesize_speech(
                text=text,
                voice=chosen_voice,
                elevenlabs_api_key=cfg.elevenlabs_api_key,
                elevenlabs_voice_id=cfg.elevenlabs_voice_id,
                elevenlabs_model_id=cfg.elevenlabs_model_id,
            )
        except Exception as exc:
            logger.exception("Errore sintesi vocale")
            raise HTTPException(status_code=502, detail=f"Sintesi vocale non disponibile: {exc}") from exc
        if not audio_mp3:
            raise HTTPException(status_code=400, detail="Nessun audio generato.")
        return Response(content=audio_mp3, media_type="audio/mpeg")

    @app.get("/api/state", dependencies=[Depends(require_web_pin)])
    async def get_state(user_id: str = Query(default=WEB_DEFAULT_USER)) -> dict[str, Any]:
        messages = [m.to_dict() for m in storage.get_recent_messages(user_id=user_id, limit=40)]
        reminders = [r.to_dict() for r in storage.list_active_reminders(user_id=user_id)]
        preferences = storage.get_preferences(user_id=user_id)
        return {
            "user_id": user_id,
            "messages": messages,
            "reminders": reminders,
            "preferences": preferences,
            "status": {
                "database": cfg.database_backend,
                "gemini_configured": cfg.gemini_configured,
                "whatsapp_configured": cfg.whatsapp_configured,
                "elevenlabs_configured": cfg.elevenlabs_configured,
                "model": cfg.gemini_model,
                "timezone": cfg.timezone_name,
            },
        }

    @app.post("/api/chat", dependencies=[Depends(require_web_pin)])
    async def chat_text(payload: ChatRequest) -> dict[str, Any]:
        text = payload.message.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Il messaggio non può essere vuoto.")
        reply = await brain.handle_message(
            user_id=payload.user_id,
            channel="web",
            text=text,
        )
        reminders = [r.to_dict() for r in storage.list_active_reminders(user_id=payload.user_id)]
        return {"reply": reply, "reminders": reminders}

    @app.post("/api/chat/audio", dependencies=[Depends(require_web_pin)])
    async def chat_audio(
        audio: UploadFile = File(...),
        user_id: str = Query(default=WEB_DEFAULT_USER),
    ) -> dict[str, Any]:
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="File audio vuoto.")
        mime_type = (audio.content_type or "audio/webm").split(";")[0].strip()
        transcript, reply = await brain.handle_message_detailed(
            user_id=user_id,
            channel="web",
            audio_bytes=audio_bytes,
            audio_mime_type=mime_type,
        )
        reminders = [r.to_dict() for r in storage.list_active_reminders(user_id=user_id)]
        return {"transcript": transcript, "reply": reply, "reminders": reminders}

    @app.post("/api/reminders/{reminder_id}/complete", dependencies=[Depends(require_web_pin)])
    async def complete_reminder(
        reminder_id: int,
        user_id: str = Query(default=WEB_DEFAULT_USER),
    ) -> dict[str, Any]:
        done = storage.complete_reminder(reminder_id=reminder_id, user_id=user_id)
        if not done:
            raise HTTPException(status_code=404, detail="Promemoria non trovato.")
        return {"ok": True, "id": reminder_id, "status": "completed"}

    @app.delete("/api/reminders/{reminder_id}", dependencies=[Depends(require_web_pin)])
    async def delete_reminder(
        reminder_id: int,
        user_id: str = Query(default=WEB_DEFAULT_USER),
    ) -> dict[str, Any]:
        ok = storage.cancel_reminder(reminder_id=reminder_id, user_id=user_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Promemoria non trovato.")
        return {"ok": True, "id": reminder_id}

    # ------------------------------------------------------------------
    # Endpoint Cron per il Cloud gratuito (cron-job.org ogni minuto)
    # ------------------------------------------------------------------

    @app.get("/api/cron/tick")
    @app.post("/api/cron/tick")
    async def cron_tick(
        token: str = Query(default=""),
        x_cron_secret: str = Header(default=""),
    ) -> dict[str, Any]:
        if cfg.cron_secret:
            provided = (token or x_cron_secret).strip()
            if provided != cfg.cron_secret:
                raise HTTPException(status_code=403, detail="Cron secret non valido.")
        stats = await scheduler.process_due_reminders()
        return {"ok": True, **stats}

    # ------------------------------------------------------------------
    # Webhook ufficiale WhatsApp Cloud API (Meta)
    # ------------------------------------------------------------------

    @app.get("/webhook/whatsapp")
    async def verify_whatsapp_webhook(
        hub_mode: str = Query(default="", alias="hub.mode"),
        hub_verify_token: str = Query(default="", alias="hub.verify_token"),
        hub_challenge: str = Query(default="", alias="hub.challenge"),
    ) -> PlainTextResponse:
        if hub_mode == "subscribe" and hub_verify_token == cfg.whatsapp_verify_token:
            logger.info("Webhook WhatsApp verificato con successo da Meta.")
            return PlainTextResponse(content=hub_challenge, status_code=200)
        raise HTTPException(status_code=403, detail="Verifica webhook fallita.")

    async def _send_whatsapp_voice_if_possible(to_phone: str, spoken_text: str) -> bool:
        try:
            voice_name = get_default_voice(
                elevenlabs_configured=cfg.elevenlabs_configured,
                preferred=cfg.default_tts_voice,
            )
            mp3_bytes = await synthesize_speech(
                text=spoken_text,
                voice=voice_name,
                elevenlabs_api_key=cfg.elevenlabs_api_key,
                elevenlabs_voice_id=cfg.elevenlabs_voice_id,
                elevenlabs_model_id=cfg.elevenlabs_model_id,
            )
            if mp3_bytes:
                await whatsapp_channel.send_audio(to_phone, mp3_bytes, mime_type="audio/mpeg")
                return True
        except Exception:
            logger.exception("Impossibile inviare la nota vocale WhatsApp a %s (fallback a testo)", to_phone)
        return False

    async def _process_whatsapp_message(msg: IncomingWhatsAppMessage) -> None:
        if not storage.register_webhook_message(msg.message_id):
            logger.info("Messaggio WhatsApp duplicato ignorato: %s", msg.message_id)
            return

        if not whatsapp_channel.is_sender_allowed(msg.from_phone):
            logger.warning("Numero non autorizzato ignorato: %s", msg.from_phone)
            return

        import asyncio

        asyncio.create_task(whatsapp_channel.mark_as_read(msg.message_id))

        try:
            send_voice = False
            raw_reply = ""
            if msg.msg_type == "text":
                raw_reply = await brain.handle_message(
                    user_id=msg.from_phone,
                    channel="whatsapp",
                    text=msg.text,
                )
                reply_for_chat = raw_reply
                send_voice = cfg.whatsapp_voice_replies and _wants_voice_reply(msg.text)
            elif msg.msg_type == "audio":
                audio_bytes, mime_type = await whatsapp_channel.download_media(msg.media_id)
                transcript, raw_reply = await brain.handle_message_detailed(
                    user_id=msg.from_phone,
                    channel="whatsapp",
                    audio_bytes=audio_bytes,
                    audio_mime_type=mime_type,
                )
                reply_for_chat = f'🎤 _"{transcript}"_\n\n{raw_reply}' if transcript else raw_reply
                send_voice = cfg.whatsapp_voice_replies
            elif msg.msg_type == "image":
                image_bytes, mime_type = await whatsapp_channel.download_media(msg.media_id)
                raw_reply = await brain.handle_message(
                    user_id=msg.from_phone,
                    channel="whatsapp",
                    text=msg.text,
                    image_bytes=image_bytes,
                    image_mime_type=mime_type,
                )
                reply_for_chat = raw_reply
                send_voice = cfg.whatsapp_voice_replies and _wants_voice_reply(msg.text)
            else:
                raw_reply = (
                    "Capisco messaggi di testo, messaggi vocali e foto (scontrini, bollette, appunti)! "
                    "Prova a scrivermi, mandarmi un vocale o una foto."
                )
                reply_for_chat = raw_reply

            # Se deve rispondere a voce, invia SOLO il vocale (evita il doppio messaggio);
            # ripiega sul testo solo se l'invio audio fallisce.
            if send_voice and raw_reply:
                voice_sent = await _send_whatsapp_voice_if_possible(msg.from_phone, raw_reply)
                if not voice_sent:
                    await whatsapp_channel.send_text(msg.from_phone, reply_for_chat)
            else:
                await whatsapp_channel.send_text(msg.from_phone, reply_for_chat)
        except Exception:
            logger.exception("Errore elaborazione messaggio WhatsApp %s da %s", msg.message_id, msg.from_phone)

    @app.post("/webhook/whatsapp")
    async def receive_whatsapp_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
    ) -> dict[str, str]:
        payload = await request.json()
        incoming = WhatsAppChannel.extract_incoming_messages(payload)
        for msg in incoming:
            background_tasks.add_task(_process_whatsapp_message, msg)
        return {"status": "ok"}

    return app


app = create_app()
