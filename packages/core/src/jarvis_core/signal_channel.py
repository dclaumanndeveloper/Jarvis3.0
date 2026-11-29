"""Canal Signal restrito ao dono via ponte local em loopback (Fase 22.5c)."""

from __future__ import annotations

import re
import time
from pathlib import Path

from .autonomy import Autonomy
from .messaging_channel import (
    MessagingChannelError,
    OwnerGatedChannel,
    validate_loopback_bridge_url,
)

DEFAULT_SIGNAL_BRIDGE_URL = "http://127.0.0.1:8080"
E164_RE = re.compile(r"^\+?\d{7,15}$")


class SignalChannelError(MessagingChannelError):
    """Erro de configuração ou entrada no canal Signal."""


def validate_signal_bridge_url(url: str) -> str:
    """Restringe ponte signal-cli-rest-api apenas a IP de loopback."""
    try:
        return validate_loopback_bridge_url(url, label="ponte local do Signal")
    except MessagingChannelError as exc:
        raise SignalChannelError(str(exc)) from exc


def _normalize_e164(raw: str) -> str:
    if not isinstance(raw, str) or not E164_RE.fullmatch(raw.strip()):
        raise SignalChannelError("Número E.164 do Signal inválido (ex.: +5511999998888).")
    cleaned = raw.strip()
    return cleaned if cleaned.startswith("+") else f"+{cleaned}"


class SignalChannel(OwnerGatedChannel):
    """Canal conversacional Signal com bloqueio de não-donos e autonomia."""

    def __init__(
        self,
        data_dir: Path,
        *,
        autonomy: Autonomy | None = None,
        responder=None,
        send_fn=None,
        clock=time.time,
    ) -> None:
        super().__init__(
            data_dir,
            channel_name="signal",
            file_name="signal-channel.json",
            autonomy=autonomy,
            responder=responder,
            send_fn=send_fn,
            clock=clock,
        )

    def configure(
        self,
        *,
        owner_phone: str,
        enabled: bool = True,
        owner_autonomy_enabled: bool = False,
        bridge_url: str = DEFAULT_SIGNAL_BRIDGE_URL,
    ) -> dict:
        clean_phone = _normalize_e164(owner_phone)
        clean_url = validate_signal_bridge_url(bridge_url or DEFAULT_SIGNAL_BRIDGE_URL)
        return self.configure_owner(
            clean_phone,
            enabled=enabled,
            owner_autonomy_enabled=owner_autonomy_enabled,
            extra_config={"bridge_url": clean_url},
        )

    def configure_payload(self, payload: dict) -> dict:
        return self.configure(
            owner_phone=payload.get("owner_phone", ""),
            enabled=payload.get("enabled", True),
            owner_autonomy_enabled=payload.get("owner_autonomy_enabled", False),
            bridge_url=payload.get("bridge_url") or DEFAULT_SIGNAL_BRIDGE_URL,
        )

    def handle_inbound(self, payload: dict, *, executor=None) -> dict:
        if not isinstance(payload, dict):
            raise SignalChannelError("Payload Signal inválido.")
        env = payload.get("envelope") if isinstance(payload.get("envelope"), dict) else {}
        data_msg = (
            env.get("dataMessage") if isinstance(env.get("dataMessage"), dict) else {}
        )
        raw_sender = str(
            env.get("sourceNumber") or env.get("source") or payload.get("sender") or ""
        )
        try:
            sender = _normalize_e164(raw_sender) if raw_sender else ""
        except SignalChannelError:
            sender = ""
        text = str(data_msg.get("message") or payload.get("text") or "")
        return self.process_message(
            sender,
            text,
            requested_action=payload.get("requested_action"),
            executor=executor,
        )
