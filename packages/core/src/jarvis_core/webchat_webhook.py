"""Webchat local em loopback e webhook HTTP com token (Fase 22.4)."""

from __future__ import annotations

import ipaddress
import json
import secrets
import time
from collections import deque
from pathlib import Path
from threading import RLock

from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

MAX_TEXT_CHARS = 4000
MAX_WEBHOOK_BYTES = 32_768
MAX_HISTORY = 100


class WebchatWebhookError(ValueError):
    """Erro de validação de loopback, token ou payload em webchat/webhook."""


def validate_loopback_host(host: str) -> str:
    """Aceita apenas IPs explícitos de loopback (ex.: 127.0.0.1 ou ::1)."""
    if not isinstance(host, str) or not host.strip():
        raise WebchatWebhookError("Informe um endereço IP de loopback.")
    try:
        addr = ipaddress.ip_address(host.strip())
    except ValueError as exc:
        raise WebchatWebhookError("Host inválido; use endereço IP de loopback.") from exc
    if not addr.is_loopback:
        raise WebchatWebhookError("Webchat e webhook só podem escutar em loopback.")
    return str(addr)


def verify_webhook_token(provided: str, expected: str) -> bool:
    """Compara tokens em tempo constante; strings vazias sempre retornam False."""
    if (
        not isinstance(provided, str)
        or not isinstance(expected, str)
        or not provided.strip()
        or not expected.strip()
    ):
        return False
    return secrets.compare_digest(provided.strip(), expected.strip())


def render_webchat_html() -> str:
    """Página HTML local autossuficiente, sem CDN externo e sem token embutido."""
    return """<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <title>Jarvis 3.0 — Webchat local</title>
  <style>
    body {
      font-family: system-ui, sans-serif; max-width: 680px; margin: 2rem auto; padding: 0 1rem;
    }
    textarea, input { width: 100%; box-sizing: border-box; margin: .4rem 0; padding: .5rem; }
    #log { border: 1px solid #ccc; min-height: 180px; padding: .75rem; white-space: pre-wrap; }
  </style>
</head>
<body>
  <h1>Webchat local (somente loopback)</h1>
  <label>Token efêmero da sessão:
    <input id="tok" type="password" placeholder="Cole o token local do core" />
  </label>
  <div id="log" aria-live="polite"></div>
  <textarea id="msg" rows="3" placeholder="Digite sua mensagem..."></textarea>
  <button id="send" type="button">Enviar</button>
  <script>
    const log = document.getElementById('log');
    document.getElementById('send').addEventListener('click', async () => {
      const token = document.getElementById('tok').value.trim();
      const text = document.getElementById('msg').value.trim();
      if (!token || !text) return;
      const resp = await fetch('/v1/webchat/message', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
        body: JSON.stringify({ text })
      });
      const data = await resp.json();
      log.textContent += '\\nVocê: ' + text + '\\nJarvis: ' + (data.reply || data.error);
      document.getElementById('msg').value = '';
    });
  </script>
</body>
</html>
"""


class WebchatWebhookService:
    """Conversa local por navegador em loopback e entrada por webhook com token."""

    def __init__(
        self,
        data_dir: Path,
        *,
        host: str = "127.0.0.1",
        responder=None,
        clock=time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise WebchatWebhookError("Pasta do webchat deve ser absoluta.")
        self.host = validate_loopback_host(host)
        self._responder = responder
        self._clock = clock
        self._lock = RLock()
        self._history: deque[dict] = deque(maxlen=MAX_HISTORY)

    def handle_webchat_message(self, text: str, *, session_id: str = "default") -> dict:
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
            raise WebchatWebhookError(f"Mensagem deve ter entre 1 e {MAX_TEXT_CHARS} caracteres.")
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 64:
            raise WebchatWebhookError("session_id inválido.")
        masked, _ = mask_secrets(text.strip(), include_pii=False)
        inj = inspect_untrusted_text(masked, source="webchat")
        if self._responder is not None:
            reply = str(self._responder.reply(masked))[:MAX_TEXT_CHARS]
        else:
            reply = f"Webchat local: {masked[:240]}"
        entry = {
            "channel": "webchat",
            "session_id": session_id.strip(),
            "masked_text": masked,
            "reply": reply,
            "injection_suspicious": bool(inj["suspicious"]),
            "at": float(self._clock()),
        }
        with self._lock:
            self._history.append(entry)
        return dict(entry)

    def handle_webhook(
        self,
        payload: dict,
        *,
        provided_token: str,
        expected_token: str,
    ) -> dict:
        if not verify_webhook_token(provided_token, expected_token):
            raise WebchatWebhookError("Token de webhook inválido.")
        if not isinstance(payload, dict):
            raise WebchatWebhookError("Payload de webhook deve ser um objeto JSON.")
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_WEBHOOK_BYTES:
            raise WebchatWebhookError("Payload de webhook excede 32 KiB.")

        raw_text = payload.get("text") or payload.get("message") or payload.get("event") or ""
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise WebchatWebhookError("Webhook exige campo text/message não vazio.")
        if len(raw_text) > MAX_TEXT_CHARS:
            raise WebchatWebhookError(f"Texto do webhook excede {MAX_TEXT_CHARS} caracteres.")

        masked, _ = mask_secrets(raw_text.strip(), include_pii=False)
        inj = inspect_untrusted_text(masked, source="webhook")
        has_action = (
            payload.get("requested_action") is not None or payload.get("action") is not None
        )
        if self._responder is not None:
            reply = str(self._responder.reply(masked))[:MAX_TEXT_CHARS]
        else:
            reply = f"Webhook recebido com segurança: {masked[:200]}"
        entry = {
            "accepted": True,
            "channel": "webhook",
            "reply": reply,
            "masked_text": masked,
            "proposal_required": True if has_action else False,
            "auto_executed": False,
            "injection_suspicious": bool(inj["suspicious"]),
            "untrusted_content": True,
            "at": float(self._clock()),
        }
        with self._lock:
            self._history.append(entry)
        return entry

    def history(self) -> list[dict]:
        with self._lock:
            return list(self._history)
