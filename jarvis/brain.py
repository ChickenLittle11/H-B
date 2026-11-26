from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime
from typing import Any

from jarvis.config import Settings
from jarvis.storage import Storage
from jarvis.tools import ToolContext, build_tools_for_context

logger = logging.getLogger(__name__)

_ITALIAN_DAYS = (
    "lunedì",
    "martedì",
    "mercoledì",
    "giovedì",
    "venerdì",
    "sabato",
    "domenica",
)


class JarvisBrain:
    """Cervello AI di Jarvis basato su Google Gemini con Tool Calling e comprensione audio nativa."""

    def __init__(self, settings: Settings, storage: Storage) -> None:
        self.settings = settings
        self.storage = storage
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if not self.settings.gemini_configured:
            raise RuntimeError("GEMINI_API_KEY non configurata.")
        if self._client is None:
            from google import genai
            from google.genai import types

            self._client = genai.Client(
                api_key=self.settings.gemini_api_key,
                http_options=types.HttpOptions(
                    retry_options=types.HttpRetryOptions(attempts=1)
                ),
            )
        return self._client

    def _build_system_instruction(self, user_id: str, now: datetime) -> str:
        day_name = _ITALIAN_DAYS[now.weekday()]
        preferences = self.storage.get_preferences(user_id=user_id)
        if preferences:
            prefs_text = "\n".join(f"- {k}: {v}" for k, v in preferences.items())
        else:
            prefs_text = "(nessuna preferenza salvata finora)"

        return (
            f"Sei Jarvis, l'assistente personale vocale di {self.settings.user_name}.\n"
            f"Data e ora attuali ({self.settings.timezone_name}): "
            f"{day_name} {now.strftime('%d/%m/%Y %H:%M:%S')} (ISO: {now.isoformat()}).\n\n"
            "Orari predefiniti SOLO quando l'utente nomina una fascia della giornata ('domani mattina', 'stasera'):\n"
            f"- mattina: {self.settings.default_morning_time}\n"
            f"- pomeriggio: {self.settings.default_afternoon_time}\n"
            f"- stasera / sera: {self.settings.default_evening_time}\n"
            f"- Intervallo predefinito per promemoria persistenti (senza orario): ogni {self.settings.default_repeat_minutes} minuti "
            f"(fascia silenziosa notturna: {self.settings.quiet_hours_start}–{self.settings.quiet_hours_end}).\n\n"
            f"Preferenze e abitudini memorizzate dell'utente:\n{prefs_text}\n\n"
            "Regole operative:\n"
            "1. Rispondi sempre in italiano naturale, brillante, sicuro e diretto (stile elegante e leggermente ironico alla J.A.R.V.I.S. / Tony Stark, mai rigido o da call center). "
            "Sii comunque breve e chiaro: HAI UNA VERA VOCE (quando l'utente manda un vocale o ti chiede di parlargli a voce, il sistema converte automaticamente la tua risposta in un vero messaggio audio su WhatsApp). "
            "Non dire MAI che non puoi parlare o che non supporti i messaggi vocali!\n"
            "2. Hai accesso a moltissimi strumenti: promemoria (fissi, ricorrenti, persistenti), liste (spesa, ecc.), note ('secondo cervello'), "
            "spese, meteo live, briefing mattutino, scadenze/compleanni, check-in serale, report domenicale, allerta pioggia, "
            "coach di studio (quiz), ricerca web e lettura link. Combinali liberamente!\n"
            "3. REGOLA FONDAMENTALE SUI PROMEMORIA:\n"
            "   - Se l'utente NON specifica alcun orario (es. 'ricordami di bere tanto'): "
            "NON inventare le 15:00! Chiama `crea_promemoria` lasciando `data_ora_iso=\"\"` e `ripeti_ogni_minuti`="
            f"{self.settings.default_repeat_minutes} (o l'intervallo richiesto). Continuerà finché non risponde 'fatto'.\n"
            "   - Se SPECIFICA un orario (es. 'alle 18:15', 'tra 5 minuti', 'stasera alle 21'): "
            "passa `data_ora_iso` esatto nel futuro e `ripeti_ogni_minuti=0` (arriverà una sola volta chiedendo conferma).\n"
            "   - Se chiede una ricorrenza (es. 'ogni giorno alle 21', 'ogni lunedì e giovedì alle 19'): "
            "imposta `data_ora_iso` alla prima occorrenza futura e `ricorrenza` = 'daily', 'weekdays' o 'weekly:mon,thu'.\n"
            "4. CONFERMA ('fatto', 'completato', 'stop'): chiama prima `lista_promemoria` e poi `completa_promemoria`.\n"
            "5. FOTO / IMMAGINI (scontrini, bollette, appunti):\n"
            "   - Scontrino/ricevuta: leggi importo, negozio e categoria e chiama subito `registra_spesa`.\n"
            "   - Bolletta/appuntamento con data di scadenza: estrai data e importo e chiama `salva_scadenza` o `crea_promemoria`.\n"
            "   - Appunti/slide di studio: riassumi i punti chiave e salva con `aggiungi_argomento_studio` o `salva_nota` se utile.\n"
            "6. AUTOMAZIONI PROATTIVE & CHECK-IN:\n"
            "   - Usa `imposta_automazione` per attivare/modificare check-in serale, report domenicale, allerta pioggia o quiz studio (o 'tutte').\n"
            "   - Se l'utente risponde al check-in serale raccontando com'è andata la giornata, chiama `salva_checkin_giornaliero` (e crea eventuali promemoria per domani!).\n"
            "7. COACH DI STUDIO: quando l'utente risponde a un quiz di studio, valuta con chiarezza la risposta, correggila brevemente e chiama `registra_risposta_quiz`.\n"
            "8. LINK & RIASSUNTI: se l'utente incolla un link (http/https), chiama `leggi_link` e riassumilo in massimo 5 punti chiari (adatti anche all'ascolto in auto).\n"
            "9. BOZZA EMAIL / MESSAGGI: se l'utente detta un'idea grezza per un'email o un messaggio da inviare a qualcuno, "
            "scrivi direttamente il testo pronto da copiare e incollare, pulito e senza preamboli inutili.\n"
            "10. Non inventare mai risultati o conferme se non hai effettivamente chiamato lo strumento corrispondente."
        )

    @staticmethod
    def _coerce_args(fn: Any, raw_args: dict[str, Any]) -> dict[str, Any]:
        """Converte tipi semplici (int/float/bool) restituiti dai modelli LLM."""
        sig = inspect.signature(fn)
        coerced: dict[str, Any] = {}
        for name, value in (raw_args or {}).items():
            param = sig.parameters.get(name)
            if param is None:
                continue
            ann = param.annotation
            if ann in (bool, "bool") and isinstance(value, str):
                coerced[name] = value.strip().lower() in {"1", "true", "yes", "si", "sì", "on"}
                continue
            if ann in (int, "int") and isinstance(value, (float, str)):
                try:
                    coerced[name] = int(float(value))
                    continue
                except ValueError:
                    pass
            elif ann in (float, "float") and isinstance(value, (int, str)):
                try:
                    coerced[name] = float(str(value).replace(",", "."))
                    continue
                except ValueError:
                    pass
            coerced[name] = value
        return coerced

    @staticmethod
    def _needs_smart_model(*, text: str, has_image: bool = False) -> bool:
        """Usa il modello Smart (es. gemini-4-hydrogen) per foto, spiegazioni, email, riassunti e richieste complesse."""
        if has_image:
            return True
        low = (text or "").strip().lower()
        if len(low) >= 140 or "http://" in low or "https://" in low:
            return True
        smart_triggers = (
            "spiegami",
            "spiega",
            "riassumi",
            "riassunto",
            "analizza",
            "analisi",
            "scrivi una mail",
            "scrivimi una mail",
            "scrivi un'email",
            "scrivimi un'email",
            "scrivi un messaggio",
            "scrivimi un messaggio",
            "bozza",
            "confronta",
            "consigliami",
            "piano di studio",
            "pensa bene",
            "approfondisci",
            "perché",
            "come funziona",
            "differenza tra",
            "quiz",
        )
        return any(t in low for t in smart_triggers)

    def _run_gemini_sync(
        self,
        *,
        user_id: str,
        channel: str,
        text: str | None = None,
        audio_bytes: bytes | None = None,
        audio_mime_type: str = "audio/ogg",
        image_bytes: bytes | None = None,
        image_mime_type: str = "image/jpeg",
    ) -> str:
        from google.genai import types

        client = self._get_client()
        ctx = ToolContext(
            storage=self.storage,
            settings=self.settings,
            user_id=user_id,
            channel=channel,
        )
        now = ctx.now()
        tools = build_tools_for_context(ctx)
        tools_by_name = {fn.__name__: fn for fn in tools}

        # Costruisce la cronologia recente per capire follow-up (es. "spostalo alle 20", risposta a quiz o check-in)
        history = self.storage.get_recent_messages(user_id=user_id, limit=12)
        contents: list[Any] = []
        for msg in history:
            if msg.role == "user":
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=msg.content)]))
            elif msg.role in ("assistant", "reminder"):
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=msg.content)]))

        current_parts: list[Any] = []
        if image_bytes:
            clean_img_mime = image_mime_type.split(";")[0].strip() or "image/jpeg"
            current_parts.append(types.Part.from_bytes(data=image_bytes, mime_type=clean_img_mime))
            caption = (text or "").strip()
            img_prompt = (
                f"L'utente ha inviato questa immagine con il messaggio: '{caption}'. "
                "Analizzala ed esegui gli strumenti adatti (es. registra_spesa per scontrini, salva_scadenza/crea_promemoria per bollette o appuntamenti, aggiungi_argomento_studio/salva_nota per appunti)."
                if caption
                else "L'utente ha inviato questa immagine senza didascalia. "
                "Analizzala subito: se è uno scontrino registra la spesa con `registra_spesa`; "
                "se è una bolletta o un appuntamento con scadenza salvala con `salva_scadenza` o `crea_promemoria`; "
                "se sono appunti o slide riassumili e proponi di aggiungerli allo studio; altrimenti aiutalo in italiano."
            )
            current_parts.append(types.Part.from_text(text=img_prompt))
        elif audio_bytes:
            clean_mime = audio_mime_type.split(";")[0].strip() or "audio/ogg"
            current_parts.append(types.Part.from_bytes(data=audio_bytes, mime_type=clean_mime))
            prompt_hint = (
                text.strip()
                if text and text.strip()
                else "Ascolta il messaggio vocale dell'utente, esegui la sua richiesta usando gli strumenti disponibili e rispondi in italiano."
            )
            current_parts.append(types.Part.from_text(text=prompt_hint))
        else:
            current_parts.append(types.Part.from_text(text=(text or "").strip()))

        contents.append(types.Content(role="user", parts=current_parts))

        config = types.GenerateContentConfig(
            system_instruction=self._build_system_instruction(user_id=user_id, now=now),
            tools=tools,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.3,
        )

        use_smart = self._needs_smart_model(text=text or "", has_image=bool(image_bytes))
        primary_models = (
            (self.settings.gemini_smart_model, self.settings.gemini_model, *self.settings.gemini_fallback_models)
            if use_smart
            else (self.settings.gemini_model, *self.settings.gemini_fallback_models)
        )
        candidate_models: list[str] = []
        for m in primary_models:
            if m and m not in candidate_models:
                candidate_models.append(m)
        if use_smart:
            logger.info("Routing Smart attivo (%s) per %s", candidate_models[0], user_id)

        active_model_idx = 0

        def _call_model() -> Any:
            import time

            nonlocal active_model_idx
            last_exc: Exception | None = None
            retry_delays = (0.0, 2.0, 4.0)

            for attempt_idx, delay in enumerate(retry_delays):
                if delay > 0:
                    logger.warning("Picco di carico Gemini: riprovo tra %.1fs (tentativo %d/%d)...", delay, attempt_idx + 1, len(retry_delays))
                    time.sleep(delay)
                    # Al retry ripartiamo dal modello principale (spesso 3.5-flash-lite torna subito su)
                    active_model_idx = 0

                saw_transient = False
                for idx in range(active_model_idx, len(candidate_models)):
                    model_name = candidate_models[idx]
                    try:
                        resp = client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                        active_model_idx = idx
                        return resp
                    except Exception as exc:
                        err_text = str(exc)
                        is_retryable = any(
                            code in err_text
                            for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND")
                        )
                        if is_retryable:
                            saw_transient = True
                            last_exc = exc
                            if idx + 1 < len(candidate_models):
                                logger.warning(
                                    "Modello %s non disponibile (%s), provo fallback %s",
                                    model_name,
                                    type(exc).__name__,
                                    candidate_models[idx + 1],
                                )
                                continue
                            break
                        raise

                if not saw_transient:
                    break

            assert last_exc is not None
            raise last_exc

        max_rounds = 6
        final_text = ""

        for _ in range(max_rounds):
            response = _call_model()

            function_calls = response.function_calls or []
            if not function_calls:
                final_text = (response.text or "").strip()
                break

            # Aggiunge la risposta del modello (con le richieste di tool) alla conversazione
            if response.candidates and response.candidates[0].content:
                contents.append(response.candidates[0].content)

            tool_response_parts: list[Any] = []
            for fc in function_calls:
                fn_name = fc.name or ""
                fn = tools_by_name.get(fn_name)
                if fn is None:
                    result: dict[str, Any] = {"ok": False, "errore": f"Strumento '{fn_name}' non trovato."}
                else:
                    try:
                        args = self._coerce_args(fn, dict(fc.args or {}))
                        logger.info("Jarvis esegue tool %s(%s) per %s", fn_name, args, user_id)
                        result = fn(**args)
                    except Exception as exc:
                        logger.exception("Errore durante l'esecuzione del tool %s", fn_name)
                        result = {"ok": False, "errore": str(exc)}

                tool_response_parts.append(
                    types.Part.from_function_response(name=fn_name, response=result)
                )

            contents.append(types.Content(role="user", parts=tool_response_parts))

        return final_text or "Fatto! Dimmi pure se ti serve altro."

    def _run_groq_sync(self, *, user_id: str, channel: str, text: str) -> str:
        """Cervello di riserva gratuito (Groq Llama 3.3 70B) con tool calling se Gemini è saturo."""
        import json
        import httpx

        ctx = ToolContext(storage=self.storage, settings=self.settings, user_id=user_id, channel=channel)
        now = ctx.now()
        tools = build_tools_for_context(ctx)
        tools_by_name = {fn.__name__: fn for fn in tools}

        def _py_to_json_type(ann: Any) -> str:
            if ann in (int, "int"):
                return "integer"
            if ann in (float, "float"):
                return "number"
            if ann in (bool, "bool"):
                return "boolean"
            return "string"

        openai_tools: list[dict[str, Any]] = []
        for fn in tools:
            sig = inspect.signature(fn)
            props: dict[str, Any] = {}
            required: list[str] = []
            for p_name, param in sig.parameters.items():
                props[p_name] = {"type": _py_to_json_type(param.annotation)}
                if param.default is inspect.Parameter.empty:
                    required.append(p_name)
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": fn.__name__,
                        "description": (inspect.getdoc(fn) or fn.__name__)[:500],
                        "parameters": {"type": "object", "properties": props, "required": required},
                    },
                }
            )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._build_system_instruction(user_id=user_id, now=now)}
        ]
        for msg in self.storage.get_recent_messages(user_id=user_id, limit=10):
            role = "user" if msg.role == "user" else "assistant"
            messages.append({"role": role, "content": msg.content})
        messages.append({"role": "user", "content": text.strip()})

        headers = {
            "Authorization": f"Bearer {self.settings.groq_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=25.0) as http_client:
            for _ in range(6):
                resp = http_client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers=headers,
                    json={
                        "model": self.settings.groq_model,
                        "messages": messages,
                        "tools": openai_tools,
                        "tool_choice": "auto",
                        "temperature": 0.3,
                    },
                )
                resp.raise_for_status()
                choice_msg = resp.json()["choices"][0]["message"]
                tool_calls = choice_msg.get("tool_calls") or []
                if not tool_calls:
                    return str(choice_msg.get("content") or "").strip() or "Fatto!"

                messages.append(choice_msg)
                for tc in tool_calls:
                    fn_name = tc["function"]["name"]
                    fn = tools_by_name.get(fn_name)
                    try:
                        raw_args = json.loads(tc["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        raw_args = {}
                    if fn is None:
                        res: dict[str, Any] = {"ok": False, "errore": f"Strumento '{fn_name}' non trovato."}
                    else:
                        try:
                            args = self._coerce_args(fn, raw_args)
                            logger.info("Jarvis (Groq) esegue tool %s(%s) per %s", fn_name, args, user_id)
                            res = fn(**args)
                        except Exception as exc:
                            res = {"ok": False, "errore": str(exc)}
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(res, ensure_ascii=False),
                        }
                    )
        return "Fatto! Dimmi pure se ti serve altro."

    def _transcribe_audio_sync(self, audio_bytes: bytes, audio_mime_type: str) -> str:
        """Trascrive un messaggio vocale in testo italiano usando il modello Flash più veloce."""
        from google.genai import types

        client = self._get_client()
        clean_mime = audio_mime_type.split(";")[0].strip() or "audio/ogg"
        # Preferisce il modello lite per trascrizione ultra-rapida (~0.8s) con fallback
        transcription_models: list[str] = []
        for m in ("gemini-3.5-flash-lite", self.settings.gemini_model, *self.settings.gemini_fallback_models):
            if m and m not in transcription_models:
                transcription_models.append(m)

        parts = [
            types.Part.from_bytes(data=audio_bytes, mime_type=clean_mime),
            types.Part.from_text(
                text=(
                    "Trascrivi fedelmente parola per parola questo messaggio vocale in italiano. "
                    "Restituisci SOLO il testo trascritto, senza virgolette, senza prefissi e senza commenti."
                )
            ),
        ]
        config = types.GenerateContentConfig(temperature=0.0)

        for idx, model_name in enumerate(transcription_models):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[types.Content(role="user", parts=parts)],
                    config=config,
                )
                transcript = (resp.text or "").strip().strip('"').strip("«»").strip()
                if transcript:
                    return transcript
            except Exception as exc:
                if idx + 1 < len(transcription_models):
                    logger.warning("Trascrizione fallita su %s (%s), provo fallback", model_name, type(exc).__name__)
                    continue
                logger.warning("Impossibile trascrivere l'audio: %s", exc)
        return ""

    def _generate_study_quiz_sync(self, topic: str, notes: str = "") -> str:
        from google.genai import types

        client = self._get_client()
        extra = f"\nAppunti dell'utente:\n{notes}" if notes.strip() else ""
        prompt = (
            f"Sei Jarvis, il coach di studio personale di {self.settings.user_name}.\n"
            f"Genera UNA sola domanda flash chiara, stimolante e concisa in italiano (massimo 2-3 righe) "
            f"sull'argomento: '{topic}'.{extra}\n"
            "Non dare la risposta adesso: invitalo a risponderti qui su WhatsApp!"
        )
        for model_name in (self.settings.gemini_model, *self.settings.gemini_fallback_models):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[types.Content(role="user", parts=[types.Part.from_text(text=prompt)])],
                    config=types.GenerateContentConfig(temperature=0.7),
                )
                txt = (resp.text or "").strip()
                if txt:
                    return txt
            except Exception:
                continue
        return f"Spiegami in 2 righe i concetti chiave di *{topic}*!"

    async def generate_study_quiz(self, topic: str, notes: str = "") -> str:
        if not self.settings.gemini_configured:
            return f"Spiegami in 2 righe i concetti chiave di *{topic}*!"
        try:
            return await asyncio.to_thread(self._generate_study_quiz_sync, topic, notes)
        except Exception:
            return f"Spiegami in 2 righe i concetti chiave di *{topic}*!"

    async def handle_message_detailed(
        self,
        *,
        user_id: str,
        channel: str,
        text: str | None = None,
        audio_bytes: bytes | None = None,
        audio_mime_type: str = "audio/ogg",
        image_bytes: bytes | None = None,
        image_mime_type: str = "image/jpeg",
    ) -> tuple[str, str]:
        """Elabora un messaggio testuale, vocale o con immagine e restituisce (trascrizione_o_testo, risposta)."""
        transcript = (text or "").strip()

        if not self.settings.gemini_configured:
            user_log_text = transcript or ("📷 [Immagine]" if image_bytes else "🎤 [Messaggio vocale]")
            reply = (
                "Ciao! Il mio cervello AI non è ancora collegato.\n"
                "Ottieni una chiave gratuita su https://aistudio.google.com/apikey, "
                "inseriscila come GEMINI_API_KEY nel file .env (o nelle variabili cloud) e riavviami!"
            )
            self.storage.add_message(user_id=user_id, channel=channel, role="user", content=user_log_text)
            self.storage.add_message(user_id=user_id, channel=channel, role="assistant", content=reply)
            return user_log_text, reply

        audio_for_reasoning: bytes | None = audio_bytes
        if audio_bytes and not transcript and not image_bytes:
            try:
                transcript = await asyncio.to_thread(
                    self._transcribe_audio_sync,
                    audio_bytes,
                    audio_mime_type,
                )
            except Exception:
                logger.exception("Errore inatteso durante la trascrizione audio")
                transcript = ""

            if transcript:
                audio_for_reasoning = None

        if image_bytes:
            user_log_text = f"📷 {transcript}" if transcript else "📷 [Immagine]"
        elif audio_bytes and transcript:
            user_log_text = f"🎤 {transcript}"
        else:
            user_log_text = transcript or "🎤 [Messaggio vocale]"

        try:
            reply = await asyncio.to_thread(
                self._run_gemini_sync,
                user_id=user_id,
                channel=channel,
                text=transcript or text,
                audio_bytes=audio_for_reasoning,
                audio_mime_type=audio_mime_type,
                image_bytes=image_bytes,
                image_mime_type=image_mime_type,
            )
        except Exception as exc:
            logger.exception("Errore durante la chiamata a Gemini per %s", user_id)
            effective_text = (transcript or text or "").strip()
            if self.settings.groq_api_key and effective_text and not image_bytes:
                try:
                    logger.warning("Passo al cervello di riserva Groq (%s) per %s", self.settings.groq_model, user_id)
                    reply = await asyncio.to_thread(
                        self._run_groq_sync,
                        user_id=user_id,
                        channel=channel,
                        text=effective_text,
                    )
                except Exception:
                    logger.exception("Anche il backup Groq ha fallito per %s", user_id)
                    reply = "I server AI gratuiti sono momentaneamente molto carichi. Riprova tra qualche secondo!"
            else:
                err_str = str(exc)
                if "API_KEY_INVALID" in err_str or "401" in err_str:
                    reply = "La chiave GEMINI_API_KEY sembra non valida. Controllala su Render."
                elif "503" in err_str or "UNAVAILABLE" in err_str:
                    reply = "I server gratuiti di Google hanno un picco di traffico proprio ora. Riprova tra qualche secondo!"
                elif "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    reply = "Ho raggiunto temporaneamente il limite gratuito al minuto di Gemini. Riprova tra qualche secondo!"
                else:
                    reply = f"Scusa, ho avuto un piccolo intoppo tecnico ({type(exc).__name__}). Riprova tra un attimo."

        self.storage.add_message(user_id=user_id, channel=channel, role="user", content=user_log_text)
        self.storage.add_message(user_id=user_id, channel=channel, role="assistant", content=reply)
        return transcript, reply

    async def handle_message(
        self,
        *,
        user_id: str,
        channel: str,
        text: str | None = None,
        audio_bytes: bytes | None = None,
        audio_mime_type: str = "audio/ogg",
        image_bytes: bytes | None = None,
        image_mime_type: str = "image/jpeg",
    ) -> str:
        """Elabora un messaggio testuale, vocale o con immagine, aggiorna la cronologia e restituisce la risposta."""
        _transcript, reply = await self.handle_message_detailed(
            user_id=user_id,
            channel=channel,
            text=text,
            audio_bytes=audio_bytes,
            audio_mime_type=audio_mime_type,
            image_bytes=image_bytes,
            image_mime_type=image_mime_type,
        )
        return reply
