"""Canal WhatsApp (API oficial Cloud API e ponte local Baileys) restrito ao dono."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

from .autonomy import REASONS, Autonomy, Decision
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

FILE_NAME = "whatsapp-channel.json"
VERSION = 1
MAX_FILE_BYTES = 131_072
MAX_PROPOSALS = 50
MODES = frozenset({"official_api", "baileys"})
DEFAULT_CLOUD_API_URL = "https://graph.facebook.com/v21.0/"
DEFAULT_BAILEYS_BRIDGE_URL = "http://127.0.0.1:3001"
DIGITS_RE = re.compile(r"^\d{7,15}$")
PHONE_ID_RE = re.compile(r"^\d{5,32}$")


class WhatsAppChannelError(ValueError):
    """Erro de validação, transporte ou processamento no canal WhatsApp."""


def normalize_phone(raw: str) -> str:
    """Normaliza telefone/JID WhatsApp removendo sufixos @s.whatsapp.net/@c.us e não-dígitos."""
    if not isinstance(raw, str) or not raw.strip():
        raise WhatsAppChannelError("Informe um número WhatsApp válido.")
    head = raw.strip().split("@", 1)[0].split(":", 1)[0]
    digits = re.sub(r"\D", "", head)
    if not DIGITS_RE.fullmatch(digits):
        raise WhatsAppChannelError("Número WhatsApp deve conter entre 7 e 15 dígitos.")
    return digits


def validate_whatsapp_cloud_url(url: str) -> str:
    """Aceita apenas URLs HTTPS públicas em https://graph.facebook.com/... via SSRF guard."""
    if not isinstance(url, str) or not url.strip():
        raise WhatsAppChannelError("Informe URL da WhatsApp Business Cloud API.")
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise WhatsAppChannelError(str(exc)) from exc
    if not canonical.startswith("https://graph.facebook.com/"):
        raise WhatsAppChannelError("Somente endpoints https://graph.facebook.com/ são aceitos.")
    return canonical


def validate_baileys_bridge_url(url: str) -> str:
    """Exige ponte Baileys local restrita a loopback (127.0.0.1 / ::1)."""
    if not isinstance(url, str) or not url.strip():
        raise WhatsAppChannelError("Informe URL local da ponte Baileys.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise WhatsAppChannelError("URL da ponte Baileys inválida.")
    try:
        addr = ipaddress.ip_address(parsed.hostname)
    except ValueError as exc:
        raise WhatsAppChannelError(
            "Ponte Baileys deve usar IP explícito de loopback (127.0.0.1 ou ::1)."
        ) from exc
    if not addr.is_loopback:
        raise WhatsAppChannelError("Ponte Baileys externa bloqueada; use apenas loopback.")
    return url.strip().rstrip("/")


def _mask_phone(phone: str) -> str:
    if not phone:
        return ""
    if len(phone) <= 4:
        return "****"
    return "*" * (len(phone) - 4) + phone[-4:]


def _extract_inbound(payload: dict) -> tuple[str, str]:
    # 1. Meta WhatsApp Business Cloud API webhook
    entry = payload.get("entry")
    if isinstance(entry, list) and entry:
        first_entry = entry[0] if isinstance(entry[0], dict) else {}
        changes = first_entry.get("changes")
        if isinstance(changes, list) and changes:
            val = changes[0].get("value") if isinstance(changes[0], dict) else {}
            msgs = val.get("messages") if isinstance(val, dict) else []
            if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
                msg = msgs[0]
                sender = str(msg.get("from") or "")
                txt_obj = msg.get("text")
                body = txt_obj.get("body") if isinstance(txt_obj, dict) else ""
                return sender, str(body or "")

    # 2. Baileys webhook / socket envelope
    key = payload.get("key")
    if isinstance(key, dict) and key.get("remoteJid"):
        sender = str(key.get("remoteJid") or "")
        message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        ext = message.get("extendedTextMessage")
        body = (
            message.get("conversation")
            or (ext.get("text") if isinstance(ext, dict) else "")
            or payload.get("text")
            or ""
        )
        return sender, str(body)

    # 3. Formato direto simplificado
    sender = str(payload.get("sender") or payload.get("from") or "")
    body = str(payload.get("text") or payload.get("body") or "")
    return sender, body


class WhatsAppChannel:
    """Canal WhatsApp de conversa em dois modos (Cloud API oficial ou ponte Baileys)."""

    def __init__(
        self,
        data_dir: Path,
        *,
        autonomy: Autonomy | None = None,
        responder=None,
        send_fn=None,
        clock=time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise WhatsAppChannelError("Pasta do canal WhatsApp deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._autonomy = autonomy
        self._responder = responder
        self._send_fn = send_fn
        self._clock = clock
        self._lock = RLock()

    def _default_state(self) -> dict:
        return {
            "version": VERSION,
            "enabled": False,
            "mode": "official_api",
            "owner_phone": "",
            "owner_autonomy_enabled": False,
            "phone_number_id": "",
            "api_url": DEFAULT_CLOUD_API_URL,
            "baileys_bridge_url": DEFAULT_BAILEYS_BRIDGE_URL,
            "handled_count": 0,
            "ignored_count": 0,
            "pending_proposals": [],
        }

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise WhatsAppChannelError("Arquivo do canal WhatsApp inválido.")
        if not self.path.exists():
            return self._default_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise WhatsAppChannelError("Estado do canal WhatsApp excede 128 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise WhatsAppChannelError("Estado do canal WhatsApp ilegível.") from exc
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            raise WhatsAppChannelError("Formato do canal WhatsApp inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise WhatsAppChannelError("Estado do canal WhatsApp excede 128 KiB.")
        if self.path.is_symlink():
            raise WhatsAppChannelError("Arquivo do canal WhatsApp inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            with open(tmp, "x", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def configure(
        self,
        *,
        mode: str,
        owner_phone: str,
        enabled: bool = True,
        owner_autonomy_enabled: bool = False,
        phone_number_id: str = "",
        api_url: str = "",
        baileys_bridge_url: str = "",
    ) -> dict:
        """Configura modo official_api ou baileys sem persistir tokens ou chaves."""
        if mode not in MODES:
            raise WhatsAppChannelError("Modo WhatsApp inválido (use official_api ou baileys).")
        if not isinstance(enabled, bool) or not isinstance(owner_autonomy_enabled, bool):
            raise WhatsAppChannelError("Sinalizadores booleanos inválidos.")
        clean_owner = normalize_phone(owner_phone)

        clean_phone_id = str(phone_number_id or "").strip()
        clean_api_url = str(api_url or DEFAULT_CLOUD_API_URL).strip()
        clean_bridge = str(baileys_bridge_url or DEFAULT_BAILEYS_BRIDGE_URL).strip()

        if mode == "official_api":
            if not PHONE_ID_RE.fullmatch(clean_phone_id):
                raise WhatsAppChannelError("phone_number_id numérico obrigatório na API oficial.")
            clean_api_url = validate_whatsapp_cloud_url(clean_api_url)
        else:
            clean_bridge = validate_baileys_bridge_url(clean_bridge)

        with self._lock:
            state = self._read()
            state["mode"] = mode
            state["owner_phone"] = clean_owner
            state["enabled"] = enabled
            state["owner_autonomy_enabled"] = owner_autonomy_enabled
            state["phone_number_id"] = clean_phone_id
            state["api_url"] = clean_api_url
            state["baileys_bridge_url"] = clean_bridge
            self._write(state)
        return self.status()

    def handle_inbound(self, payload: dict, *, executor=None) -> dict:
        """Processa entrada do webhook Cloud API ou Baileys; ignora não-donos."""
        if not isinstance(payload, dict):
            raise WhatsAppChannelError("Payload WhatsApp inválido.")
        raw_sender, raw_text = _extract_inbound(payload)
        try:
            sender_norm = normalize_phone(raw_sender) if raw_sender else ""
        except WhatsAppChannelError:
            sender_norm = ""

        with self._lock:
            state = self._read()
            owner = state.get("owner_phone") or ""
            if not state.get("enabled") or not owner or not sender_norm or sender_norm != owner:
                state["ignored_count"] = int(state.get("ignored_count") or 0) + 1
                self._write(state)
                return {
                    "ignored": True,
                    "reason": "unauthorized_sender",
                    "reply": None,
                    "proposal": None,
                }

            if not isinstance(raw_text, str) or not raw_text.strip():
                raise WhatsAppChannelError("Mensagem WhatsApp recebida sem texto.")
            if len(raw_text) > 4000:
                raise WhatsAppChannelError("Mensagem WhatsApp excede 4000 caracteres.")

            masked_text, _ = mask_secrets(raw_text.strip(), include_pii=False)
            inj = inspect_untrusted_text(masked_text, source="whatsapp_channel")

            if self._responder is not None:
                reply = str(self._responder.reply(masked_text))[:4000]
            else:
                reply = f"WhatsApp ({state['mode']}): {masked_text[:240]}"

            if state["mode"] == "official_api":
                outbound = {
                    "mode": "official_api",
                    "messaging_product": "whatsapp",
                    "to": owner,
                    "type": "text",
                    "text": {"body": reply},
                }
            else:
                outbound = {
                    "mode": "baileys",
                    "jid": f"{owner}@s.whatsapp.net",
                    "text": reply,
                }
            if self._send_fn is not None:
                self._send_fn(deepcopy(outbound))

            proposal = None
            action_executed = False
            req_action = payload.get("requested_action")
            if req_action is not None:
                if not isinstance(req_action, dict):
                    raise WhatsAppChannelError("Ação solicitada inválida.")
                cap = str(req_action.get("capability") or "").strip()[:80]
                act = str(req_action.get("action") or "").strip()[:80]
                sub = req_action.get("sub")
                sub_val = str(sub).strip()[:80] if isinstance(sub, str) and sub.strip() else None
                params = req_action.get("parameters")
                if not cap or not act:
                    raise WhatsAppChannelError("Ação solicitada exige capability e action.")

                origin = "user" if state.get("owner_autonomy_enabled") else "external"
                if self._autonomy is not None:
                    decision = self._autonomy.decide(cap, act, sub_val, origin=origin)
                else:
                    decision = Decision(False, 3, None, "level_3")

                if decision.auto and executor is not None:
                    executor(
                        {
                            "capability": cap,
                            "action": act,
                            "sub": sub_val,
                            "parameters": deepcopy(params) if isinstance(params, dict) else {},
                        }
                    )
                    action_executed = True
                    if self._autonomy is not None:
                        self._autonomy.record(
                            decision, cap, act, "executed", f"WhatsApp: {cap}.{act}"
                        )
                else:
                    msg = (
                        REASONS[decision.reason]
                        if decision.reason in REASONS
                        else "Ação limitada; confirme no Jarvis."
                    )
                    proposal = {
                        "id": secrets.token_hex(12),
                        "capability": cap,
                        "action": act,
                        "sub": sub_val,
                        "parameters": deepcopy(params) if isinstance(params, dict) else {},
                        "reason": decision.reason if not decision.auto else "no_executor",
                        "message": msg if not decision.auto else "Sem executor; confirme.",
                        "created_at": float(self._clock()),
                    }
                    state["pending_proposals"].append(proposal)
                    if len(state["pending_proposals"]) > MAX_PROPOSALS:
                        state["pending_proposals"] = state["pending_proposals"][-MAX_PROPOSALS:]

            state["handled_count"] = int(state.get("handled_count") or 0) + 1
            self._write(state)
            return {
                "ignored": False,
                "mode": state["mode"],
                "reply": reply,
                "outbound": outbound,
                "masked_text": masked_text,
                "injection_suspicious": bool(inj["suspicious"]),
                "untrusted_content": True,
                "action_executed": action_executed,
                "proposal": deepcopy(proposal),
            }

    def status(self) -> dict:
        with self._lock:
            state = self._read()
            return {
                "enabled": bool(state.get("enabled")),
                "mode": state.get("mode", "official_api"),
                "owner_phone_masked": _mask_phone(state.get("owner_phone") or ""),
                "owner_autonomy_enabled": bool(state.get("owner_autonomy_enabled")),
                "api_url": state.get("api_url", DEFAULT_CLOUD_API_URL),
                "baileys_bridge_url": state.get("baileys_bridge_url", DEFAULT_BAILEYS_BRIDGE_URL),
                "handled_count": int(state.get("handled_count") or 0),
                "ignored_count": int(state.get("ignored_count") or 0),
                "pending_proposals": deepcopy(state.get("pending_proposals") or []),
            }
