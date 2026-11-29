"""Canal Matrix restrito ao MXID do dono com guarda SSRF do homeserver (Fase 22.5d)."""

from __future__ import annotations

import re
import time
from pathlib import Path

from .autonomy import Autonomy
from .messaging_channel import MessagingChannelError, OwnerGatedChannel
from .ssrf_guard import SSRFError, validate_public_https_url

DEFAULT_HOMESERVER_URL = "https://matrix.org"
MXID_RE = re.compile(r"^@[a-z0-9._=\-/+]{1,120}:[a-z0-9.-]{1,120}$")


class MatrixChannelError(MessagingChannelError):
    """Erro de configuração, homeserver ou entrada no canal Matrix."""


def validate_matrix_homeserver_url(url: str) -> str:
    """Exige URL HTTPS pública válida contra SSRF para o homeserver Matrix."""
    try:
        return validate_public_https_url(url)
    except SSRFError as exc:
        raise MatrixChannelError(str(exc)) from exc


class MatrixChannel(OwnerGatedChannel):
    """Canal conversacional Matrix com bloqueio de não-donos e autonomia."""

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
            channel_name="matrix",
            file_name="matrix-channel.json",
            autonomy=autonomy,
            responder=responder,
            send_fn=send_fn,
            clock=clock,
        )

    def configure(
        self,
        *,
        owner_mxid: str,
        enabled: bool = True,
        owner_autonomy_enabled: bool = False,
        homeserver_url: str = DEFAULT_HOMESERVER_URL,
    ) -> dict:
        if not isinstance(owner_mxid, str) or not MXID_RE.fullmatch(
            owner_mxid.strip().casefold()
        ):
            raise MatrixChannelError("owner_mxid inválido (use @usuario:servidor).")
        clean_url = validate_matrix_homeserver_url(homeserver_url or DEFAULT_HOMESERVER_URL)
        return self.configure_owner(
            owner_mxid.strip().casefold(),
            enabled=enabled,
            owner_autonomy_enabled=owner_autonomy_enabled,
            extra_config={"homeserver_url": clean_url},
        )

    def configure_payload(self, payload: dict) -> dict:
        return self.configure(
            owner_mxid=payload.get("owner_mxid", ""),
            enabled=payload.get("enabled", True),
            owner_autonomy_enabled=payload.get("owner_autonomy_enabled", False),
            homeserver_url=payload.get("homeserver_url") or DEFAULT_HOMESERVER_URL,
        )

    def handle_inbound(self, payload: dict, *, executor=None) -> dict:
        if not isinstance(payload, dict):
            raise MatrixChannelError("Payload Matrix inválido.")
        content = payload.get("content") if isinstance(payload.get("content"), dict) else {}
        sender = str(payload.get("sender") or payload.get("sender_id") or "").strip().casefold()
        text = str(content.get("body") or payload.get("text") or "")
        room_id = str(payload.get("room_id") or "")[:120]
        return self.process_message(
            sender,
            text,
            requested_action=payload.get("requested_action"),
            executor=executor,
            outbound_meta={"room_id": room_id} if room_id else None,
        )
