from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from jarvis.app import create_app
from jarvis.channels.whatsapp import WhatsAppChannel
from jarvis.config import Settings
from jarvis.scheduler import ReminderScheduler
from jarvis.storage import Storage
from jarvis.tools import ToolContext, build_tools_for_context


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        gemini_api_key="",
        database_url="",
        sqlite_path=tmp_path / "test_jarvis.db",
        timezone_name="Europe/Rome",
        whatsapp_verify_token="test-verify-token",
        cron_secret="super-secret-cron",
        enable_internal_scheduler=False,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_storage_reminders_and_atomic_claim(tmp_path: Path) -> None:
    storage = Storage(sqlite_path=tmp_path / "db.sqlite")
    past = datetime.now(timezone.utc) - timedelta(minutes=2)
    future = datetime.now(timezone.utc) + timedelta(hours=2)

    r1 = storage.create_reminder(
        user_id="393401112223",
        channel="whatsapp",
        title="Studiare",
        remind_at_iso=past.isoformat(),
        remind_at_ts=past.timestamp(),
    )
    r2 = storage.create_reminder(
        user_id="393401112223",
        channel="whatsapp",
        title="Andare in palestra",
        remind_at_iso=future.isoformat(),
        remind_at_ts=future.timestamp(),
    )

    pending = storage.list_reminders(user_id="393401112223", status="pending")
    assert [r.id for r in pending] == [r1.id, r2.id]

    now_ts = datetime.now(timezone.utc).timestamp()
    claimed_first = storage.claim_due_reminders(now_ts)
    assert [r.id for r in claimed_first] == [r1.id]

    # Un secondo claim immediato non deve restituire lo stesso promemoria (no invii doppi)
    claimed_second = storage.claim_due_reminders(now_ts)
    assert claimed_second == []


def test_tools_create_list_update_delete_and_memory(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    storage = Storage(sqlite_path=cfg.sqlite_path)
    ctx = ToolContext(storage=storage, settings=cfg, user_id="u1", channel="web")
    tools = {fn.__name__: fn for fn in build_tools_for_context(ctx)}

    res1 = tools["crea_promemoria"](testo="Studiare", data_ora_iso="2026-11-25T15:00:00+01:00")
    res2 = tools["crea_promemoria"](testo="Andare in palestra", data_ora_iso="2026-11-25T19:30:00+01:00")
    assert res1["ok"] and res2["ok"]

    listed = tools["lista_promemoria"]()
    assert listed["totale"] == 2

    upd = tools["modifica_promemoria"](
        promemoria_id=res2["id"],
        nuova_data_ora_iso="2026-11-25T20:00:00+01:00",
    )
    assert upd["ok"] and "20:00" in upd["data_ora"]

    deleted = tools["elimina_promemoria"](promemoria_id=res1["id"])
    assert deleted["ok"]
    assert tools["lista_promemoria"]()["totale"] == 1

    saved = tools["salva_preferenza"](chiave="orario_palestra", valore="20:00")
    assert saved["ok"]
    prefs = tools["leggi_preferenze"]()
    assert prefs["preferenze"]["orario_palestra"] == "20:00"


def test_scheduler_dispatches_whatsapp_and_web(tmp_path: Path) -> None:
    storage = Storage(sqlite_path=tmp_path / "sched.sqlite")
    due_time = datetime.now(timezone.utc) - timedelta(seconds=30)

    rem = storage.create_reminder(
        user_id="393401112223",
        channel="whatsapp",
        title="Palestra",
        remind_at_iso=due_time.isoformat(),
        remind_at_ts=due_time.timestamp(),
        repeat_interval_minutes=0,
    )

    wa_mock = AsyncMock()
    scheduler = ReminderScheduler(storage=storage, channels={"whatsapp": wa_mock})
    stats = asyncio.run(scheduler.process_due_reminders())

    assert stats == {
        "checked": 1,
        "sent": 1,
        "failed": 0,
        "briefings": 0,
        "dates_alerted": 0,
        "automations_sent": 0,
    }
    wa_mock.send_reminder.assert_awaited_once_with(
        "393401112223",
        "Palestra",
        repeat_interval_minutes=0,
        attempt=1,
    )
    # Promemoria ad orario fisso passa in attesa di conferma "fatto" e non si ripete da solo
    awaiting = storage.list_reminders(user_id="393401112223", status="awaiting_confirmation")
    assert len(awaiting) == 1 and awaiting[0].title == "Palestra"
    assert storage.claim_due_reminders(datetime.now(timezone.utc).timestamp()) == []

    # Conferma "fatto" chiude il promemoria definitivamente
    done = storage.complete_reminder(reminder_id=rem.id, user_id="393401112223")
    assert done is not None and done.status == "completed"
    assert storage.list_active_reminders(user_id="393401112223") == []


def test_persistent_reminder_reschedules_and_respects_quiet_hours(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo
    from jarvis.scheduler import compute_next_reminder_slot

    tz = ZoneInfo("Europe/Rome")
    # Ore 22:15 + 60 min cadrebbe alle 23:15 (fascia silenziosa) -> spostato alle 08:30 del giorno dopo
    late = datetime(2026, 11, 25, 22, 15, tzinfo=tz)
    nxt = compute_next_reminder_slot(late, 60, quiet_start="22:30", quiet_end="08:30")
    assert nxt.day == 26 and nxt.hour == 8 and nxt.minute == 30

    storage = Storage(sqlite_path=tmp_path / "persist.sqlite")
    due_time = datetime.now(timezone.utc) - timedelta(seconds=20)
    rem = storage.create_reminder(
        user_id="393401112223",
        channel="whatsapp",
        title="Bere tanto",
        remind_at_iso=due_time.isoformat(),
        remind_at_ts=due_time.timestamp(),
        repeat_interval_minutes=30,
    )

    wa_mock = AsyncMock()
    scheduler = ReminderScheduler(storage=storage, channels={"whatsapp": wa_mock})
    stats = asyncio.run(scheduler.process_due_reminders())
    assert stats == {
        "checked": 1,
        "sent": 1,
        "failed": 0,
        "briefings": 0,
        "dates_alerted": 0,
        "automations_sent": 0,
    }
    wa_mock.send_reminder.assert_awaited_once_with(
        "393401112223",
        "Bere tanto",
        repeat_interval_minutes=30,
        attempt=1,
    )

    # Deve essere tornato 'pending' nel futuro con reminder_count == 1
    pending = storage.list_reminders(user_id="393401112223", status="pending")
    assert len(pending) == 1
    assert pending[0].reminder_count == 1
    assert pending[0].remind_at_ts > datetime.now(timezone.utc).timestamp()

    # Quando l'utente dice "fatto", si ferma definitivamente
    assert storage.complete_reminder(reminder_id=rem.id, user_id="393401112223") is not None
    assert storage.list_active_reminders(user_id="393401112223") == []


def test_whatsapp_webhook_extraction_text_and_audio() -> None:
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "393401112223", "profile": {"name": "Mario"}}],
                            "messages": [
                                {
                                    "id": "wamid.1",
                                    "from": "393401112223",
                                    "type": "text",
                                    "text": {"body": "Ricordami oggi di studiare"},
                                },
                                {
                                    "id": "wamid.2",
                                    "from": "393401112223",
                                    "type": "audio",
                                    "audio": {"id": "media-999", "mime_type": "audio/ogg; codecs=opus"},
                                },
                            ],
                        }
                    }
                ]
            }
        ]
    }
    msgs = WhatsAppChannel.extract_incoming_messages(payload)
    assert len(msgs) == 2
    assert msgs[0].msg_type == "text"
    assert msgs[0].text == "Ricordami oggi di studiare"
    assert msgs[0].sender_name == "Mario"
    assert msgs[1].msg_type == "audio"
    assert msgs[1].media_id == "media-999"
    assert msgs[1].mime_type == "audio/ogg"


def test_api_health_webhook_verify_and_cron_security(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(cfg)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Verifica webhook Meta
        bad_verify = client.get(
            "/webhook/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"},
        )
        assert bad_verify.status_code == 403

        ok_verify = client.get(
            "/webhook/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "test-verify-token", "hub.challenge": "12345"},
        )
        assert ok_verify.status_code == 200
        assert ok_verify.text == "12345"

        # Verifica che la Web UI e le voci vengano servite correttamente
        home = client.get("/")
        assert home.status_code == 200
        assert "J.A.R.V.I.S." in home.text

        voices = client.get("/api/voices")
        assert voices.status_code == 200
        assert "it-IT-DiegoNeural" in voices.json()["voices"]

        # Sicurezza endpoint cron-job.org
        assert client.get("/api/cron/tick").status_code == 403
        ok_tick = client.get("/api/cron/tick", params={"token": "super-secret-cron"})
        assert ok_tick.status_code == 200
        assert ok_tick.json()["ok"] is True


def test_brain_multi_reminder_tool_loop(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from google.genai import types as genai_types
    from jarvis.brain import JarvisBrain

    cfg = _make_settings(tmp_path, gemini_api_key="fake-test-key")
    storage = Storage(sqlite_path=cfg.sqlite_path)
    brain = JarvisBrain(settings=cfg, storage=storage)

    call_count = {"n": 0}

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            # Verifica che la configurazione SDK sia valida con i nostri tool reali
            assert isinstance(config, genai_types.GenerateContentConfig)
            call_count["n"] += 1
            if call_count["n"] == 1:
                fc1 = SimpleNamespace(
                    name="crea_promemoria",
                    args={"testo": "Studiare", "data_ora_iso": "2026-11-25T15:00:00+01:00"},
                )
                fc2 = SimpleNamespace(
                    name="crea_promemoria",
                    args={"testo": "Andare in palestra", "data_ora_iso": "2026-11-25T19:30:00+01:00"},
                )
                model_content = genai_types.Content(
                    role="model",
                    parts=[genai_types.Part.from_text(text="chiamo i tool")],
                )
                return SimpleNamespace(
                    function_calls=[fc1, fc2],
                    candidates=[SimpleNamespace(content=model_content)],
                    text="",
                )
            return SimpleNamespace(
                function_calls=[],
                candidates=[],
                text="Fatto! Ti ricordo di studiare alle 15:00 e della palestra alle 19:30.",
            )

    brain._client = SimpleNamespace(models=FakeModels())

    reply = asyncio.run(
        brain.handle_message(
            user_id="393401112223",
            channel="whatsapp",
            text="Jarvis, ricordami oggi di studiare e stasera di andare in palestra",
        )
    )

    assert "15:00" in reply and "19:30" in reply
    pending = storage.list_reminders(user_id="393401112223", status="pending")
    assert len(pending) == 2
    assert [r.title for r in pending] == ["Studiare", "Andare in palestra"]


def test_voice_cleanup_and_audio_transcription(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from jarvis.brain import JarvisBrain
    from jarvis.voice import clean_text_for_speech

    assert clean_text_for_speech("🔔 *Promemoria*: `palestra`") == "Attenzione. Promemoria: palestra"

    cfg = _make_settings(tmp_path, gemini_api_key="fake-test-key")
    storage = Storage(sqlite_path=cfg.sqlite_path)
    brain = JarvisBrain(settings=cfg, storage=storage)

    calls = {"n": 0}

    class FakeVoiceModels:
        def generate_content(self, *, model, contents, config):
            calls["n"] += 1
            if calls["n"] == 1:
                return SimpleNamespace(text="Ricordami stasera di fare stretching", function_calls=[], candidates=[])
            return SimpleNamespace(text="Certamente, ti avviso stasera per fare stretching.", function_calls=[], candidates=[])

    brain._client = SimpleNamespace(models=FakeVoiceModels())
    transcript, reply = asyncio.run(
        brain.handle_message_detailed(
            user_id="web_local",
            channel="web",
            audio_bytes=b"fake-audio-bytes",
            audio_mime_type="audio/webm",
        )
    )

    assert transcript == "Ricordami stasera di fare stretching"
    assert "stretching" in reply
    saved_msgs = storage.get_recent_messages(user_id="web_local", limit=5)
    assert saved_msgs[0].content == "🎤 Ricordami stasera di fare stretching"


def test_lists_notes_expenses_and_recurring_reminders(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo
    from jarvis.scheduler import compute_next_recurring_slot

    cfg = _make_settings(tmp_path)
    storage = Storage(sqlite_path=cfg.sqlite_path)
    ctx = ToolContext(storage=storage, settings=cfg, user_id="u2", channel="whatsapp")
    tools = {fn.__name__: fn for fn in build_tools_for_context(ctx)}

    # Liste (spesa)
    assert tools["aggiungi_a_lista"](elementi="pollo, riso, uova", lista="spesa")["totale_in_lista"] == 3
    assert len(tools["leggi_lista"](lista="spesa")["elementi"]) == 3
    assert tools["rimuovi_da_lista"](elemento="uova", lista="spesa")["rimossi"] == 1
    assert len(tools["leggi_lista"](lista="spesa")["elementi"]) == 2
    assert tools["svuota_lista"](lista="spesa")["elementi_rimossi"] == 2

    # Note (Secondo Cervello)
    assert tools["salva_nota"](titolo="Codice garage", contenuto="4821")["ok"]
    found = tools["cerca_note"](parola_chiave="garage")
    assert found["totale"] == 1 and found["note"][0]["contenuto"] == "4821"

    # Spese
    assert tools["registra_spesa"](importo=45.5, categoria="benzina", descrizione="Eni")["ok"]
    assert tools["registra_spesa"](importo=14.5, categoria="cibo", descrizione="Pranzo")["ok"]
    summary = tools["riepilogo_spese"](periodo="mese")
    assert summary["totale_euro"] == 60.0
    assert summary["per_categoria"]["benzina"] == 45.5

    # Ricorrenza settimanale (mercoledì 25/11/2026 -> prossimo lunedì o giovedì = giovedì 26/11 alle 19:00)
    tz = ZoneInfo("Europe/Rome")
    now = datetime(2026, 11, 25, 19, 1, tzinfo=tz)  # mercoledì
    sched = datetime(2026, 11, 25, 19, 0, tzinfo=tz)
    nxt = compute_next_recurring_slot(sched, now, "weekly:mon,thu")
    assert nxt is not None and nxt.weekday() == 3 and nxt.hour == 19 and nxt.minute == 0


def test_pin_lock_and_elevenlabs_voice_listing(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, web_access_pin="4321", elevenlabs_api_key="el-test-key")
    app = create_app(cfg)

    with TestClient(app) as client:
        # Senza PIN -> /api/state bloccato 401, /health resta pubblico
        assert client.get("/health").status_code == 200
        assert client.get("/api/state").status_code == 401
        assert client.post("/api/auth/verify", json={"pin": "0000"}).status_code == 401
        assert client.post("/api/auth/verify", json={"pin": "4321"}).status_code == 200
        assert client.get("/api/state", headers={"X-Jarvis-Pin": "4321"}).status_code == 200

        # Con ELEVENLABS_API_KEY impostata, le voci cinema sono elencate e predefinite
        voices = client.get("/api/voices").json()
        assert voices["elevenlabs_configured"] is True
        assert voices["default"] == "elevenlabs:jarvis"
        assert "elevenlabs:stark" in voices["voices"]


def test_important_dates_7d_and_same_day_alerts(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Rome")
    cfg = _make_settings(tmp_path)
    storage = Storage(sqlite_path=cfg.sqlite_path)
    ctx = ToolContext(storage=storage, settings=cfg, user_id="393398512627", channel="whatsapp")
    tools = {fn.__name__: fn for fn in build_tools_for_context(ctx)}

    assert tools["salva_scadenza"](titolo="Compleanno Luca", data_yyyy_mm_dd="2000-12-03", tipo="compleanno")["ok"]
    assert tools["salva_scadenza"](titolo="Bollo auto", data_yyyy_mm_dd="2026-11-26", tipo="scadenza")["ok"]
    assert tools["lista_scadenze"]()["totale"] == 2

    wa_mock = AsyncMock()
    scheduler = ReminderScheduler(storage=storage, channels={"whatsapp": wa_mock})

    # 26/11/2026 ore 09:05 -> Bollo auto è OGGI (0d), Compleanno Luca (03/12) è tra 7 giorni (7d)!
    now = datetime(2026, 11, 26, 9, 5, tzinfo=tz)
    sent = asyncio.run(scheduler.process_due_important_dates(now_local=now))
    assert sent == 2
    assert wa_mock.send_text.await_count == 2

    # Un secondo giro nello stesso giorno NON deve inviare doppioni
    assert asyncio.run(scheduler.process_due_important_dates(now_local=now)) == 0


def test_proactive_automations_checkin_weekly_report_and_study_coach(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Rome")
    cfg = _make_settings(tmp_path)
    storage = Storage(sqlite_path=cfg.sqlite_path)
    ctx = ToolContext(storage=storage, settings=cfg, user_id="393398512627", channel="whatsapp")
    tools = {fn.__name__: fn for fn in build_tools_for_context(ctx)}

    # Attiva tutte le automazioni in un solo comando
    act = tools["imposta_automazione"](tipo="tutte", attivo=True, citta="Milano")
    assert act["ok"] and len(act["aggiornate"]) == 4

    # Registra check-in, spesa e argomento di studio
    assert tools["salva_checkin_giornaliero"](studiato=True, allenato=True, riassunto="Ottima giornata")["ok"]
    assert tools["registra_spesa"](importo=35.0, categoria="benzina", descrizione="Eni")["ok"]
    t_res = tools["aggiungi_argomento_studio"](argomento="Transazioni ACID SQL", appunti="Atomicità, Consistenza")
    assert t_res["ok"]
    assert tools["registra_risposta_quiz"](argomento_id=t_res["id"], corretta=False)["sbagliate"] == 1

    wa_mock = AsyncMock()
    scheduler = ReminderScheduler(storage=storage, channels={"whatsapp": wa_mock})

    # 1. Quiz studio alle 13:05
    sent_quiz = asyncio.run(scheduler.process_due_automations(now_local=datetime(2026, 11, 26, 13, 5, tzinfo=tz)))
    assert sent_quiz >= 1
    assert any("Mini-Quiz Jarvis" in call.args[1] for call in wa_mock.send_text.await_args_list)

    # 2. Check-in serale alle 21:35
    wa_mock.reset_mock()
    sent_ci = asyncio.run(scheduler.process_due_automations(now_local=datetime(2026, 11, 26, 21, 35, tzinfo=tz)))
    assert sent_ci == 1
    assert "Check-in serale" in wa_mock.send_text.await_args_list[0].args[1]

    # 3. Report domenicale (domenica 29/11/2026 ore 20:05)
    wa_mock.reset_mock()
    sent_rep = asyncio.run(scheduler.process_due_automations(now_local=datetime(2026, 11, 29, 20, 5, tzinfo=tz)))
    assert sent_rep == 1
    rep_text = wa_mock.send_text.await_args_list[0].args[1]
    assert "Report della settimana" in rep_text and "35.00€" in rep_text


def test_whatsapp_image_parsing_and_link_ssrf_guard() -> None:
    from jarvis.tools.web_search import _fetch_article_text

    img_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.img1",
                                    "from": "393398512627",
                                    "type": "image",
                                    "image": {
                                        "id": "img-123",
                                        "mime_type": "image/jpeg",
                                        "caption": "Scontrino cena",
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    msgs = WhatsAppChannel.extract_incoming_messages(img_payload)
    assert len(msgs) == 1
    assert msgs[0].msg_type == "image"
    assert msgs[0].media_id == "img-123"
    assert msgs[0].text == "Scontrino cena"

    # SSRF guard blocca indirizzi locali/privati
    assert _fetch_article_text("http://127.0.0.1:8000/health")["ok"] is False
    assert _fetch_article_text("http://192.168.1.1/admin")["ok"] is False


def test_smart_model_routing_heuristic() -> None:
    from jarvis.brain import JarvisBrain

    # Comandi brevi -> modello veloce (flash-lite)
    assert JarvisBrain._needs_smart_model(text="Ricordami di bere", has_image=False) is False
    assert JarvisBrain._needs_smart_model(text="Fatto", has_image=False) is False
    assert JarvisBrain._needs_smart_model(text="Ho speso 20 euro di benzina", has_image=False) is False

    # Foto, spiegazioni, email, link -> modello Smart (gemini-4-hydrogen)
    assert JarvisBrain._needs_smart_model(text="", has_image=True) is True
    assert JarvisBrain._needs_smart_model(text="Spiegami le transazioni ACID in Postgres", has_image=False) is True
    assert JarvisBrain._needs_smart_model(text="Scrivimi una mail per il cliente", has_image=False) is True
    assert JarvisBrain._needs_smart_model(text="Riassumi https://example.com/articolo", has_image=False) is True





