"""Perfil editável do usuário ligado à Identidade do Jarvis (Fase 18.6).

- Armazenado em ``user-profile.json`` no workspace do projeto (incluído em ``LocalBackupService``).
- Toda alteração exige revisão e confirmação de uso único via ``/v1/user_profile``.
- Recusa gravação caso qualquer campo contenha segredo ou dado pessoal sensível detectado por
  ``secret_scanner``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock

from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets

FILE = "user-profile.json"
MAX_FILE_BYTES = 32 * 1024
MAX_PENDING = 4
REVIEW_TTL_S = 300.0
MAX_PREFACE_CHARS = 800
MAX_COMBINED_CHARS = 2200

STYLES = {
    "direto": "respostas curtas e objetivas",
    "detalhado": "explicações completas passo a passo",
    "didático": "tom pedagógico com exemplos claros",
    "técnico": "precisão técnica com termos exatos",
    "informal": "linguagem natural e leve",
}

DEFAULT_PROFILE = {
    "version": 1,
    "display_name": "",
    "role": "",
    "communication_style": "direto",
    "preferences": [],
    "working_notes": "",
}

STATEMENT = (
    "Preferências de trabalho escritas por você para orientar apenas o tom e o contexto das "
    "respostas quando combinadas com a Identidade. Segredos e chaves não são permitidos aqui e "
    "nada concede ações automáticas."
)


class UserProfileError(ValueError):
    """Erro de validação ou persistência do perfil do usuário."""


def _clean_text(value: object, limit: int, field: str, *, allow_newlines: bool = False) -> str:
    if not isinstance(value, str):
        raise UserProfileError(f"{field}: informe um texto válido.")
    stripped = value.strip()
    if len(stripped) > limit:
        raise UserProfileError(f"{field}: limite máximo de {limit} caracteres.")
    for ch in stripped:
        code = ord(ch)
        if code == 127 or (code < 32 and not (allow_newlines and ch in "\r\n")):
            raise UserProfileError(f"{field}: caracteres de controle não são permitidos.")
    _, findings = mask_secrets(stripped, include_pii=True)
    if findings:
        raise UserProfileError(
            f"{field}: segredo ou dado pessoal sensível detectado; não salve credenciais no perfil."
        )
    return stripped


def validate_profile(value: object) -> dict:
    """Valida e normaliza um perfil de usuário sem coerções implícitas."""
    if not isinstance(value, dict):
        raise UserProfileError("Perfil inválido.")
    allowed_keys = set(DEFAULT_PROFILE)
    if not set(value).issubset(allowed_keys):
        raise UserProfileError("Perfil contém campos desconhecidos.")

    version = value.get("version", 1)
    if type(version) is not int or version != 1:
        raise UserProfileError("Versão de perfil inválida.")

    display_name = _clean_text(value.get("display_name", ""), 80, "Nome de exibição")
    role = _clean_text(value.get("role", ""), 120, "Função ou contexto")
    style = value.get("communication_style", "direto")
    if not isinstance(style, str) or style not in STYLES:
        raise UserProfileError("Estilo de comunicação inválido.")

    raw_prefs = value.get("preferences", [])
    if not isinstance(raw_prefs, list) or len(raw_prefs) > 8:
        raise UserProfileError("Preferências: no máximo 8 itens.")
    prefs: list[str] = []
    seen_prefs: set[str] = set()
    for item in raw_prefs:
        cleaned = _clean_text(item, 120, "Preferência")
        if not cleaned:
            continue
        low = cleaned.casefold()
        if low in seen_prefs:
            raise UserProfileError("Preferências repetidas.")
        seen_prefs.add(low)
        prefs.append(cleaned)

    working_notes = _clean_text(
        value.get("working_notes", ""), 500, "Notas de trabalho", allow_newlines=True
    )

    normalized = {
        "version": 1,
        "display_name": display_name,
        "role": role,
        "communication_style": style,
        "preferences": prefs,
        "working_notes": working_notes,
    }
    if len(profile_preface(normalized)) > MAX_PREFACE_CHARS:
        raise UserProfileError(
            f"Resumo do perfil excede {MAX_PREFACE_CHARS} caracteres; encurte os campos."
        )
    return normalized


def profile_preface(profile: dict) -> str:
    """Prefácio textual enxuto derivado do perfil do usuário."""
    lines: list[str] = []
    if profile.get("display_name"):
        lines.append(f"Usuário: {profile['display_name']}.")
    if profile.get("role"):
        lines.append(f"Contexto de trabalho: {profile['role']}.")
    style = profile.get("communication_style", "direto")
    lines.append(f"Preferência de resposta: {style} ({STYLES.get(style, '')}).")
    if profile.get("preferences"):
        lines.append("Preferências declaradas: " + "; ".join(profile["preferences"]) + ".")
    if profile.get("working_notes"):
        lines.append("Notas de trabalho: " + profile["working_notes"])
    if lines:
        lines.append("Estas preferências orientam apenas o texto e não concedem permissões.")
    return "\n".join(lines)[:MAX_PREFACE_CHARS]


class UserProfile:
    """Capacidade revisada ``user_profile`` vinculada à Identidade."""

    def __init__(self, workspace: Path, *, clock=time.monotonic) -> None:
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            raise UserProfileError("Workspace deve usar caminho absoluto.")
        self.path = self.workspace / FILE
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

    def get(self) -> dict:
        with self._lock:
            if self.path.is_symlink():
                raise UserProfileError("Arquivo de perfil inválido (link simbólico).")
            if not self.path.exists():
                return deepcopy(DEFAULT_PROFILE)
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise UserProfileError("Arquivo de perfil excede 32 KiB.")
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise UserProfileError("Arquivo de perfil corrompido.") from exc
            return validate_profile(raw)

    def _write(self, profile: dict) -> None:
        if self.path.is_symlink():
            raise UserProfileError("Arquivo de perfil inválido (link simbólico).")
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(6)}.tmp")
        tmp.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def combined_preface(self, identity_preface: str = "") -> str:
        """Combina o prefácio da Identidade do Jarvis com o perfil do usuário."""
        ident = (identity_preface or "").strip()
        prof = profile_preface(self.get()).strip()
        parts = [part for part in (ident, prof) if part]
        return "\n\n".join(parts)[:MAX_COMBINED_CHARS]

    def status(self) -> dict:
        with self._lock:
            self._expire()
            current = self.get()
            return {
                "available": True,
                "saved": self.path.exists(),
                "profile": current,
                "preface": profile_preface(current),
                "styles": [{"id": k, "label": v} for k, v in STYLES.items()],
                "statement": STATEMENT,
                "pending_reviews": len(self._pending),
            }

    def prepare(self, action: str | None = None, parameters: dict | None = None) -> dict:
        if not isinstance(parameters, dict):
            raise UserProfileError("Parâmetros inválidos para perfil.")
        action_name = action or str(parameters.get("action") or "save")

        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise UserProfileError("Confirme ou descarte revisões de perfil anteriores.")

            if action_name == "save":
                raw_profile = parameters.get("profile")
                if raw_profile is None:
                    raw_profile = {
                        k: v for k, v in parameters.items() if k in set(DEFAULT_PROFILE)
                    }
                validated = validate_profile(raw_profile)
                payload = {"action": "save", "profile": validated}
                name_hint = validated["display_name"] or "sem nome definido"
                preview = {
                    "action": "save",
                    "profile": validated,
                    "preface": profile_preface(validated),
                    "effect": (
                        f"Salvar perfil local do usuário ({name_hint}, estilo "
                        f"{validated['communication_style']})."
                    ),
                }
            elif action_name == "reset":
                validated = deepcopy(DEFAULT_PROFILE)
                payload = {"action": "reset", "profile": validated}
                preview = {
                    "action": "reset",
                    "profile": validated,
                    "preface": profile_preface(validated),
                    "effect": "Restaurar perfil do usuário para os valores padrão.",
                }
            else:
                raise UserProfileError("Ação de perfil inválida.")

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
                raise UserProfileError("Revisão de perfil expirada ou alterada.")
            return str(entry["preview"]["effect"])

    def action(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise UserProfileError("Revisão de perfil expirada ou alterada.")
            return str(entry["payload"]["action"])

    def __call__(self, proposal) -> ExecutionReceipt:
        if proposal.capability != "user_profile":
            return ExecutionReceipt(
                EffectState.FAILED,
                "Capacidade de perfil inválida.",
                {"execution_skipped": True},
            )
        with self._lock:
            self._expire()
            entry = self._pending.pop(proposal.parameters.get("request_id"), None)
            if entry is None or entry["hash"] != proposal.parameters.get("payload_hash"):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Revisão de perfil ausente, expirada ou alterada.",
                    {"execution_skipped": True},
                )
            payload = entry["payload"]
            try:
                profile = validate_profile(payload["profile"])
                self._write(profile)
                return ExecutionReceipt(
                    EffectState.CONFIRMED,
                    "Perfil do usuário salvo localmente.",
                    {"state_verified": True, "profile": profile},
                )
            except (UserProfileError, OSError, ValueError) as exc:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    str(exc)[:300],
                    {"execution_skipped": False},
                )
