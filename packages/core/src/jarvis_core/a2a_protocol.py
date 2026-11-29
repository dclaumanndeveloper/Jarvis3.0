"""Protocolo A2A (Agent-to-Agent) somente em loopback com token e revisão (23.7)."""

from __future__ import annotations

import secrets
from urllib.parse import urlparse

from .agent_templates import AgentTemplateError, build_template_plan, list_templates
from .webchat_webhook import WebchatWebhookError, validate_loopback_host, verify_webhook_token


class A2AProtocolError(ValueError):
    """Erro de autenticação, loopback ou tarefa no protocolo A2A."""


def build_agent_card(*, base_url: str, host: str = "127.0.0.1") -> dict:
    """Expõe /.well-known/agent.json apenas em loopback, sem execução automática."""
    try:
        canonical_host = validate_loopback_host(host)
    except WebchatWebhookError as exc:
        raise A2AProtocolError(str(exc)) from exc
    if not isinstance(base_url, str) or not base_url.strip():
        raise A2AProtocolError("base_url inválida para cartão A2A.")
    parsed = urlparse(base_url.strip())
    if parsed.scheme != "http" or not parsed.hostname:
        raise A2AProtocolError("Cartão A2A deve usar URL HTTP local em loopback.")
    try:
        validate_loopback_host(parsed.hostname)
    except WebchatWebhookError as exc:
        raise A2AProtocolError(str(exc)) from exc

    skills = [
        {
            "id": tpl["id"],
            "name": tpl["name"],
            "description": tpl["description"],
            "requires_confirmation": True,
        }
        for tpl in list_templates()
    ]
    return {
        "name": "Jarvis 3.0",
        "version": "1.0",
        "url": base_url.strip().rstrip("/"),
        "host": canonical_host,
        "loopback_only": True,
        "auto_execute": False,
        "authentication": {"schemes": ["Bearer"]},
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "requiresHumanConfirmation": True,
        },
        "skills": skills,
    }


def handle_a2a_task(
    payload: dict,
    *,
    provided_token: str,
    expected_token: str,
) -> dict:
    """Converte tarefa A2A autenticada em plano revisável (status input-required)."""
    if not verify_webhook_token(provided_token, expected_token):
        raise A2AProtocolError("Token Bearer A2A inválido.")
    if not isinstance(payload, dict):
        raise A2AProtocolError("Payload de tarefa A2A inválido.")
    skill_id = str(payload.get("skill_id") or "").strip()
    raw_input = str(payload.get("input") or "").strip()
    raw_context = str(payload.get("context") or "")
    try:
        plan = build_template_plan(skill_id, goal=raw_input, context=raw_context)
    except AgentTemplateError as exc:
        raise A2AProtocolError(str(exc)) from exc

    return {
        "task_id": secrets.token_hex(12),
        "skill_id": skill_id,
        "status": "input-required",
        "requires_confirmation": True,
        "auto_executed": False,
        "untrusted_content": True,
        "plan": plan,
    }
