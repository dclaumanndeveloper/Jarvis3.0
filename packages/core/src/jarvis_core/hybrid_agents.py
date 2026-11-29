"""Orquestrador híbrido local + nuvem com revisão exata do que sai (Fase 23.5)."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from threading import RLock

from .ai_routing import _SENSITIVE_TERMS
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

REVIEW_TTL = 300
MAX_PENDING = 5


class HybridAgentError(ValueError):
    """Erro de validação ou revisão no fluxo híbrido local + nuvem."""


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class HybridAgentOrchestrator:
    """Modelo local gera rascunho; ajuda opcional em nuvem exige revisão do texto exato."""

    def __init__(self, *, mono=time.monotonic) -> None:
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def _expire(self) -> None:
        now = self._mono()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def prepare_cloud_assist(
        self,
        local_draft: str,
        *,
        question: str,
        cloud_profile_id: str,
    ) -> dict:
        if not isinstance(local_draft, str) or not local_draft.strip() or len(local_draft) > 8000:
            raise HybridAgentError("local_draft deve ter entre 1 e 8000 caracteres.")
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise HybridAgentError("question deve ter entre 1 e 2000 caracteres.")
        if not isinstance(cloud_profile_id, str) or not cloud_profile_id.strip():
            raise HybridAgentError("Informe cloud_profile_id para assistência externa.")

        masked_draft, f1 = mask_secrets(local_draft.strip(), include_pii=True)
        masked_q, f2 = mask_secrets(question.strip(), include_pii=True)
        redactions = len(f1) + len(f2)
        sent_text = f"Pergunta: {masked_q}\n\nRascunho local mascarado:\n{masked_draft}"
        sensitive_warning = bool(_SENSITIVE_TERMS.search(f"{local_draft}\n{question}"))

        request = {
            "cloud_profile_id": cloud_profile_id.strip()[:80],
            "local_draft": masked_draft,
            "question": masked_q,
            "sent_text": sent_text,
            "redactions_count": redactions,
            "sensitive_warning": sensitive_warning,
        }
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise HybridAgentError("Muitas revisões híbridas pendentes.")
            req_id = secrets.token_hex(16)
            sig = _digest({"id": req_id, "request": request})
            self._pending[req_id] = {
                "request": request,
                "hash": sig,
                "expires": self._mono() + REVIEW_TTL,
            }
            return {
                "request_id": req_id,
                "payload_hash": sig,
                "expires_in": REVIEW_TTL,
                "preview": {
                    "cloud_profile_id": request["cloud_profile_id"],
                    "sent_text": sent_text,
                    "redactions_count": redactions,
                    "sensitive_warning": sensitive_warning,
                    "requires_confirmation": True,
                },
            }

    def confirm_cloud_assist(
        self,
        request_id: str,
        payload_hash: str,
        *,
        cloud_runner=None,
    ) -> dict:
        if not isinstance(request_id, str) or not isinstance(payload_hash, str):
            raise HybridAgentError("Token de confirmação híbrida inválido.")
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if entry is None or not secrets.compare_digest(entry["hash"], payload_hash):
                raise HybridAgentError("Revisão híbrida expirada, inválida ou já consumida.")
            self._pending.pop(request_id, None)
            req = entry["request"]

        raw_cloud = (
            str(cloud_runner(req["sent_text"]))
            if cloud_runner is not None
            else "Assistência cloud simulada (nenhum provedor externo consultado)."
        )
        masked_cloud, _ = mask_secrets(raw_cloud[:4000], include_pii=False)
        inj = inspect_untrusted_text(masked_cloud, source=f"cloud:{req['cloud_profile_id']}")
        combined = f"{req['local_draft']}\n\n[Sugestão cloud revisável]\n{masked_cloud}"
        return {
            "cloud_profile_id": req["cloud_profile_id"],
            "sent_text": req["sent_text"],
            "redactions_count": req["redactions_count"],
            "local_draft": req["local_draft"],
            "cloud_suggestion": masked_cloud,
            "combined_output": combined,
            "untrusted_cloud_output": True,
            "injection_suspicious": bool(inj["suspicious"]),
        }
