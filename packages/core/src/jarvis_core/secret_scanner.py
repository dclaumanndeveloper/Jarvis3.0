"""Scanner determinístico local para segredos e PII em entradas e saídas de modelo (Fase 17.2).

- Opera inteiramente em memória com padrões determinísticos e validações matemáticas (Luhn para
  cartões, dígitos verificadores módulo 11 para CPF), sem uso de modelo nem acesso à rede.
- O resultado de inspeção (`findings`) registra somente metadados (`kind`, `category`, intervalo e
  rótulo de substituição); valores brutos nunca aparecem nos achados nem em mensagens de erro.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_SCAN_CHARS = 200_000


@dataclass(frozen=True)
class _Candidate:
    kind: str
    category: str
    start: int
    end: int
    replacement: str
    priority: int


_PEM_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]{1,16384}?"
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
)
_ANTHROPIC_RE = re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")
_OPENAI_RE = re.compile(r"\bsk-(?:proj-|svcacct-|live-|test-)?[A-Za-z0-9_-]{20,}\b")
_GITHUB_RE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_SLACK_RE = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b")
_GOOGLE_RE = re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")
_AWS_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_TELEGRAM_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b")
_BEARER_RE = re.compile(
    r"(?i)\b(?:authorization\s*:\s*bearer|bearer)\s+([A-Za-z0-9._~+/=-]{16,})"
)
_URL_CREDS_RE = re.compile(r"(?i)\bhttps?://([^\s/:@]{1,64}:[^\s/@]{1,128})@")
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|senha|api[_-]?key|secret[_-]?key|"
    r"access[_-]?token|client[_-]?secret)\b\s*[:=]\s*"
    r"(?:(?P<q>[\"'])(?P<qv>[^\"'\r\n]{4,128})(?P=q)|(?P<uv>[^\s\"'`,;}\]]{4,128}))"
)

_CPF_RE = re.compile(r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,120}\.[A-Za-z]{2,16}\b")

_SECRET_SPECS: tuple[tuple[str, re.Pattern[str], int, str, int], ...] = (
    ("pem_private_key", _PEM_RE, 0, "[chave privada removida]", 100),
    ("anthropic_key", _ANTHROPIC_RE, 0, "[chave de api removida]", 95),
    ("openai_key", _OPENAI_RE, 0, "[chave de api removida]", 90),
    ("github_token", _GITHUB_RE, 0, "[token github removido]", 90),
    ("slack_token", _SLACK_RE, 0, "[token slack removido]", 90),
    ("google_api_key", _GOOGLE_RE, 0, "[chave google removida]", 90),
    ("aws_access_key", _AWS_RE, 0, "[chave aws removida]", 90),
    ("telegram_bot_token", _TELEGRAM_RE, 0, "[token telegram removido]", 88),
    ("jwt", _JWT_RE, 0, "[token jwt removido]", 85),
    ("bearer_token", _BEARER_RE, 1, "[token removido]", 80),
    ("url_credentials", _URL_CREDS_RE, 1, "[credenciais removidas]", 82),
)


def _cpf_ok(digits: str) -> bool:
    if len(digits) != 11 or len(set(digits)) == 1:
        return False
    nums = [int(ch) for ch in digits]
    for size in (9, 10):
        total = sum(nums[idx] * (size + 1 - idx) for idx in range(size))
        rem = (total * 10) % 11
        check = 0 if rem >= 10 else rem
        if nums[size] != check:
            return False
    return True


def _luhn_ok(digits: str) -> bool:
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for idx, ch in enumerate(digits):
        digit = int(ch)
        if idx % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _collect_candidates(text: str, *, include_pii: bool) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    for kind, pattern, group, replacement, priority in _SECRET_SPECS:
        for match in pattern.finditer(text):
            start, end = match.span(group)
            if end > start:
                candidates.append(_Candidate(kind, "secret", start, end, replacement, priority))
    for match in _ASSIGNMENT_RE.finditer(text):
        group_name = "qv" if match.group("qv") is not None else "uv"
        start, end = match.span(group_name)
        val = match.group(group_name)
        if val.startswith("[") and val.endswith("]"):
            continue
        candidates.append(
            _Candidate("password_assignment", "secret", start, end, "[segredo removido]", 75)
        )
    if include_pii:
        for match in _CPF_RE.finditer(text):
            digits = "".join(ch for ch in match.group(0) if ch.isdigit())
            if _cpf_ok(digits):
                candidates.append(
                    _Candidate("cpf", "pii", match.start(), match.end(), "[cpf removido]", 60)
                )
        for match in _CARD_RE.finditer(text):
            digits = "".join(ch for ch in match.group(0) if ch.isdigit())
            if _luhn_ok(digits):
                candidates.append(
                    _Candidate(
                        "credit_card",
                        "pii",
                        match.start(),
                        match.end(),
                        "[cartão removido]",
                        65,
                    )
                )
        for match in _EMAIL_RE.finditer(text):
            candidates.append(
                _Candidate("email", "pii", match.start(), match.end(), "[e-mail removido]", 50)
            )
    return candidates


def _resolve_overlaps(candidates: list[_Candidate]) -> list[_Candidate]:
    # Prefer earlier spans; for identical start or crossing overlaps, keep higher priority/length.
    ordered = sorted(
        candidates,
        key=lambda item: (item.start, -item.priority, -(item.end - item.start)),
    )
    accepted: list[_Candidate] = []
    for cand in ordered:
        if accepted and cand.start < accepted[-1].end:
            prev = accepted[-1]
            if cand.priority > prev.priority and cand.start == prev.start:
                accepted[-1] = cand
            continue
        accepted.append(cand)
    return accepted


def scan_secrets(text: str, *, include_pii: bool = True) -> list[dict[str, object]]:
    """Detecta segredos e PII sem nunca incluir o valor bruto nos achados."""
    if not isinstance(text, str) or not text:
        return []
    bounded = text[:MAX_SCAN_CHARS]
    accepted = _resolve_overlaps(_collect_candidates(bounded, include_pii=include_pii))
    return [
        {
            "kind": item.kind,
            "category": item.category,
            "start": item.start,
            "end": item.end,
            "replacement": item.replacement,
        }
        for item in accepted
    ]


def mask_secrets(
    text: str,
    *,
    include_pii: bool = True,
) -> tuple[str, list[dict[str, object]]]:
    """Mascara achados no texto delimitado e devolve `(texto_mascarado, findings)`."""
    if not isinstance(text, str) or not text:
        return (text if isinstance(text, str) else ""), []
    findings = scan_secrets(text, include_pii=include_pii)
    if not findings:
        return text, []
    bounded = text[:MAX_SCAN_CHARS]
    tail = text[MAX_SCAN_CHARS:]
    parts: list[str] = []
    cursor = 0
    for item in findings:
        start = int(item["start"])
        end = int(item["end"])
        parts.append(bounded[cursor:start])
        parts.append(str(item["replacement"]))
        cursor = end
    parts.append(bounded[cursor:])
    if tail:
        parts.append(tail)
    return "".join(parts), findings
