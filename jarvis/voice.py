from __future__ import annotations

import logging
import re

import httpx

logger = logging.getLogger(__name__)

# Voce di fallback gratuito illimitato (Microsoft Neural HD)
DEFAULT_FREE_VOICE = "it-IT-GiuseppeMultilingualNeural"
DEFAULT_JARVIS_VOICE = DEFAULT_FREE_VOICE

# Preset voci ufficiali ElevenLabs 2026 (funzionano sul piano FREE API 10k char/mese con eleven_multilingual_v2!)
ELEVENLABS_PRESETS: dict[str, tuple[str, str]] = {
    "elevenlabs:jarvis": ("6WwXjDDEMyNmFG95zycZ", "Cinema J.A.R.V.I.S. — Eldrin (Baritono elegante)"),
    "elevenlabs:finley": ("fnYMz3F5gMEDGMWcH1ex", "Cinema AI — Finley (Nitido e posato)"),
    "elevenlabs:stark": ("7QN34D2r3hCNwbOYIeK0", "Cinema Stark — Warren (Brillante e sicuro)"),
    "elevenlabs:caleb": ("AaOhDHYJ1XLZk74lXhdE", "Cinema Guida — Caleb (Caldo e naturale)"),
}

EDGE_VOICES: dict[str, str] = {
    "it-IT-GiuseppeMultilingualNeural": "Giuseppe HD (Italiano pulito — gratis)",
    "en-US-AndrewMultilingualNeural": "Andrew HD (Stile Stark/Copilot — gratis)",
    "en-US-BrianMultilingualNeural": "Brian HD (Caldo naturale — gratis)",
    "it-IT-DiegoNeural": "Diego (Classico — gratis)",
    "it-IT-ElsaNeural": "Elsa (Femminile — gratis)",
}

AVAILABLE_VOICES: dict[str, str] = {
    **{k: label for k, (_vid, label) in ELEVENLABS_PRESETS.items()},
    **EDGE_VOICES,
}

_MARKDOWN_CLEANUP = re.compile(r"[*_`#~>|]+")
_WHITESPACE_CLEANUP = re.compile(r"\s+")
_CACHED_FALLBACK_EL_VOICE: str | None = None


def clean_text_for_speech(text: str) -> str:
    """Pulisce markdown ed emoji rumorose così Jarvis parla in modo pulito e naturale."""
    cleaned = _MARKDOWN_CLEANUP.sub("", text)
    cleaned = (
        cleaned.replace("🔔", "Attenzione. ")
        .replace("⏰", "")
        .replace("🎤", "")
        .replace("👉", "")
        .replace("✅", "")
        .replace("☀️", "")
        .replace("🌧️", "")
        .replace("☔", "")
        .replace("📚", "")
        .replace("🌙", "")
        .replace("📊", "")
    )
    cleaned = _WHITESPACE_CLEANUP.sub(" ", cleaned).strip()
    return cleaned[:1000]


def get_available_voices(*, elevenlabs_configured: bool = False) -> dict[str, str]:
    if elevenlabs_configured:
        return dict(AVAILABLE_VOICES)
    return dict(EDGE_VOICES)


def get_default_voice(*, elevenlabs_configured: bool = False, preferred: str = "") -> str:
    if elevenlabs_configured:
        if preferred in AVAILABLE_VOICES:
            return preferred
        return "elevenlabs:jarvis"
    if preferred in EDGE_VOICES:
        return preferred
    return DEFAULT_FREE_VOICE


async def _discover_account_male_voice(api_key: str) -> str | None:
    """Se un Voice ID preset non fosse disponibile sull'account, rileva automaticamente una voce maschile permessa."""
    global _CACHED_FALLBACK_EL_VOICE
    if _CACHED_FALLBACK_EL_VOICE:
        return _CACHED_FALLBACK_EL_VOICE

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            "https://api.elevenlabs.io/v1/voices",
            headers={"xi-api-key": api_key},
        )
        if resp.status_code >= 400:
            return None
        voices = resp.json().get("voices") or []

    # Cerca prima voci maschili eleganti/baritoni tra quelle autorizzate sull'account
    for v in voices:
        labels = v.get("labels") or {}
        if str(labels.get("gender", "")).lower() == "male":
            _CACHED_FALLBACK_EL_VOICE = str(v.get("voice_id") or "")
            if _CACHED_FALLBACK_EL_VOICE:
                logger.info("ElevenLabs auto-selezionata voce maschile account: %s (%s)", v.get("name"), _CACHED_FALLBACK_EL_VOICE)
                return _CACHED_FALLBACK_EL_VOICE
    if voices:
        _CACHED_FALLBACK_EL_VOICE = str(voices[0].get("voice_id") or "")
        return _CACHED_FALLBACK_EL_VOICE or None
    return None


async def _post_elevenlabs_tts(
    spoken: str,
    *,
    api_key: str,
    voice_id: str,
    model_id: str,
) -> httpx.Response:
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    payload = {
        "text": spoken,
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.52,
            "similarity_boost": 0.78,
            "style": 0.22,
            "use_speaker_boost": True,
        },
    }
    async with httpx.AsyncClient(timeout=25.0) as client:
        return await client.post(url, headers=headers, json=payload)


async def _synthesize_elevenlabs(
    spoken: str,
    *,
    api_key: str,
    voice_id: str,
    model_id: str = "eleven_multilingual_v2",
) -> bytes:
    resp = await _post_elevenlabs_tts(spoken, api_key=api_key, voice_id=voice_id, model_id=model_id)
    if resp.status_code in (402, 404):
        # Se il preset non è disponibile sul piano/account, rileva automaticamente la miglior voce maschile permessa
        alt_id = await _discover_account_male_voice(api_key)
        if alt_id and alt_id != voice_id:
            resp = await _post_elevenlabs_tts(spoken, api_key=api_key, voice_id=alt_id, model_id=model_id)
    if resp.status_code >= 400:
        raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.content


async def _synthesize_edge(spoken: str, *, voice: str = DEFAULT_FREE_VOICE, rate: str = "+0%") -> bytes:
    import edge_tts

    chosen_voice = voice if voice in EDGE_VOICES else DEFAULT_FREE_VOICE
    communicator = edge_tts.Communicate(spoken, voice=chosen_voice, rate=rate)
    chunks: list[bytes] = []
    async for chunk in communicator.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks)


async def synthesize_speech(
    text: str,
    voice: str = DEFAULT_FREE_VOICE,
    *,
    rate: str = "+0%",
    elevenlabs_api_key: str = "",
    elevenlabs_voice_id: str = "",
    elevenlabs_model_id: str = "eleven_multilingual_v2",
) -> bytes:
    """Sintetizza testo in audio MP3 pulito (ElevenLabs Cinema 2026 + fallback automatico Microsoft HD)."""
    spoken = clean_text_for_speech(text)
    if not spoken:
        return b""

    wants_elevenlabs = voice.startswith("elevenlabs:")
    if wants_elevenlabs and elevenlabs_api_key.strip():
        preset = ELEVENLABS_PRESETS.get(voice)
        vid = preset[0] if preset else (elevenlabs_voice_id or "6WwXjDDEMyNmFG95zycZ")
        if voice == "elevenlabs:jarvis" and elevenlabs_voice_id.strip():
            vid = elevenlabs_voice_id.strip()
        try:
            return await _synthesize_elevenlabs(
                spoken,
                api_key=elevenlabs_api_key.strip(),
                voice_id=vid,
                model_id=elevenlabs_model_id,
            )
        except Exception as exc:
            logger.warning("ElevenLabs non disponibile (%s), fallback automatico su Microsoft HD", exc)

    fallback_voice = voice if voice in EDGE_VOICES else DEFAULT_FREE_VOICE
    return await _synthesize_edge(spoken, voice=fallback_voice, rate=rate)
