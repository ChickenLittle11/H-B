from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from jarvis.channels.base import Channel, format_reminder_text
from jarvis.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IncomingWhatsAppMessage:
    message_id: str
    from_phone: str
    msg_type: str  # "text" | "audio" | other
    text: str = ""
    media_id: str = ""
    mime_type: str = ""
    sender_name: str = ""


class WhatsAppAPIError(RuntimeError):
    def __init__(self, status_code: int, message: str, error_code: int | None = None) -> None:
        super().__init__(f"WhatsApp API error ({status_code}, code={error_code}): {message}")
        self.status_code = status_code
        self.error_code = error_code


class WhatsAppChannel(Channel):
    """Connettore ufficiale WhatsApp Cloud API (Meta)."""

    name = "whatsapp"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def configured(self) -> bool:
        return self.settings.whatsapp_configured

    @property
    def _base_url(self) -> str:
        return f"https://graph.facebook.com/{self.settings.whatsapp_api_version}"

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.whatsapp_access_token}",
            "Content-Type": "application/json",
        }

    def is_sender_allowed(self, phone: str) -> bool:
        allowed = self.settings.whatsapp_allowed_numbers
        if not allowed:
            return True
        normalized = phone.lstrip("+").strip()
        return normalized in {n.lstrip("+").strip() for n in allowed}

    async def _post_message(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.configured:
            raise RuntimeError(
                "WhatsApp Cloud API non configurato. Imposta WHATSAPP_ACCESS_TOKEN e WHATSAPP_PHONE_NUMBER_ID."
            )
        url = f"{self._base_url}/{self.settings.whatsapp_phone_number_id}/messages"
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(url, headers=self._headers, json=payload)

        if response.status_code >= 400:
            error_code: int | None = None
            error_msg = response.text
            try:
                err_json = response.json().get("error", {})
                error_code = err_json.get("code")
                error_msg = err_json.get("message", response.text)
            except Exception:
                pass
            raise WhatsAppAPIError(response.status_code, error_msg, error_code=error_code)

        return response.json()

    async def send_text(self, user_id: str, text: str) -> None:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": user_id.lstrip("+").strip(),
            "type": "text",
            "text": {"preview_url": False, "body": text},
        }
        await self._post_message(payload)

    async def send_audio(
        self,
        user_id: str,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/mpeg",
        filename: str = "jarvis_reply.mp3",
    ) -> None:
        """Carica un audio su Meta Media API e lo invia come messaggio vocale/audio su WhatsApp."""
        if not self.configured:
            raise RuntimeError("WhatsApp Cloud API non configurato.")
        if not audio_bytes:
            return

        upload_url = f"{self._base_url}/{self.settings.whatsapp_phone_number_id}/media"
        auth_headers = {"Authorization": f"Bearer {self.settings.whatsapp_access_token}"}
        async with httpx.AsyncClient(timeout=30.0) as client:
            up_resp = await client.post(
                upload_url,
                headers=auth_headers,
                data={"messaging_product": "whatsapp", "type": mime_type},
                files={"file": (filename, audio_bytes, mime_type)},
            )
        if up_resp.status_code >= 400:
            raise WhatsAppAPIError(up_resp.status_code, up_resp.text)
        media_id = str(up_resp.json().get("id", ""))
        if not media_id:
            raise RuntimeError("Meta Media API non ha restituito un media_id valido.")

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": user_id.lstrip("+").strip(),
            "type": "audio",
            "audio": {"id": media_id},
        }
        await self._post_message(payload)

    async def send_template_reminder(self, user_id: str, title: str, template_name: str) -> None:
        payload = {
            "messaging_product": "whatsapp",
            "to": user_id.lstrip("+").strip(),
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": "it"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": title}],
                    }
                ],
            },
        }
        await self._post_message(payload)

    async def send_reminder(
        self,
        user_id: str,
        title: str,
        *,
        repeat_interval_minutes: int = 0,
        attempt: int = 1,
    ) -> None:
        body = format_reminder_text(
            title,
            repeat_interval_minutes=repeat_interval_minutes,
            attempt=attempt,
            markdown=True,
        )
        try:
            await self.send_text(user_id, body)
        except WhatsAppAPIError as exc:
            # Codice 131047 = fuori dalla finestra gratuita di 24h dall'ultimo messaggio utente
            if exc.error_code == 131047 and self.settings.whatsapp_reminder_template:
                logger.info(
                    "Finestra 24h chiusa per %s, uso template '%s'",
                    user_id,
                    self.settings.whatsapp_reminder_template,
                )
                await self.send_template_reminder(user_id, title, self.settings.whatsapp_reminder_template)
            else:
                raise

    async def mark_as_read(self, message_id: str) -> None:
        if not self.configured or not message_id:
            return
        try:
            await self._post_message(
                {
                    "messaging_product": "whatsapp",
                    "status": "read",
                    "message_id": message_id,
                }
            )
        except Exception as exc:
            logger.debug("Impossibile marcare il messaggio %s come letto: %s", message_id, exc)

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        """Scarica un messaggio vocale/media da Meta Graph API e restituisce (bytes, mime_type)."""
        if not self.configured:
            raise RuntimeError("WhatsApp Cloud API non configurato.")

        auth_headers = {"Authorization": f"Bearer {self.settings.whatsapp_access_token}"}
        async with httpx.AsyncClient(timeout=30.0) as client:
            meta_resp = await client.get(f"{self._base_url}/{media_id}", headers=auth_headers)
            meta_resp.raise_for_status()
            meta = meta_resp.json()
            media_url = meta["url"]
            raw_mime = str(meta.get("mime_type", "audio/ogg"))
            clean_mime = raw_mime.split(";")[0].strip() or "audio/ogg"

            bin_resp = await client.get(media_url, headers=auth_headers)
            bin_resp.raise_for_status()
            return bin_resp.content, clean_mime

    @staticmethod
    def extract_incoming_messages(payload: dict[str, Any]) -> list[IncomingWhatsAppMessage]:
        """Estrae in modo sicuro tutti i messaggi in ingresso dal payload webhook di Meta."""
        messages: list[IncomingWhatsAppMessage] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                contacts = value.get("contacts", [])
                names_by_wa_id: dict[str, str] = {}
                for contact in contacts:
                    wa_id = str(contact.get("wa_id", ""))
                    name = str(contact.get("profile", {}).get("name", ""))
                    if wa_id and name:
                        names_by_wa_id[wa_id] = name

                for msg in value.get("messages", []):
                    msg_id = str(msg.get("id", ""))
                    from_phone = str(msg.get("from", ""))
                    msg_type = str(msg.get("type", ""))
                    sender_name = names_by_wa_id.get(from_phone, "")

                    if msg_type == "text":
                        text_body = str(msg.get("text", {}).get("body", "")).strip()
                        if text_body:
                            messages.append(
                                IncomingWhatsAppMessage(
                                    message_id=msg_id,
                                    from_phone=from_phone,
                                    msg_type="text",
                                    text=text_body,
                                    sender_name=sender_name,
                                )
                            )
                    elif msg_type == "audio":
                        audio_obj = msg.get("audio", {})
                        media_id = str(audio_obj.get("id", ""))
                        mime_type = str(audio_obj.get("mime_type", "audio/ogg")).split(";")[0].strip()
                        if media_id:
                            messages.append(
                                IncomingWhatsAppMessage(
                                    message_id=msg_id,
                                    from_phone=from_phone,
                                    msg_type="audio",
                                    media_id=media_id,
                                    mime_type=mime_type,
                                    sender_name=sender_name,
                                )
                            )
                    elif msg_type == "image":
                        img_obj = msg.get("image", {})
                        media_id = str(img_obj.get("id", ""))
                        mime_type = str(img_obj.get("mime_type", "image/jpeg")).split(";")[0].strip()
                        caption = str(img_obj.get("caption", "")).strip()
                        if media_id:
                            messages.append(
                                IncomingWhatsAppMessage(
                                    message_id=msg_id,
                                    from_phone=from_phone,
                                    msg_type="image",
                                    text=caption,
                                    media_id=media_id,
                                    mime_type=mime_type,
                                    sender_name=sender_name,
                                )
                            )
                    else:
                        messages.append(
                            IncomingWhatsAppMessage(
                                message_id=msg_id,
                                from_phone=from_phone,
                                msg_type=msg_type,
                                sender_name=sender_name,
                            )
                        )
        return messages
