"""Extração revisada de fatos duráveis a partir de mensagens do usuário (Fase 18.5).

- Analisa apenas mensagens com papel ``"user"`` e exige ``quote`` literal verificada como
  substring exata da mensagem original.
- Descarta qualquer candidato que contenha segredo ou dado pessoal sensível (``secret_scanner``).
- Mantém ``fact-extraction.json`` com lista de fatos aceitos (<= 500) e ``rejected_hashes``
  (<= 1000) para nunca voltar a propor um fato explicitamente rejeitado.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets

MAX_ACCEPTED = 500
MAX_REJECTED = 1000
MAX_FACT_CHARS = 300
MAX_FILE_BYTES = 512 * 1024
MAX_PENDING = 5
REVIEW_TTL_S = 300.0

_DURABLE_PATTERNS = (
    (
        "preference",
        re.compile(
            r"(?i)\b(?:eu\s+prefiro|prefiro|gosto\s+mais\s+de|uso\s+sempre|"
            r"minha\s+linguagem\s+favorita\s+[eé]|i\s+prefer|my\s+favorite\s+"
            r"(?:language|editor|tool)\s+is)\b[^.!?\n]{2,180}"
        ),
    ),
    (
        "work",
        re.compile(
            r"(?i)\b(?:eu\s+trabalho\s+(?:na|no|em|como|com)|"
            r"trabalho\s+(?:na|no|em|como|com)|meu\s+projeto\s+principal(?:\s+[eé])?|"
            r"i\s+work\s+(?:at|as|in|with))\b[^.!?\n]{2,180}"
        ),
    ),
    (
        "profile",
        re.compile(
            r"(?i)\b(?:meu\s+nome\s+[eé]|me\s+chamo|moro\s+(?:em|no|na)|"
            r"meu\s+fuso(?:\s+hor[aá]rio)?\s+[eé]|my\s+name\s+is|i\s+live\s+in|"
            r"my\s+timezone\s+is)\b[^.!?\n]{2,180}"
        ),
    ),
    (
        "explicit",
        re.compile(
            r"(?i)(?:lembre\s+que|fato\s*:|remember\s+that|fact\s*:)\s*([^\n.!?]{4,200})"
        ),
    ),
)


class FactExtractionError(ValueError):
    """Erro de validação ou persistência na extração de fatos."""


def fact_hash(text: str) -> str:
    """Hash determinístico normalizado para deduplicação e bloqueio de rejeitados."""
    norm = " ".join((text or "").split()).casefold()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def _msg_role_content(msg: object) -> tuple[str, str]:
    if isinstance(msg, dict):
        return str(msg.get("role", "")), str(msg.get("content", ""))
    return str(getattr(msg, "role", "")), str(getattr(msg, "content", ""))


class FactExtractor:
    """Capacidade revisada ``fact_extraction`` com persistência em JSON no workspace."""

    def __init__(self, workspace: Path, *, clock=time.monotonic) -> None:
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            raise FactExtractionError("Workspace deve usar um caminho absoluto.")
        self.path = self.workspace / "fact-extraction.json"
        self._clock = clock
        self._lock = RLock()
        self._pending: dict[str, dict] = {}
        self.workspace.mkdir(parents=True, exist_ok=True)

    def _expire(self) -> None:
        now = self._clock()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def discard(self) -> None:
        with self._lock:
            self._pending.clear()

    def reset(self) -> None:
        self.discard()

    def _read_store(self) -> dict:
        if self.path.is_symlink():
            raise FactExtractionError("Arquivo de fatos inválido (link simbólico).")
        if not self.path.exists():
            return {"version": 1, "accepted": [], "rejected_hashes": []}
        if self.path.stat().st_size > MAX_FILE_BYTES:
            raise FactExtractionError("Arquivo de fatos excede limite de 512 KiB.")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FactExtractionError("Arquivo de fatos corrompido.") from exc
        if not isinstance(data, dict):
            raise FactExtractionError("Estrutura de fatos inválida.")
        accepted = data.get("accepted", [])
        rejected = data.get("rejected_hashes", [])
        if not isinstance(accepted, list) or not isinstance(rejected, list):
            raise FactExtractionError("Listas de fatos inválidas.")
        return {
            "version": 1,
            "accepted": accepted[:MAX_ACCEPTED],
            "rejected_hashes": [str(h) for h in rejected[:MAX_REJECTED]],
        }

    def _write_store(self, data: dict) -> None:
        if self.path.is_symlink():
            raise FactExtractionError("Arquivo de fatos inválido (link simbólico).")
        payload = {
            "version": 1,
            "accepted": data["accepted"][:MAX_ACCEPTED],
            "rejected_hashes": data["rejected_hashes"][:MAX_REJECTED],
        }
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(6)}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_facts(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._read_store()["accepted"])

    def status(self) -> dict:
        with self._lock:
            self._expire()
            store = self._read_store()
            return {
                "available": True,
                "accepted_count": len(store["accepted"]),
                "rejected_count": len(store["rejected_hashes"]),
                "max_accepted": MAX_ACCEPTED,
                "max_rejected": MAX_REJECTED,
                "facts": deepcopy(store["accepted"]),
                "pending_reviews": len(self._pending),
            }

    def extract_candidates(self, messages: list | tuple) -> list[dict]:
        """Extrai candidatos determinísticos apenas de falas ``user`` com citação literal."""
        with self._lock:
            store = self._read_store()
        accepted_hashes = {item.get("fact_hash") for item in store["accepted"]}
        rejected = set(store["rejected_hashes"])
        seen_hashes: set[str] = set()
        candidates: list[dict] = []

        for idx, msg in enumerate(messages or ()):
            role, content = _msg_role_content(msg)
            if role != "user" or not content or not content.strip():
                continue
            for category, pattern in _DURABLE_PATTERNS:
                for match in pattern.finditer(content):
                    raw_quote = (match.group(1) if match.lastindex else match.group(0)).strip()
                    raw_quote = raw_quote[:MAX_FACT_CHARS].strip()
                    if not raw_quote or raw_quote not in content:
                        continue
                    _, secret_hits = mask_secrets(raw_quote, include_pii=True)
                    if secret_hits:
                        continue
                    inj = inspect_untrusted_text(raw_quote, source="fact_candidate")
                    if inj["suspicious"]:
                        continue
                    fhash = fact_hash(raw_quote)
                    if fhash in rejected or fhash in accepted_hashes or fhash in seen_hashes:
                        continue
                    seen_hashes.add(fhash)
                    candidates.append(
                        {
                            "fact_hash": fhash,
                            "fact": raw_quote,
                            "quote": raw_quote,
                            "category": category,
                            "message_index": idx,
                            "verified_quote": True,
                        }
                    )
                    if len(candidates) >= 20:
                        return candidates
        return candidates

    def prepare(self, action: str | None = None, parameters: dict | None = None) -> dict:
        if not isinstance(parameters, dict):
            raise FactExtractionError("Parâmetros inválidos para extração de fatos.")
        action_name = action or str(parameters.get("action") or "accept")

        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise FactExtractionError("Confirme ou descarte revisões de fatos anteriores.")
            store = self._read_store()

            if action_name == "accept":
                fact_text = parameters.get("fact")
                quote = parameters.get("quote", fact_text)
                source_message = parameters.get("source_message")
                category = str(parameters.get("category") or "general")[:32]
                if (
                    not isinstance(fact_text, str)
                    or not fact_text.strip()
                    or len(fact_text.strip()) > MAX_FACT_CHARS
                ):
                    raise FactExtractionError("Fato deve ter entre 1 e 300 caracteres.")
                if (
                    not isinstance(quote, str)
                    or not quote.strip()
                    or len(quote.strip()) > MAX_FACT_CHARS
                ):
                    raise FactExtractionError("Citação literal obrigatória (1 a 300 caracteres).")
                clean_fact = fact_text.strip()
                clean_quote = quote.strip()
                if isinstance(source_message, str) and clean_quote not in source_message:
                    raise FactExtractionError(
                        "Citação não corresponde literalmente à mensagem do usuário."
                    )
                _, fact_secrets = mask_secrets(clean_fact, include_pii=True)
                _, quote_secrets = mask_secrets(clean_quote, include_pii=True)
                if fact_secrets or quote_secrets:
                    raise FactExtractionError(
                        "Fato contém segredo ou dado pessoal sensível e foi recusado."
                    )
                fhash = fact_hash(clean_fact)
                if fhash in store["rejected_hashes"]:
                    raise FactExtractionError(
                        "Este fato já foi rejeitado anteriormente e não será salvo."
                    )
                if any(item.get("fact_hash") == fhash for item in store["accepted"]):
                    raise FactExtractionError("Este fato já está salvo.")
                if len(store["accepted"]) >= MAX_ACCEPTED:
                    raise FactExtractionError("Limite máximo de 500 fatos aceitos atingido.")
                payload = {
                    "action": "accept",
                    "fact_id": secrets.token_hex(8),
                    "fact_hash": fhash,
                    "fact": clean_fact,
                    "quote": clean_quote,
                    "category": category,
                }
                preview = {
                    "action": "accept",
                    "fact": clean_fact,
                    "quote": clean_quote,
                    "category": category,
                    "effect": f"Salvar fato revisado com citação verificada: '{clean_fact}'.",
                }
            elif action_name == "reject":
                raw_hash = parameters.get("fact_hash")
                raw_fact = parameters.get("fact") or parameters.get("quote")
                if isinstance(raw_hash, str) and raw_hash.strip():
                    fhash = raw_hash.strip()[:64]
                elif isinstance(raw_fact, str) and raw_fact.strip():
                    fhash = fact_hash(raw_fact)
                else:
                    raise FactExtractionError("Informe fact_hash ou fact para rejeitar.")
                payload = {"action": "reject", "fact_hash": fhash}
                preview = {
                    "action": "reject",
                    "fact_hash": fhash,
                    "effect": (
                        "Registrar rejeição permanente do fato para não voltar a propor."
                    ),
                }
            elif action_name == "remove":
                fact_id = str(parameters.get("fact_id") or "").strip()
                if not fact_id or not any(
                    item.get("fact_id") == fact_id for item in store["accepted"]
                ):
                    raise FactExtractionError("Fato informado não encontrado.")
                payload = {"action": "remove", "fact_id": fact_id}
                preview = {
                    "action": "remove",
                    "fact_id": fact_id,
                    "effect": f"Remover fato salvo '{fact_id}'.",
                }
            else:
                raise FactExtractionError("Ação inválida para extração de fatos.")

            request_id = secrets.token_hex(16)
            digest_hex = hashlib.sha256(
                f"{request_id}:{json.dumps(payload, sort_keys=True)}".encode("utf-8")
            ).hexdigest()
            self._pending[request_id] = {
                "payload": payload,
                "hash": digest_hex,
                "preview": preview,
                "expires": self._clock() + REVIEW_TTL_S,
            }
            return {
                "request_id": request_id,
                "payload_hash": digest_hex,
                "preview": preview,
                "expires_in": int(REVIEW_TTL_S),
            }

    def summary(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise FactExtractionError("Revisão de fato expirada ou alterada.")
            return str(entry["preview"]["effect"])

    def action(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise FactExtractionError("Revisão de fato expirada ou alterada.")
            return str(entry["payload"]["action"])

    def __call__(self, proposal) -> ExecutionReceipt:
        if proposal.capability != "fact_extraction":
            return ExecutionReceipt(
                EffectState.FAILED,
                "Capacidade de fatos inválida.",
                {"execution_skipped": True},
            )
        with self._lock:
            self._expire()
            entry = self._pending.pop(proposal.parameters.get("request_id"), None)
            if entry is None or entry["hash"] != proposal.parameters.get("payload_hash"):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Revisão de fato ausente, expirada ou alterada.",
                    {"execution_skipped": True},
                )
            payload = entry["payload"]
            action_name = payload["action"]
            try:
                store = self._read_store()
                if action_name == "accept":
                    if payload["fact_hash"] in store["rejected_hashes"]:
                        raise FactExtractionError("Fato já foi rejeitado anteriormente.")
                    if len(store["accepted"]) >= MAX_ACCEPTED:
                        raise FactExtractionError("Limite máximo de 500 fatos aceitos atingido.")
                    item = {
                        "fact_id": payload["fact_id"],
                        "fact_hash": payload["fact_hash"],
                        "fact": payload["fact"],
                        "quote": payload["quote"],
                        "category": payload["category"],
                        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    }
                    store["accepted"].append(item)
                    self._write_store(store)
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Fato revisado salvo na memória do projeto.",
                        {"state_verified": True, "fact": item},
                    )
                if action_name == "reject":
                    fhash = payload["fact_hash"]
                    if fhash not in store["rejected_hashes"]:
                        if len(store["rejected_hashes"]) >= MAX_REJECTED:
                            store["rejected_hashes"].pop(0)
                        store["rejected_hashes"].append(fhash)
                        self._write_store(store)
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Fato marcado como rejeitado e não será proposto novamente.",
                        {"state_verified": True, "fact_hash": fhash},
                    )
                if action_name == "remove":
                    fid = payload["fact_id"]
                    before = len(store["accepted"])
                    store["accepted"] = [
                        item for item in store["accepted"] if item.get("fact_id") != fid
                    ]
                    if len(store["accepted"]) == before:
                        raise FactExtractionError("Fato já removido.")
                    self._write_store(store)
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Fato removido da lista de fatos aceitos.",
                        {"state_verified": True, "fact_id": fid},
                    )
                raise FactExtractionError("Ação de fatos desconhecida.")
            except (FactExtractionError, OSError, ValueError) as exc:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    str(exc)[:300],
                    {"execution_skipped": False},
                )
