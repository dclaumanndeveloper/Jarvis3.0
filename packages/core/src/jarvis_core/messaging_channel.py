"""Base compartilhada para canais de conversa restritos ao dono e sem tokens em disco."""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

from .autonomy import REASONS, Autonomy, Decision
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

VERSION = 1
MAX_FILE_BYTES = 131_072
MAX_PROPOSALS = 50


class MessagingChannelError(ValueError):
    """Erro base de validação, URL ou processamento de canal externo."""


def validate_loopback_bridge_url(url: str, *, label: str = "ponte local") -> str:
    """Exige URL HTTP/HTTPS local apontando para IP explícito de loopback."""
    if not isinstance(url, str) or not url.strip():
        raise MessagingChannelError(f"Informe URL da {label}.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise MessagingChannelError(f"URL da {label} inválida.")
    try:
        addr = ipaddress.ip_address(parsed.hostname)
    except ValueError as exc:
        raise MessagingChannelError(
            f"A {label} deve usar IP explícito de loopback (127.0.0.1 ou ::1)."
        ) from exc
    if not addr.is_loopback:
        raise MessagingChannelError(f"Acesso externo bloqueado na {label}; use apenas loopback.")
    return url.strip().rstrip("/")


def _mask_owner(identifier: str) -> str:
    if not identifier:
        return ""
    if len(identifier) <= 4:
        return "****"
    return "*" * (len(identifier) - 4) + identifier[-4:]


class OwnerGatedChannel:
    """Núcleo reutilizável: porta de dono, mascaramento, injection e autonomia."""

    def __init__(
        self,
        data_dir: Path,
        *,
        channel_name: str,
        file_name: str,
        autonomy: Autonomy | None = None,
        responder=None,
        send_fn=None,
        clock=time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise MessagingChannelError(f"Pasta do canal {channel_name} deve ser absoluta.")
        self.channel_name = channel_name
        self.file_name = file_name
        self.path = self.data_dir / file_name
        self._autonomy = autonomy
        self._responder = responder
        self._send_fn = send_fn
        self._clock = clock
        self._lock = RLock()

    def _default_state(self) -> dict:
        return {
            "version": VERSION,
            "enabled": False,
            "owner_id": "",
            "owner_autonomy_enabled": False,
            "extra": {},
            "handled_count": 0,
            "ignored_count": 0,
            "pending_proposals": [],
        }

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise MessagingChannelError(f"Arquivo do canal {self.channel_name} inválido.")
        if not self.path.exists():
            return self._default_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise MessagingChannelError(f"Estado do canal {self.channel_name} excede 128 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise MessagingChannelError(f"Estado do canal {self.channel_name} ilegível.") from exc
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            raise MessagingChannelError(f"Formato do canal {self.channel_name} inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise MessagingChannelError(f"Estado do canal {self.channel_name} excede 128 KiB.")
        if self.path.is_symlink():
            raise MessagingChannelError(f"Arquivo do canal {self.channel_name} inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.file_name}.{secrets.token_hex(6)}.tmp")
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

    def configure_owner(
        self,
        owner_id: str,
        *,
        enabled: bool = True,
        owner_autonomy_enabled: bool = False,
        extra_config: dict | None = None,
    ) -> dict:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise MessagingChannelError("Informe o identificador do dono autorizado.")
        if not isinstance(enabled, bool) or not isinstance(owner_autonomy_enabled, bool):
            raise MessagingChannelError("Sinalizadores booleanos inválidos.")
        with self._lock:
            state = self._read()
            state["owner_id"] = owner_id.strip()
            state["enabled"] = enabled
            state["owner_autonomy_enabled"] = owner_autonomy_enabled
            if extra_config is not None:
                state["extra"] = deepcopy(extra_config)
            self._write(state)
        return self.status()

    def process_message(
        self,
        sender_id: str,
        text: str,
        *,
        requested_action: dict | None = None,
        executor=None,
        outbound_meta: dict | None = None,
    ) -> dict:
        clean_sender = str(sender_id or "").strip()
        with self._lock:
            state = self._read()
            owner = state.get("owner_id") or ""
            if not state.get("enabled") or not owner or not clean_sender or clean_sender != owner:
                state["ignored_count"] = int(state.get("ignored_count") or 0) + 1
                self._write(state)
                return {
                    "ignored": True,
                    "channel": self.channel_name,
                    "reason": "unauthorized_sender",
                    "reply": None,
                    "proposal": None,
                }

            if not isinstance(text, str) or not text.strip():
                raise MessagingChannelError(f"Mensagem {self.channel_name} sem texto.")
            if len(text) > 4000:
                raise MessagingChannelError(
                    f"Mensagem {self.channel_name} excede 4000 caracteres."
                )

            masked_text, _ = mask_secrets(text.strip(), include_pii=False)
            inj = inspect_untrusted_text(masked_text, source=f"channel:{self.channel_name}")
            if self._responder is not None:
                reply = str(self._responder.reply(masked_text))[:4000]
            else:
                reply = f"{self.channel_name}: {masked_text[:240]}"

            outbound = {
                "channel": self.channel_name,
                "to": owner,
                "text": reply,
                **(deepcopy(outbound_meta) if isinstance(outbound_meta, dict) else {}),
            }
            if self._send_fn is not None:
                self._send_fn(deepcopy(outbound))

            proposal = None
            action_executed = False
            if requested_action is not None:
                if not isinstance(requested_action, dict):
                    raise MessagingChannelError("Ação solicitada inválida.")
                cap = str(requested_action.get("capability") or "").strip()[:80]
                act = str(requested_action.get("action") or "").strip()[:80]
                sub = requested_action.get("sub")
                sub_val = str(sub).strip()[:80] if isinstance(sub, str) and sub.strip() else None
                params = requested_action.get("parameters")
                if not cap or not act:
                    raise MessagingChannelError("Ação solicitada exige capability e action.")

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
                        summary = f"Canal {self.channel_name}: {cap}.{act}"
                        self._autonomy.record(decision, cap, act, "executed", summary)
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
                "channel": self.channel_name,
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
                "channel": self.channel_name,
                "enabled": bool(state.get("enabled")),
                "owner_id_masked": _mask_owner(state.get("owner_id") or ""),
                "owner_autonomy_enabled": bool(state.get("owner_autonomy_enabled")),
                "extra": deepcopy(state.get("extra") or {}),
                "handled_count": int(state.get("handled_count") or 0),
                "ignored_count": int(state.get("ignored_count") or 0),
                "pending_proposals": deepcopy(state.get("pending_proposals") or []),
            }
