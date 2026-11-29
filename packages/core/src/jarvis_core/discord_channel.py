"""Canal Discord restrito ao dono por snowflake e guarda SSRF (Fase 22.5a)."""

from __future__ import annotations

import re
import time
from pathlib import Path

from .autonomy import Autonomy
from .messaging_channel import MessagingChannelError, OwnerGatedChannel
from .ssrf_guard import SSRFError, validate_public_https_url

DEFAULT_DISCORD_API_URL = "https://discord.com/api/v10"
SNOWFLAKE_RE = re.compile(r"^\d{15,22}$")


class DiscordChannelError(MessagingChannelError):
    """Erro de configuração ou entrada no canal Discord."""


def validate_discord_api_url(url: str) -> str:
    """Aceita apenas endpoints HTTPS públicos em https://discord.com/api/..."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise DiscordChannelError(str(exc)) from exc
    if not canonical.startswith("https://discord.com/api/"):
        raise DiscordChannelError("Somente endpoints https://discord.com/api/ são aceitos.")
    return canonical


class DiscordChannel(OwnerGatedChannel):
    """Canal conversacional Discord com bloqueio de não-donos e autonomia."""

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
            channel_name="discord",
            file_name="discord-channel.json",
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
        api_url: str = DEFAULT_DISCORD_API_URL,
    ) -> dict:
        if not isinstance(owner_user_id, str) or not SNOWFLAKE_RE.fullmatch(owner_user_id.strip()):
            raise DiscordChannelError("owner_user_id Discord inválido (snowflake 15-22 dígitos).")
        clean_url = validate_discord_api_url(api_url or DEFAULT_DISCORD_API_URL)
        return self.configure_owner(
            owner_user_id.strip(),
            enabled=enabled,
            owner_autonomy_enabled=owner_autonomy_enabled,
            extra_config={"api_url": clean_url},
        )

    def configure_payload(self, payload: dict) -> dict:
        return self.configure(
            owner_user_id=payload.get("owner_user_id", ""),
            enabled=payload.get("enabled", True),
            owner_autonomy_enabled=payload.get("owner_autonomy_enabled", False),
            api_url=payload.get("api_url") or DEFAULT_DISCORD_API_URL,
        )

    def handle_inbound(self, payload: dict, *, executor=None) -> dict:
        if not isinstance(payload, dict):
            raise DiscordChannelError("Payload Discord inválido.")
        author = payload.get("author") if isinstance(payload.get("author"), dict) else {}
        sender = str(author.get("id") or payload.get("sender_id") or "")
        text = str(payload.get("content") or payload.get("text") or "")
        channel_id = str(payload.get("channel_id") or "")[:32]
        return self.process_message(
            sender,
            text,
            requested_action=payload.get("requested_action"),
            executor=executor,
            outbound_meta={"channel_id": channel_id} if channel_id else None,
        )
