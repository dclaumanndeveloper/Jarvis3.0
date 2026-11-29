"""Canal Slack restrito ao dono por ID Slack (U.../W...) e guarda SSRF (Fase 22.5b)."""

from __future__ import annotations

import re
import time
from pathlib import Path

from .autonomy import Autonomy
from .messaging_channel import MessagingChannelError, OwnerGatedChannel
from .ssrf_guard import SSRFError, validate_public_https_url

DEFAULT_SLACK_API_URL = "https://slack.com/api/"
SLACK_USER_RE = re.compile(r"^[UW][A-Z0-9]{6,20}$")


class SlackChannelError(MessagingChannelError):
    """Erro de configuração ou entrada no canal Slack."""


def validate_slack_api_url(url: str) -> str:
    """Aceita apenas endpoints HTTPS públicos em https://slack.com/api/..."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise SlackChannelError(str(exc)) from exc
    if not canonical.startswith("https://slack.com/api/"):
        raise SlackChannelError("Somente endpoints https://slack.com/api/ são aceitos.")
    return canonical


class SlackChannel(OwnerGatedChannel):
    """Canal conversacional Slack com bloqueio de não-donos e autonomia."""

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
            channel_name="slack",
            file_name="slack-channel.json",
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
        api_url: str = DEFAULT_SLACK_API_URL,
    ) -> dict:
        if not isinstance(owner_user_id, str) or not SLACK_USER_RE.fullmatch(
            owner_user_id.strip()
        ):
            raise SlackChannelError("owner_user_id Slack inválido (use formato U.../W...).")
        clean_url = validate_slack_api_url(api_url or DEFAULT_SLACK_API_URL)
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
            api_url=payload.get("api_url") or DEFAULT_SLACK_API_URL,
        )

    def handle_inbound(self, payload: dict, *, executor=None) -> dict:
        if not isinstance(payload, dict):
            raise SlackChannelError("Payload Slack inválido.")
        ev = payload.get("event") if isinstance(payload.get("event"), dict) else {}
        sender = str(ev.get("user") or payload.get("user") or payload.get("sender_id") or "")
        text = str(ev.get("text") or payload.get("text") or "")
        channel_id = str(ev.get("channel") or payload.get("channel") or "")[:32]
        return self.process_message(
            sender,
            text,
            requested_action=payload.get("requested_action"),
            executor=executor,
            outbound_meta={"channel_id": channel_id} if channel_id else None,
        )
