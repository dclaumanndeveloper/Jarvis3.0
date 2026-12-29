"""Consentimento permanente e revogável para a API NVIDIA, desligado por padrão."""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

FILE_NAME = "nvidia-consent.json"
VERSION = 1
MAX_BYTES = 4096
SCOPES = ("chat", "vision", "embeddings", "tools")

TRIAL_NOTICE = (
    "Os termos de teste da API NVIDIA restringem dados pessoais e confidenciais. "
    "Você foi avisado e escolheu seguir. Segredos e dados pessoais detectados "
    "continuam mascarados antes do envio."
)


class NvidiaConsentError(ValueError):
    """Consentimento NVIDIA inválido ou arquivo preservado."""


class NvidiaConsent:
    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            raise NvidiaConsentError("Pasta do projeto deve ser absoluta.")
        self.path = self.workspace / FILE_NAME
        self._pending: dict[str, dict] = {}

    def _default(self) -> dict:
        return {
            "version": VERSION,
            "chat": False,
            "vision": False,
            "embeddings": False,
            "tools": False,
        }

    def snapshot(self) -> dict:
        state = self._read()
        return {
            **state,
            "trial_notice": TRIAL_NOTICE,
            "off_by_default": True,
        }

    def allowed(self, scope: str) -> bool:
        if scope not in SCOPES:
            return False
        return bool(self._read().get(scope))

    def prepare(self, scope: str, enabled: bool) -> dict:
        if scope not in SCOPES or type(enabled) is not bool:
            raise NvidiaConsentError("Escopo de consentimento inválido.")
        request_id = secrets.token_hex(16)
        payload_hash = secrets.token_hex(16)
        self._pending[request_id] = {
            "scope": scope,
            "enabled": enabled,
            "hash": payload_hash,
            "expires": time.monotonic() + 300,
        }
        return {
            "request_id": request_id,
            "payload_hash": payload_hash,
            "expires_in": 300,
            "preview": {
                "scope": scope,
                "enabled": enabled,
                "trial_notice": TRIAL_NOTICE,
                "effect": (
                    "Liga o consentimento permanente deste escopo até você revogar."
                    if enabled
                    else (
                        "Revoga o consentimento; o próximo uso volta a pedir "
                        "confirmação ou fica bloqueado."
                    )
                ),
            },
        }

    def confirm(self, request_id: str, payload_hash: str) -> dict:
        item = self._pending.pop(request_id, None)
        if (
            item is None
            or item["hash"] != payload_hash
            or item["expires"] <= time.monotonic()
        ):
            raise NvidiaConsentError("Revisão de consentimento expirada ou inválida.")
        return self.set_scope(item["scope"], item["enabled"])

    def set_scope(self, scope: str, enabled: bool) -> dict:
        if scope not in SCOPES or type(enabled) is not bool:
            raise NvidiaConsentError("Escopo de consentimento inválido.")
        state = self._read()
        state[scope] = enabled
        self._write(state)
        return self.snapshot()

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise NvidiaConsentError("Arquivo de consentimento NVIDIA inválido.")
        if not self.path.exists():
            return self._default()
        try:
            if self.path.stat().st_size > MAX_BYTES:
                raise NvidiaConsentError("Consentimento NVIDIA excede o limite.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise NvidiaConsentError("Consentimento NVIDIA ilegível; original preservado.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or any(scope in raw and type(raw.get(scope)) is not bool for scope in SCOPES)
            or any(type(raw.get(scope)) is not bool for scope in ("chat", "vision", "embeddings"))
        ):
            raise NvidiaConsentError("Consentimento NVIDIA inválido; original preservado.")
        return {
            "version": VERSION,
            **{scope: bool(raw.get(scope, False)) for scope in SCOPES},
        }

    def _write(self, state: dict) -> None:
        encoded = json.dumps(
            {"version": VERSION, **{scope: bool(state.get(scope, False)) for scope in SCOPES}},
            ensure_ascii=False,
        )
        self.workspace.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(encoded)
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
