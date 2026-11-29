"""Resumo determinístico de sessões longas preservando o histórico completo (Fase 18.8).

- Estima tokens da sessão e, apenas quando ultrapassa ``token_threshold`` e há mensagens
  além de ``keep_recent``, resume as mensagens mais antigas mantendo ``keep_recent`` intactas.
- Mascara segredos e dados pessoais sensíveis no texto do resumo via ``secret_scanner``.
- Nunca apaga, trunca nem altera mensagens persistidas no SQLite (``history_preserved: True``).
"""

from __future__ import annotations

from .context_suggestions import estimate_tokens
from .secret_scanner import mask_secrets

DEFAULT_TOKEN_THRESHOLD = 4000
MIN_TOKEN_THRESHOLD = 128
MAX_TOKEN_THRESHOLD = 32000
DEFAULT_KEEP_RECENT = 8
MIN_KEEP_RECENT = 2
MAX_KEEP_RECENT = 40
DEFAULT_MAX_SUMMARY_CHARS = 2400
MIN_SUMMARY_CHARS = 200
MAX_SUMMARY_CHARS = 8000


class SessionSummaryError(ValueError):
    """Erro de validação nos parâmetros de resumo de sessão."""


def _normalize_message(msg: object, index: int) -> dict:
    if isinstance(msg, dict):
        return {
            "id": str(msg.get("id", f"m-{index}")),
            "turn_id": str(msg.get("turn_id", "")),
            "role": str(msg.get("role", "user")),
            "content": str(msg.get("content", "")),
            "kind": str(msg.get("kind", "deterministic")),
        }
    return {
        "id": str(getattr(msg, "id", f"m-{index}")),
        "turn_id": str(getattr(msg, "turn_id", "")),
        "role": str(getattr(msg, "role", "user")),
        "content": str(getattr(msg, "content", "")),
        "kind": str(getattr(msg, "kind", "deterministic")),
    }


def summarize_session(
    messages: list | tuple,
    *,
    token_threshold: int = DEFAULT_TOKEN_THRESHOLD,
    keep_recent: int = DEFAULT_KEEP_RECENT,
    max_summary_chars: int = DEFAULT_MAX_SUMMARY_CHARS,
) -> dict:
    """Resume mensagens antigas acima do limiar sem tocar o histórico persistido."""
    if isinstance(token_threshold, bool) or not isinstance(token_threshold, int):
        raise SessionSummaryError("token_threshold deve ser um inteiro.")
    if not MIN_TOKEN_THRESHOLD <= token_threshold <= MAX_TOKEN_THRESHOLD:
        raise SessionSummaryError(
            f"token_threshold deve ficar entre {MIN_TOKEN_THRESHOLD} e {MAX_TOKEN_THRESHOLD}."
        )
    if isinstance(keep_recent, bool) or not isinstance(keep_recent, int):
        raise SessionSummaryError("keep_recent deve ser um inteiro.")
    if not MIN_KEEP_RECENT <= keep_recent <= MAX_KEEP_RECENT:
        raise SessionSummaryError(
            f"keep_recent deve ficar entre {MIN_KEEP_RECENT} e {MAX_KEEP_RECENT}."
        )
    if isinstance(max_summary_chars, bool) or not isinstance(max_summary_chars, int):
        raise SessionSummaryError("max_summary_chars deve ser um inteiro.")
    if not MIN_SUMMARY_CHARS <= max_summary_chars <= MAX_SUMMARY_CHARS:
        raise SessionSummaryError(
            f"max_summary_chars deve ficar entre {MIN_SUMMARY_CHARS} e {MAX_SUMMARY_CHARS}."
        )

    normalized = [_normalize_message(msg, idx) for idx, msg in enumerate(messages or ())]
    estimated_tokens = sum(estimate_tokens(item["content"]) for item in normalized)
    needs_summary = estimated_tokens > token_threshold and len(normalized) > keep_recent

    if not needs_summary:
        recent = normalized[-keep_recent:] if normalized else []
        return {
            "history_preserved": True,
            "total_messages": len(normalized),
            "summarized_count": 0,
            "kept_recent_count": len(recent),
            "estimated_tokens": estimated_tokens,
            "token_threshold": token_threshold,
            "needs_summary": False,
            "summary_text": "",
            "redactions_count": 0,
            "recent_messages": recent,
        }

    older = normalized[:-keep_recent]
    recent = normalized[-keep_recent:]

    lines: list[str] = []
    redactions_count = 0
    for item in older:
        masked, findings = mask_secrets(item["content"], include_pii=True)
        redactions_count += len(findings)
        compact = " ".join(masked.split())
        if not compact:
            continue
        speaker = "Usuário" if item["role"] == "user" else "Jarvis"
        snippet = compact[:160] + ("…" if len(compact) > 160 else "")
        lines.append(f"- {speaker}: {snippet}")

    header = f"Resumo de {len(older)} mensagem(ns) anterior(es) (histórico completo preservado):"
    body_lines: list[str] = [header]
    used = len(header)
    for line in lines:
        addition = len(line) + 1
        if used + addition > max_summary_chars:
            omitted = len(lines) - (len(body_lines) - 1)
            if omitted > 0 and used + 48 <= max_summary_chars:
                body_lines.append(f"- … (+{omitted} mensagem(ns) adicional(is) no histórico)")
            break
        body_lines.append(line)
        used += addition

    return {
        "history_preserved": True,
        "total_messages": len(normalized),
        "summarized_count": len(older),
        "kept_recent_count": len(recent),
        "estimated_tokens": estimated_tokens,
        "token_threshold": token_threshold,
        "needs_summary": True,
        "summary_text": "\n".join(body_lines)[:max_summary_chars],
        "redactions_count": redactions_count,
        "recent_messages": recent,
    }
