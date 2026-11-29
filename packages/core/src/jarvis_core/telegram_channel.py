"""Canal de conversa Telegram restrito ao dono com checagem de autonomia (Fase 22.2)."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock

from .autonomy import REASONS, Autonomy, Decision
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

FILE_NAME = "telegram-channel.json"
VERSION = 1
MAX_FILE_BYTES = 131_072
MAX_PROPOSALS = 50
CHAT_ID_RE = re.compile(r"^-?\d{1,32}$")


class TelegramChannelError(ValueError):
    """Erro de configuração, autorização ou entrada no canal Telegram."""


def _mask_chat_id(chat_id: str) -> str:
    if not chat_id:
        return ""
    if len(chat_id) <= 4:
        return "****"
    return "*" * (len(chat_id) - 4) + chat_id[-4:]


class TelegramConversationChannel:
    """Canal Telegram de conversa: ignora não-donos e exige autonomia/confirmação."""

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
            raise TelegramChannelError("Pasta do canal Telegram deve ser absoluta.")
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
            "owner_chat_id": "",
            "owner_autonomy_enabled": False,
            "handled_count": 0,
            "ignored_count": 0,
            "pending_proposals": [],
        }

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise TelegramChannelError("Arquivo do canal Telegram inválido.")
        if not self.path.exists():
            return self._default_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise TelegramChannelError("Estado do canal Telegram excede 128 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise TelegramChannelError("Estado do canal Telegram ilegível.") from exc
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            raise TelegramChannelError("Formato do canal Telegram inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise TelegramChannelError("Estado do canal Telegram excede 128 KiB.")
        if self.path.is_symlink():
            raise TelegramChannelError("Arquivo do canal Telegram inválido.")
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
        owner_chat_id: str,
        enabled: bool = True,
        owner_autonomy_enabled: bool = False,
    ) -> dict:
        """Define o chat dono autorizado (sem armazenar tokens neste arquivo)."""
        if not isinstance(owner_chat_id, str) or not CHAT_ID_RE.fullmatch(owner_chat_id.strip()):
            raise TelegramChannelError("Informe owner_chat_id numérico válido.")
        if not isinstance(enabled, bool) or not isinstance(owner_autonomy_enabled, bool):
            raise TelegramChannelError("Sinalizadores booleanos inválidos.")
        with self._lock:
            state = self._read()
            state["owner_chat_id"] = owner_chat_id.strip()
            state["enabled"] = enabled
            state["owner_autonomy_enabled"] = owner_autonomy_enabled
            self._write(state)
        return self.status()

    def handle_inbound(self, update: dict, *, executor=None) -> dict:
        """Processa mensagem recebida do Telegram; ignora silenciosamente quem não é dono."""
        if not isinstance(update, dict):
            raise TelegramChannelError("Atualização Telegram inválida.")
        raw_chat = update.get("chat_id")
        raw_sender = update.get("sender_id")
        chat_str = "" if raw_chat is None else str(raw_chat).strip()
        sender_str = "" if raw_sender is None else str(raw_sender).strip()

        with self._lock:
            state = self._read()
            owner = state.get("owner_chat_id") or ""
            sender_mismatch = bool(sender_str) and sender_str != owner
            if not state.get("enabled") or not owner or chat_str != owner or sender_mismatch:
                state["ignored_count"] = int(state.get("ignored_count") or 0) + 1
                self._write(state)
                return {
                    "ignored": True,
                    "reason": "unauthorized_sender",
                    "reply": None,
                    "proposal": None,
                }

            raw_text = update.get("text")
            if not isinstance(raw_text, str) or not raw_text.strip():
                raise TelegramChannelError("Mensagem recebida sem texto.")
            if len(raw_text) > 4000:
                raise TelegramChannelError("Mensagem excede 4000 caracteres.")

            masked_text, _ = mask_secrets(raw_text.strip(), include_pii=False)
            inj = inspect_untrusted_text(masked_text, source="telegram_channel")

            if self._responder is not None:
                reply = str(self._responder.reply(masked_text))[:4000]
            else:
                reply = f"Mensagem recebida com segurança: {masked_text[:240]}"

            if self._send_fn is not None:
                self._send_fn(owner, reply)

            proposal = None
            action_executed = False
            req_action = update.get("requested_action")
            if req_action is not None:
                if not isinstance(req_action, dict):
                    raise TelegramChannelError("Ação solicitada inválida.")
                cap = str(req_action.get("capability") or "").strip()[:80]
                act = str(req_action.get("action") or "").strip()[:80]
                sub = req_action.get("sub")
                sub_val = str(sub).strip()[:80] if isinstance(sub, str) and sub.strip() else None
                params = req_action.get("parameters")
                if not cap or not act:
                    raise TelegramChannelError("Ação solicitada exige capability e action.")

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
                            decision, cap, act, "executed", f"Canal Telegram: {cap}.{act}"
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
                "reply": reply,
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
                "owner_chat_id_masked": _mask_chat_id(state.get("owner_chat_id") or ""),
                "owner_autonomy_enabled": bool(state.get("owner_autonomy_enabled")),
                "handled_count": int(state.get("handled_count") or 0),
                "ignored_count": int(state.get("ignored_count") or 0),
                "pending_proposals": deepcopy(state.get("pending_proposals") or []),
            }
