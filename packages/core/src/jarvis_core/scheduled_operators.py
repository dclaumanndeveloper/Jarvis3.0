"""Operadores agendados e manifestos TOML estritamente em modo proposta (Fase 23.3)."""

from __future__ import annotations

import json
import re
import secrets
import time
import tomllib
from copy import deepcopy
from zoneinfo import ZoneInfo

from .prompt_injection import inspect_untrusted_text
from .scheduler import GenericScheduler, SchedulerError, validate_cron
from .secret_scanner import mask_secrets

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")

BUILTIN_OPERATORS: dict[str, dict] = {
    "news_digest": {
        "id": "news_digest",
        "name": "Resumo de notícias",
        "description": "Consolida feeds sincronizados e propõe itens prioritários de leitura.",
        "cron": "0 7 * * *",
        "zone": "UTC",
        "proposal_only": True,
    },
    "system_monitor": {
        "id": "system_monitor",
        "name": "Monitor do sistema",
        "description": "Verifica contadores de saúde e disco locais e propõe manutenção.",
        "cron": "0 * * * *",
        "zone": "UTC",
        "proposal_only": True,
    },
    "knowledge_curator": {
        "id": "knowledge_curator",
        "name": "Curador de conhecimento",
        "description": "Identifica notas e fatos pendentes de revisão no grafo de conhecimento.",
        "cron": "0 22 * * *",
        "zone": "UTC",
        "proposal_only": True,
    },
    "researcher": {
        "id": "researcher",
        "name": "Pesquisador agendado",
        "description": "Prepara pauta de sub-perguntas com fontes já lidas para revisão.",
        "cron": "30 8 * * 1-5",
        "zone": "UTC",
        "proposal_only": True,
    },
}


class OperatorError(ValueError):
    """Erro de validação, manifesto TOML ou execução em operadores revisados."""


def list_operators() -> list[dict]:
    return [deepcopy(item) for item in BUILTIN_OPERATORS.values()]


def parse_operator_toml(toml_text: str) -> dict:
    """Analisa manifesto TOML fechado e recusa qualquer tentativa de execução autônoma."""
    if not isinstance(toml_text, str) or not toml_text.strip():
        raise OperatorError("Manifesto TOML do operador vazio.")
    if len(toml_text.encode("utf-8")) > 32_768:
        raise OperatorError("Manifesto TOML excede 32 KiB.")
    try:
        raw = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as exc:
        raise OperatorError(f"TOML inválido: {exc}") from exc

    allowed_keys = {"id", "name", "cron", "zone", "description", "proposal_only"}
    required_keys = {"id", "name", "cron", "zone", "description", "proposal_only"}
    if not isinstance(raw, dict) or set(raw) - allowed_keys or not required_keys <= set(raw):
        raise OperatorError("Manifesto TOML contém chaves desconhecidas ou ausentes.")

    op_id = str(raw["id"]).strip()
    if not ID_RE.fullmatch(op_id):
        raise OperatorError("id do operador inválido.")
    name = str(raw["name"]).strip()
    desc = str(raw["description"]).strip()
    if not name or len(name) > 120 or not desc or len(desc) > 500:
        raise OperatorError("name ou description fora dos limites.")
    if raw["proposal_only"] is not True:
        raise OperatorError("Operadores devem manter proposal_only = true obrigatoriamente.")

    cron_expr = str(raw["cron"]).strip()
    try:
        validate_cron(cron_expr)
    except SchedulerError as exc:
        raise OperatorError(str(exc)) from exc

    zone = str(raw["zone"]).strip()
    try:
        ZoneInfo(zone)
    except (ValueError, KeyError) as exc:
        raise OperatorError("Fuso IANA inválido no manifesto.") from exc

    return {
        "id": op_id,
        "name": name,
        "description": desc,
        "cron": cron_expr,
        "zone": zone,
        "proposal_only": True,
    }


def schedule_operator(
    scheduler: GenericScheduler,
    operator_id: str,
    *,
    cron: str = "0 8 * * *",
    zone: str = "UTC",
) -> dict:
    if operator_id not in BUILTIN_OPERATORS:
        raise OperatorError(f"Operador desconhecido: {operator_id!r}")
    op = BUILTIN_OPERATORS[operator_id]
    return scheduler.create_task(
        f"Operador: {op['name']}",
        "cron",
        capability="operator_proposal",
        action="propose",
        cron=cron,
        zone=zone,
        origin="external",
        parameters={"operator_id": operator_id, "proposal_only": True},
    )


def run_operator_proposal(operator_id: str, *, context: dict | None = None) -> dict:
    """Produz apenas proposta revisável para confirmação humana."""
    if operator_id not in BUILTIN_OPERATORS:
        raise OperatorError(f"Operador desconhecido: {operator_id!r}")
    if context is not None and not isinstance(context, dict):
        raise OperatorError("Contexto do operador deve ser objeto JSON.")
    op = BUILTIN_OPERATORS[operator_id]
    serialized = json.dumps(context or {}, ensure_ascii=False, sort_keys=True)
    masked_ctx, _ = mask_secrets(serialized[:4000], include_pii=False)
    inj = inspect_untrusted_text(masked_ctx, source=f"operator:{operator_id}")
    return {
        "proposal_id": secrets.token_hex(12),
        "operator_id": operator_id,
        "operator_name": op["name"],
        "requires_confirmation": True,
        "auto_executed": False,
        "proposal_only": True,
        "summary": f"Proposta revisável de {op['name']}: revise os dados antes de agir.",
        "context_preview": masked_ctx,
        "untrusted_content": bool(context),
        "injection_suspicious": bool(inj["suspicious"]),
        "created_at": time.time(),
    }
