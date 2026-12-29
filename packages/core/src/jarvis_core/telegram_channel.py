"""Canal de conversa Telegram restrito ao dono pareado, em chat privado.

Só mensagens do dono pareado, em conversa privada, sem encaminhamento, entram
como pedido. Qualquer outro remetente, grupo, canal ou conteúdo encaminhado é
ignorado. O token do bot nunca é gravado neste arquivo.
"""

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
PAIR_CODE_RE = re.compile(r"^[0-9]{6}$")
PAIR_TTL_S = 600.0
PRIVATE_CHAT = "private"


class TelegramChannelError(ValueError):
    """Erro de configuração, autorização ou entrada no canal Telegram."""


def _mask_chat_id(chat_id: str) -> str:
    if not chat_id:
        return ""
    if len(chat_id) <= 4:
        return "****"
    return "*" * (len(chat_id) - 4) + chat_id[-4:]


def _as_id(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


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
        self._pair_code = ""
        self._pair_expires = 0.0

    def _default_state(self) -> dict:
        return {
            "version": VERSION,
            "enabled": False,
            "polling": False,
            "owner_chat_id": "",
            "owner_user_id": "",
            "owner_autonomy_enabled": False,
            "handled_count": 0,
            "ignored_count": 0,
            "pending_proposals": [],
            "update_offset": None,
            "time_zone": "",
            "last_error": "",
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
        state = self._default_state()
        state.update(raw)
        return state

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
        owner_user_id: str = "",
        polling: bool | None = None,
    ) -> dict:
        """Define o chat dono autorizado (sem armazenar tokens neste arquivo)."""
        if not isinstance(owner_chat_id, str) or not CHAT_ID_RE.fullmatch(owner_chat_id.strip()):
            raise TelegramChannelError("Informe owner_chat_id numérico válido.")
        if not isinstance(enabled, bool) or not isinstance(owner_autonomy_enabled, bool):
            raise TelegramChannelError("Sinalizadores booleanos inválidos.")
        user = owner_user_id.strip() if isinstance(owner_user_id, str) else ""
        if user and not CHAT_ID_RE.fullmatch(user):
            raise TelegramChannelError("Informe owner_user_id numérico válido.")
        if polling is not None and not isinstance(polling, bool):
            raise TelegramChannelError("Sinalizadores booleanos inválidos.")
        with self._lock:
            state = self._read()
            state["owner_chat_id"] = owner_chat_id.strip()
            state["owner_user_id"] = user or owner_chat_id.strip()
            state["enabled"] = enabled
            state["owner_autonomy_enabled"] = owner_autonomy_enabled
            if polling is not None:
                state["polling"] = polling
            self._write(state)
        return self.status()

    def start_pairing(self) -> dict:
        """Gera um código de 6 dígitos, válido por 10 minutos, só em RAM."""
        with self._lock:
            self._pair_code = f"{secrets.randbelow(1_000_000):06d}"
            self._pair_expires = float(self._clock()) + PAIR_TTL_S
            code = self._pair_code
        status = self.status()
        status["pairing_code"] = code
        status["pairing_expires_in"] = int(PAIR_TTL_S)
        return status

    def cancel_pairing(self) -> dict:
        with self._lock:
            self._pair_code = ""
            self._pair_expires = 0.0
        return self.status()

    def set_polling(self, enabled: bool) -> dict:
        if not isinstance(enabled, bool):
            raise TelegramChannelError("Sinalizador de polling inválido.")
        with self._lock:
            state = self._read()
            if enabled and not state.get("owner_chat_id") and not self._pairing_active():
                raise TelegramChannelError("Pareie a conta do dono antes de ligar a escuta.")
            state["polling"] = enabled
            if enabled:
                state["enabled"] = True
            self._write(state)
        return self.status()

    def unpair(self) -> dict:
        with self._lock:
            state = self._read()
            state["enabled"] = False
            state["polling"] = False
            state["owner_chat_id"] = ""
            state["owner_user_id"] = ""
            state["owner_autonomy_enabled"] = False
            self._pair_code = ""
            self._pair_expires = 0.0
            self._write(state)
        return self.status()

    def remember_offset(self, offset) -> None:
        if offset is None:
            return
        if type(offset) is not int or offset < 0:
            raise TelegramChannelError("Offset do Telegram inválido.")
        with self._lock:
            state = self._read()
            state["update_offset"] = offset
            self._write(state)

    def _pairing_active(self) -> bool:
        return bool(self._pair_code) and float(self._clock()) < self._pair_expires

    def _ignore(self, state: dict, reason: str) -> dict:
        state["ignored_count"] = int(state.get("ignored_count") or 0) + 1
        self._write(state)
        return {
            "ignored": True,
            "reason": reason,
            "reply": None,
            "proposal": None,
        }

    def handle_inbound(self, update: dict, *, executor=None, command_handler=None) -> dict:
        """Processa mensagem recebida; ignora quem não é o dono pareado em chat privado."""
        if not isinstance(update, dict):
            raise TelegramChannelError("Atualização Telegram inválida.")
        chat_str = _as_id(update.get("chat_id"))
        sender_str = _as_id(update.get("sender_id"))
        chat_type = update.get("chat_type")
        forwarded = update.get("forwarded") is True
        raw_text = update.get("text")

        with self._lock:
            state = self._read()
            if self._pairing_active() and isinstance(raw_text, str):
                offered = raw_text.strip()
                if PAIR_CODE_RE.fullmatch(offered) and offered == self._pair_code:
                    if chat_type not in (None, "", PRIVATE_CHAT):
                        return self._ignore(state, "not_private")
                    if forwarded:
                        return self._ignore(state, "forwarded")
                    if not chat_str or not CHAT_ID_RE.fullmatch(chat_str):
                        return self._ignore(state, "unauthorized_sender")
                    if sender_str and sender_str != chat_str:
                        return self._ignore(state, "unauthorized_sender")
                    if chat_str.startswith("-"):
                        return self._ignore(state, "not_private")
                    state["owner_chat_id"] = chat_str
                    state["owner_user_id"] = sender_str or chat_str
                    state["enabled"] = True
                    state["owner_autonomy_enabled"] = True
                    self._pair_code = ""
                    self._pair_expires = 0.0
                    reply = (
                        "Conta pareada. Envie comandos neste chat privado. "
                        "Ações de baixo risco podem rodar sozinhas; as demais pedem "
                        "confirmação no aplicativo."
                    )
                    if self._send_fn is not None:
                        self._send_fn(chat_str, reply)
                    state["handled_count"] = int(state.get("handled_count") or 0) + 1
                    self._write(state)
                    return {
                        "ignored": False,
                        "paired": True,
                        "reply": reply,
                        "proposal": None,
                        "action_executed": False,
                    }

            owner = state.get("owner_chat_id") or ""
            owner_user = state.get("owner_user_id") or owner
            if chat_type not in (None, "", PRIVATE_CHAT):
                return self._ignore(state, "not_private")
            if forwarded:
                return self._ignore(state, "forwarded")
            sender_mismatch = bool(sender_str) and sender_str not in {owner, owner_user}
            if not state.get("enabled") or not owner or chat_str != owner or sender_mismatch:
                return self._ignore(state, "unauthorized_sender")
            if chat_str.startswith("-"):
                return self._ignore(state, "not_private")

            if not isinstance(raw_text, str) or not raw_text.strip():
                raise TelegramChannelError("Mensagem recebida sem texto.")
            if len(raw_text) > 4000:
                raise TelegramChannelError("Mensagem excede 4000 caracteres.")

            masked_text, _ = mask_secrets(raw_text.strip(), include_pii=False)
            inj = inspect_untrusted_text(masked_text, source="telegram_channel")

            command_result = None
            if command_handler is not None:
                command_result = command_handler(masked_text)
            if isinstance(command_result, dict) and command_result.get("reply"):
                reply = str(command_result["reply"])[:4000]
            elif self._responder is not None:
                reply = str(self._responder.reply(masked_text))[:4000]
            else:
                reply = f"Mensagem recebida com segurança: {masked_text[:240]}"

            if self._send_fn is not None:
                self._send_fn(owner, reply)

            proposal = None
            action_executed = False
            if isinstance(command_result, dict):
                action_executed = bool(command_result.get("action_executed"))
                proposal = command_result.get("proposal")
                if isinstance(proposal, dict) and command_result.get("needs_app_confirmation"):
                    stored = {
                        "id": str(proposal.get("approval_id") or proposal.get("id") or secrets.token_hex(12)),
                        "capability": str(proposal.get("capability") or "commands"),
                        "action": str(proposal.get("action") or "apply"),
                        "reason": "needs_app_confirmation",
                        "message": "Confirme no aplicativo.",
                        "approval_id": proposal.get("approval_id"),
                        "created_at": float(self._clock()),
                    }
                    state["pending_proposals"].append(stored)
                    if len(state["pending_proposals"]) > MAX_PROPOSALS:
                        state["pending_proposals"] = state["pending_proposals"][-MAX_PROPOSALS:]
                    proposal = stored
            req_action = update.get("requested_action")
            if req_action is not None and command_handler is None:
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

                # Canal pareado: só nível 1 pode executar sozinho.
                allow = (
                    decision.auto
                    and decision.level == 1
                    and executor is not None
                    and state.get("owner_autonomy_enabled")
                )
                if allow:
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
                    if decision.auto and decision.level != 1:
                        msg = "Ação de risco; confirme no aplicativo."
                    proposal = {
                        "id": secrets.token_hex(12),
                        "capability": cap,
                        "action": act,
                        "sub": sub_val,
                        "parameters": deepcopy(params) if isinstance(params, dict) else {},
                        "reason": (
                            decision.reason
                            if not decision.auto
                            else (
                                "needs_app_confirmation"
                                if decision.level != 1
                                else "no_executor"
                            )
                        ),
                        "message": msg if not decision.auto else (
                            "Confirme no aplicativo."
                            if decision.level != 1
                            else "Sem executor; confirme."
                        ),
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
                "proposal": deepcopy(proposal) if proposal is not None else None,
                "needs_app_confirmation": bool(
                    isinstance(command_result, dict)
                    and command_result.get("needs_app_confirmation")
                ),
            }

    def status(self) -> dict:
        with self._lock:
            state = self._read()
            pairing = self._pairing_active()
            return {
                "enabled": bool(state.get("enabled")),
                "polling": bool(state.get("polling")),
                "paired": bool(state.get("owner_chat_id")),
                "owner_chat_id_masked": _mask_chat_id(state.get("owner_chat_id") or ""),
                "owner_user_id_masked": _mask_chat_id(state.get("owner_user_id") or ""),
                "owner_autonomy_enabled": bool(state.get("owner_autonomy_enabled")),
                "handled_count": int(state.get("handled_count") or 0),
                "ignored_count": int(state.get("ignored_count") or 0),
                "pending_proposals": deepcopy(state.get("pending_proposals") or []),
                "pairing": pairing,
                "update_offset": state.get("update_offset"),
                "time_zone": str(state.get("time_zone") or ""),
                "last_error": str(state.get("last_error") or "")[:200],
            }

    def set_time_zone(self, zone: str) -> dict:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        if not isinstance(zone, str) or not zone.strip() or len(zone) > 80:
            raise TelegramChannelError("Fuso horário inválido.")
        name = zone.strip()
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            raise TelegramChannelError("Fuso horário inválido.") from exc
        with self._lock:
            state = self._read()
            state["time_zone"] = name
            self._write(state)
        return self.status()

    def record_error(self, message: str) -> None:
        text = str(message or "").strip()[:200]
        if not text:
            return
        with self._lock:
            state = self._read()
            state["last_error"] = text
            self._write(state)

    def clear_error(self) -> None:
        with self._lock:
            state = self._read()
            if state.get("last_error"):
                state["last_error"] = ""
                self._write(state)

    def dismiss_proposal(self, proposal_id: str) -> dict:
        if not isinstance(proposal_id, str) or not proposal_id:
            raise TelegramChannelError("Proposta pendente inválida.")
        with self._lock:
            state = self._read()
            pending = [
                item
                for item in (state.get("pending_proposals") or [])
                if isinstance(item, dict) and item.get("id") != proposal_id
            ]
            state["pending_proposals"] = pending
            self._write(state)
        return self.status()
