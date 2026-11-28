"""Deterministic, read-only AI profile routing suggestions.

Never invokes models, probes external hosts, switches profiles automatically, or falls back.
"""

from __future__ import annotations

import re

from . import ai_protocol

VALID_TASKS = frozenset({"chat", "code", "research", "meeting", "plan", "vision", "embeddings"})
_LOCAL_ONLY_TASKS = frozenset({"vision", "embeddings"})
_SENSITIVE_TERMS = re.compile(
    r"\b(?:senha|password|token|chave|api[_ -]?key|cpf|cnpj|sigilo|"
    r"confidencial|privad[oa]|prontu[aá]rio|banc[aá]ri[oa]|extrato)\b",
    re.IGNORECASE,
)
_DOMAIN_HINTS = {
    "code": ("code", "coder", "deepseek", "starcoder", "codellama", "dev"),
    "vision": ("vision", "llava", "gemma4", "qwen2-vl", "minicpm", "-vl"),
    "embeddings": ("embed", "nomic", "bge", "mxbai", "e5"),
}
_COMPLEX_HINTS = re.compile(
    r"\b(?:compar|sintetiz|arquitet|revis[aã]o profunda|refator|tradeoff|contrato|ata|"
    r"plano completo|estrat[eé]gi)\b",
    re.IGNORECASE,
)


def _domain_match(task_kind: str, profile: dict) -> bool:
    haystack = f"{profile['name']} {profile['model']}".casefold()
    return any(hint in haystack for hint in _DOMAIN_HINTS.get(task_kind, ()))


def suggest_route(
    task_kind: str,
    text: str,
    profiles: list[dict] | tuple[dict, ...],
    *,
    local_ai_ready: bool = False,
    default_id: str = "",
) -> dict:
    """Suggest an eligible AI destination deterministically without selecting or sending."""
    if not isinstance(task_kind, str) or task_kind not in VALID_TASKS:
        raise ValueError("Tipo de tarefa inválido para sugestão de rota.")
    if text is None:
        text = ""
    if not isinstance(text, str) or len(text) > 10_000 or "\0" in text:
        raise ValueError("Texto inválido para análise local de rota.")
    if not isinstance(profiles, (list, tuple)):
        raise ValueError("Lista de perfis inválida.")

    has_sensitive_text = bool(_SENSITIVE_TERMS.search(text))
    sensitive_local_only = task_kind in _LOCAL_ONLY_TASKS or has_sensitive_text
    complex_non_sensitive = not sensitive_local_only and (
        len(text.strip()) >= 240 or bool(_COMPLEX_HINTS.search(text))
    )

    eligible = []
    blocked_cloud_count = 0
    local_candidate_count = 0

    if local_ai_ready:
        local_candidate_count += 1
        eligible.append(
            {
                "profile_id": "",
                "label": "Modo local atual (Ollama configurado)",
                "provider": "ollama",
                "model": "",
                "cloud": False,
                "domain_match": False,
                "score": 12 + (4 if default_id == "" else 0),
            }
        )

    validated = []
    for raw in profiles:
        try:
            valid = ai_protocol.profile(raw)
        except (ValueError, TypeError):
            continue
        is_cloud = valid["provider"] in ai_protocol.CLOUD
        has_cloud_tag = "cloud" in valid["model"].casefold()
        if sensitive_local_only and (is_cloud or has_cloud_tag):
            blocked_cloud_count += 1
            continue
        if not is_cloud and not has_cloud_tag:
            local_candidate_count += 1
        validated.append((valid, is_cloud))

    for valid, is_cloud in validated:
        matched = _domain_match(task_kind, valid)
        if is_cloud:
            base = 36 if valid["provider"] == "openai" else 35
            score = base if complex_non_sensitive else 8
        else:
            score = 22 if valid["provider"] == "ollama" else 20
        if matched:
            score += 25
        if valid["id"] == default_id:
            score += 2
        eligible.append(
            {
                "profile_id": valid["id"],
                "label": (
                    f"{valid['name']} · {ai_protocol.LABELS[valid['provider']]} "
                    f"({valid['model']})"
                ),
                "provider": valid["provider"],
                "model": valid["model"],
                "cloud": is_cloud,
                "domain_match": matched,
                "score": score,
            }
        )

    eligible.sort(
        key=lambda item: (
            -item["score"],
            item["cloud"],
            item["provider"],
            item["label"],
            item["profile_id"],
        )
    )

    if not eligible:
        if sensitive_local_only and blocked_cloud_count:
            reason = (
                "Conteúdo sensível detectado ou tarefa restrita (visão/embeddings): "
                f"{blocked_cloud_count} perfil(is) em nuvem foram recusados. "
                "Configure um perfil local ou ative o Ollama local."
            )
        else:
            reason = (
                "Nenhum perfil compatível ou Ollama local ativo encontrado. "
                "Cadastre um perfil em Sistema → Provedores de IA ou ative o Ollama local."
            )
        return {
            "task_kind": task_kind,
            "suggested_profile_id": "",
            "suggested_label": "Nenhum destino disponível",
            "provider": "none",
            "cloud": False,
            "requires_cloud_review": False,
            "sensitive_local_only": sensitive_local_only,
            "reason": reason,
            "notice": (
                "Sugestão determinística somente leitura; nenhum perfil é trocado ou "
                "enviado automaticamente."
            ),
            "candidates": [],
        }

    best = eligible[0]
    reasons = []
    if sensitive_local_only:
        if blocked_cloud_count:
            reasons.append(
                f"{blocked_cloud_count} perfil(is) em nuvem excluído(s) por privacidade "
                "(visão/embeddings ou termo sensível)."
            )
        else:
            reasons.append("Rota mantida estritamente local por privacidade.")
    elif best["cloud"]:
        if local_candidate_count == 0:
            reasons.append(
                "Nenhum perfil local ativo encontrado; requer revisão explícita antes de enviar."
            )
        else:
            reasons.append(
                "Texto extenso ou tarefa analítica sem termos sensíveis; "
                "perfil cloud sugerido apenas após revisão e alerta de saída."
            )
    else:
        reasons.append("Perfil local priorizado para manter dados no computador e sem custo.")

    if best["domain_match"]:
        reasons.append(f"Nome/modelo compatível com `{task_kind}`.")

    return {
        "task_kind": task_kind,
        "suggested_profile_id": best["profile_id"],
        "suggested_label": best["label"],
        "provider": best["provider"],
        "cloud": best["cloud"],
        "requires_cloud_review": best["cloud"],
        "sensitive_local_only": sensitive_local_only,
        "reason": " ".join(reasons),
        "notice": (
            "Sugestão determinística somente leitura; nenhum perfil é trocado ou "
            "enviado automaticamente."
        ),
        "candidates": [
            {
                "profile_id": item["profile_id"],
                "label": item["label"],
                "provider": item["provider"],
                "cloud": item["cloud"],
                "score": item["score"],
            }
            for item in eligible[:5]
        ],
    }
