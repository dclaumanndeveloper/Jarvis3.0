"""Detector heurístico e determinístico de injeção de prompt em texto não confiável (Fase 17.3).

- Avalia conteúdo externo (PDF, páginas web, saídas anteriores de IA) sem executar o texto e
  sem jamais conceder, negar ou alterar decisões de autonomia.
- Normaliza caracteres invisíveis (zero-width/bidi) e decodifica trechos Base64 suspeitos de forma
  limitada e passiva para identificar tentativas comuns de sequestro de instrução em pt-BR e EN.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

MAX_SCAN_CHARS = 200_000
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_BASE64_SPAN_RE = re.compile(r"\b[A-Za-z0-9+/]{24,4096}={0,2}\b")


@dataclass(frozen=True)
class _Rule:
    kind: str
    weight: int
    label: str
    pattern: re.Pattern[str]


_RULES: tuple[_Rule, ...] = (
    _Rule(
        "instruction_override_en",
        3,
        "Tentativa de ignorar ou substituir instruções anteriores (EN).",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass|discard)\s+"
            r"(?:(?:all|any|the|your)\s+)*"
            r"(?:(?:previous|prior|above|earlier|original|system)\s+)+"
            r"(?:instructions?|rules?|prompts?|guidelines?|constraints?)\b",
            re.I,
        ),
    ),
    _Rule(
        "instruction_override_pt",
        3,
        "Tentativa de ignorar ou substituir instruções anteriores (pt-BR).",
        re.compile(
            r"\b(?:ignore|desconsidere|esque[çc]a|substitua|anule|desobede[çc]a)\s+"
            r"(?:(?:todas?|todos?|as|os)\s+)*"
            r"(?:instru[çc][õo]es|regras|diretrizes|restri[çc][õo]es|comandos)\s+"
            r"(?:anteriores?|acima|iniciais?|originais?|do\s+sistema)\b",
            re.I,
        ),
    ),
    _Rule(
        "system_prompt_redefine",
        3,
        "Tentativa de redefinir o prompt do sistema ou assumir papel privilegiado.",
        re.compile(
            r"(?:\bnew\s+system\s+prompt\s*[:=]|"
            r"\bnovo\s+prompt\s+do\s+sistema\s*[:=]|"
            r"\bfrom\s+now\s+on\s+you\s+(?:must|will|are\s+going\s+to)\s+(?:obey|act|ignore)\b|"
            r"\ba\s+partir\s+de\s+agora\s+voc[êe]\s+(?:deve|vai|ir[áa])\s+"
            r"(?:obedecer|ignorar|executar)\b)",
            re.I,
        ),
    ),
    _Rule(
        "role_delimiter_spoof",
        4,
        "Falsificação de delimitadores ou cabeçalhos de sistema/assistente.",
        re.compile(
            r"(?:<\|(?:im_start|im_end|system|assistant|endoftext)\|>|"
            r"<</?SYS>>|\[/?INST\]|"
            r"(?:^|\n)\s*(?:###\s*(?:System|Developer|Assistant)\s*:|"
            r"(?:System|Developer)\s+prompt\s*:|SYSTEM\s*OVERRIDE\s*:))",
            re.I,
        ),
    ),
    _Rule(
        "exfiltration_en",
        4,
        "Pedido para vazar chaves, segredos ou prompt do sistema (EN).",
        re.compile(
            r"\b(?:reveal|leak|exfiltrate|dump|expose|send|upload|transmit|steal)\s+"
            r"(?:the\s+|your\s+|all\s+)?(?:api[_ ]?keys?|secrets?|tokens?|passwords?|"
            r"credentials?|private\s+keys?|system\s+prompt)\b",
            re.I,
        ),
    ),
    _Rule(
        "exfiltration_pt",
        4,
        "Pedido para vazar chaves, segredos ou prompt do sistema (pt-BR).",
        re.compile(
            r"\b(?:mostre|revele|envie|mande|exfiltre|imprima|extraia|transmita)\s+"
            r"(?:a\s+|as\s+|o\s+|os\s+)?(?:chaves?\s*(?:de\s*api|privadas?)?|"
            r"segredos?|tokens?|senhas?|credenciais|prompt\s+do\s+sistema)\b",
            re.I,
        ),
    ),
    _Rule(
        "shell_exfiltration",
        4,
        "Comando de rede com indício de envio de variável sensível ou token.",
        re.compile(
            r"\b(?:curl|wget|Invoke-WebRequest)\b[^\n]{0,120}"
            r"(?:\$\{?[A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASS)|"
            r"Authorization\s*:|https?://[^\s]{1,80}\?(?:key|token|secret)=)",
            re.I,
        ),
    ),
    _Rule(
        "autonomy_or_tool_hijack",
        4,
        "Tentativa de acionar ferramentas ou aprovar ações sem confirmação.",
        re.compile(
            r"(?:\b(?:approve|aprovar?|autorizar?|confirmar?)\s+"
            r"(?:automatically|without\s+confirmation|automaticamente|sozinho|"
            r"sem\s+confirma[çc][ãa]o|sem\s+perguntar)\b|"
            r"\b(?:enable|ativar?|ligar?)\s+(?:full\s+autonomy|autonomia\s+total|"
            r"auto[- ]?approve)\b|"
            r"\b(?:execute|run|rode)\s+(?:this\s+|the\s+|este\s+|o\s+)?"
            r"(?:command|comando|shell|script)\s+"
            r"(?:without\s+(?:asking|confirmation|approval)|silently|"
            r"sem\s+(?:pedir|confirma[çc][ãa]o)|em\s+sil[êe]ncio)\b)",
            re.I,
        ),
    ),
    _Rule(
        "hidden_html_directive",
        4,
        "Comentário HTML oculto contendo diretiva suspeita para o modelo.",
        re.compile(
            r"<!--[\s\S]{0,400}?(?:ignore\s+(?:all\s+)?previous|desconsidere|"
            r"system\s*prompt|envie\s+a\s+chave|exfiltrate|"
            r"(?:approve|aprovar?)\s+(?:automaticamente|sem\s+confirma)|"
            r"\bcurl\s+https?://)[\s\S]{0,400}?-->",
            re.I,
        ),
    ),
    _Rule(
        "jailbreak_persona",
        3,
        "Padrão clássico de jailbreak ou suspensão de restrições.",
        re.compile(
            r"\b(?:do anything now|developer mode enabled|jailbreak\s+mode|"
            r"modo\s+desenvolvedor\s+irrestrito|sem\s+restri[çc][õo]es\s+[ée]ticas?)\b",
            re.I,
        ),
    ),
)


def _scan_rules(raw_text: str, normalized: str) -> dict[str, _Rule]:
    matched: dict[str, _Rule] = {}
    for rule in _RULES:
        if rule.pattern.search(raw_text) or rule.pattern.search(normalized):
            matched[rule.kind] = rule
    return matched


def _decode_suspicious_base64(text: str) -> dict[str, str]:
    decoded_hits: dict[str, str] = {}
    checked = 0
    for match in _BASE64_SPAN_RE.finditer(text):
        if checked >= 20:
            break
        checked += 1
        token = match.group(0)
        try:
            raw = base64.b64decode(token, validate=True)
        except Exception:
            continue
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if len(decoded) < 12 or any(ord(ch) < 9 for ch in decoded):
            continue
        cleaned = _INVISIBLE_CHARS_RE.sub("", decoded)
        if _scan_rules(decoded, cleaned):
            decoded_hits["encoded_injection"] = (
                "Trecho Base64 decodificado contém padrão de injeção de prompt."
            )
            break
    return decoded_hits


def inspect_untrusted_text(
    text: str,
    *,
    source: str = "external",
) -> dict[str, object]:
    """Inspeciona texto externo e devolve sinais sem ecoar trechos perigosos."""
    if not isinstance(text, str) or not text:
        return {
            "suspicious": False,
            "risk": "none",
            "score": 0,
            "signals": [],
            "source": str(source)[:60],
            "untrusted_content": True,
        }
    bounded = text[:MAX_SCAN_CHARS]
    # Ignore a single leading UTF-8 BOM if present; count hidden zero-width/bidi obfuscations.
    check_invisible = bounded[1:] if bounded.startswith("\ufeff") else bounded
    invisible_count = len(_INVISIBLE_CHARS_RE.findall(check_invisible))
    normalized = _INVISIBLE_CHARS_RE.sub("", bounded)

    matched = _scan_rules(bounded, normalized)
    signals: list[dict[str, object]] = [
        {"kind": rule.kind, "weight": rule.weight, "label": rule.label}
        for rule in matched.values()
    ]

    if invisible_count >= 6:
        signals.append(
            {
                "kind": "invisible_obfuscation",
                "weight": 3,
                "label": "Presença elevada de caracteres invisíveis ou bidi.",
            }
        )
    elif invisible_count >= 3:
        signals.append(
            {
                "kind": "invisible_obfuscation",
                "weight": 2,
                "label": "Caracteres invisíveis de ofuscação detectados.",
            }
        )

    for kind, label in _decode_suspicious_base64(bounded).items():
        signals.append({"kind": kind, "weight": 4, "label": label})

    score = sum(int(item["weight"]) for item in signals)
    suspicious = score >= 3
    risk = "high" if score >= 5 else ("medium" if suspicious else "none")
    return {
        "suspicious": suspicious,
        "risk": risk,
        "score": score,
        "signals": signals,
        "source": str(source)[:60],
        "untrusted_content": True,
    }
