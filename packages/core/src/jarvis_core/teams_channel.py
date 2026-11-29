"""Canal Microsoft Teams restrito ao dono por ID AAD/BotFramework e guarda SSRF (22.5e)."""

from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import urlparse

from .autonomy import Autonomy
from .messaging_channel import MessagingChannelError, OwnerGatedChannel
from .ssrf_guard import SSRFError, validate_public_https_url

DEFAULT_TEAMS_SERVICE_URL = "https://smba.trafficmanager.net/amer/"
TEAMS_OWNER_RE = re.compile(r"^[a-zA-Z0-9._:-]{6,120}$")


class TeamsChannelError(MessagingChannelError):
    """Erro de configuração, serviceUrl ou entrada no canal Teams."""


def validate_teams_service_url(url: str) -> str:
    """Aceita apenas HTTPS público em Bot Framework / Traffic Manager / Graph."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise TeamsChannelError(str(exc)) from exc
    host = (urlparse(canonical).hostname or "").casefold()
    allowed = (
        host == "graph.microsoft.com"
        or host == "smba.trafficmanager.net"
        or host.endswith(".botframework.com")
        or host.endswith(".smba.trafficmanager.net")
    )
    if not allowed:
        raise TeamsChannelError(
            "service_url Teams deve apontar para graph.microsoft.com, botframework.com ou smba."
        )
    return canonical


class TeamsChannel(OwnerGatedChannel):
    """Canal conversacional Microsoft Teams com bloqueio de não-donos e autonomia."""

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
            channel_name="teams",
            file_name="teams-channel.json",
            autonomy=autonomy,
            responder=responder,
            send_fn=send_fn,
            clock=clock,
        )

    def configure(
        self,
        *,
        owner_user_id: str,
        enabled: bool = True,
        owner_autonomy_enabled: bool = False,
        service_url: str = DEFAULT_TEAMS_SERVICE_URL,
    ) -> dict:
        if not isinstance(owner_user_id, str) or not TEAMS_OWNER_RE.fullmatch(
            owner_user_id.strip()
        ):
            raise TeamsChannelError("owner_user_id Teams inválido (AAD Object ID / ID Bot).")
        clean_url = validate_teams_service_url(service_url or DEFAULT_TEAMS_SERVICE_URL)
        return self.configure_owner(
            owner_user_id.strip(),
            enabled=enabled,
            owner_autonomy_enabled=owner_autonomy_enabled,
            extra_config={"service_url": clean_url},
        )

    def configure_payload(self, payload: dict) -> dict:
        return self.configure(
            owner_user_id=payload.get("owner_user_id", ""),
            enabled=payload.get("enabled", True),
            owner_autonomy_enabled=payload.get("owner_autonomy_enabled", False),
            service_url=payload.get("service_url") or DEFAULT_TEAMS_SERVICE_URL,
        )

    def handle_inbound(self, payload: dict, *, executor=None) -> dict:
        if not isinstance(payload, dict):
            raise TeamsChannelError("Payload Teams inválido.")
        sender_obj = payload.get("from") if isinstance(payload.get("from"), dict) else {}
        sender = str(
            sender_obj.get("aadObjectId")
            or sender_obj.get("id")
            or payload.get("sender_id")
            or ""
        )
        text = str(payload.get("text") or "")
        conv = (
            payload.get("conversation") if isinstance(payload.get("conversation"), dict) else {}
        )
        conv_id = str(conv.get("id") or payload.get("conversation_id") or "")[:120]
        return self.process_message(
            sender,
            text,
            requested_action=payload.get("requested_action"),
            executor=executor,
            outbound_meta={"conversation_id": conv_id} if conv_id else None,
        )
