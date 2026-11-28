"""Feedback explícito 👍/👎 por resposta do assistente, persistido por projeto (Fase 17.6).

- Armazena ``response-feedback.json`` no workspace do projeto atual (até 500 registros).
- Valida que ``message_id`` pertence a uma mensagem com papel ``assistant`` no projeto ativo,
  mascara segredos/PII no motivo opcional (<= 280 caracteres) e jamais injeta o feedback no texto
  dos turnos, contexto ou prompts.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from .conversation import ConversationRole
from .secret_scanner import mask_secrets

FILE_NAME = "response-feedback.json"
VERSION = 1
MAX_ENTRIES = 500
MAX_FILE_BYTES = 512 * 1024
MAX_REASON_CHARS = 280
VERDICTS = ("up", "down")


class FeedbackError(ValueError):
    """Erro seguro de validação ou leitura do registro local de feedback."""


class ResponseFeedbackStore:
    """Persistência atômica e isolada por projeto para avaliações 👍/👎."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            raise FeedbackError("Workspace de feedback deve usar caminho absoluto.")
        self.path = self.workspace / FILE_NAME
        self._lock = Lock()

    def _read_entries(self) -> list[dict[str, str]]:
        if self.workspace.is_symlink() or self.path.is_symlink():
            raise FeedbackError("Link simbólico recusado para registro de feedback.")
        if not self.path.exists():
            return []
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise FeedbackError("Arquivo de feedback excede limite permitido.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            if isinstance(exc, FeedbackError):
                raise
            raise FeedbackError("Arquivo de feedback inválido; original preservado.") from None
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("items"), list)
        ):
            raise FeedbackError("Formato de feedback incompatível; original preservado.")
        entries: list[dict[str, str]] = []
        for item in raw["items"][-MAX_ENTRIES:]:
            if not isinstance(item, dict):
                raise FeedbackError("Entrada de feedback inválida; original preservado.")
            mid = item.get("message_id")
            verdict = item.get("verdict")
            reason = item.get("reason", "")
            updated_at = item.get("updated_at")
            if (
                not isinstance(mid, str)
                or not 1 <= len(mid) <= 100
                or verdict not in VERDICTS
                or not isinstance(reason, str)
                or len(reason) > MAX_REASON_CHARS
                or not isinstance(updated_at, str)
            ):
                raise FeedbackError("Dados de feedback inválidos; original preservado.")
            entries.append(
                {
                    "message_id": mid,
                    "verdict": verdict,
                    "reason": reason,
                    "updated_at": updated_at,
                }
            )
        return entries

    def _write_entries(self, entries: list[dict[str, str]]) -> None:
        if self.workspace.is_symlink() or self.path.is_symlink():
            raise FeedbackError("Link simbólico recusado ao gravar feedback.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"version": VERSION, "items": entries[-MAX_ENTRIES:]},
            separators=(",", ":"),
            sort_keys=True,
        )
        temporary = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        if temporary.is_symlink():
            raise FeedbackError("Arquivo temporário inválido.")
        created = False
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created = True
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            created = False
        finally:
            if created:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _clean_reason(reason: object) -> str:
        if reason is None:
            return ""
        if not isinstance(reason, str):
            raise FeedbackError("Motivo deve ser texto curto de até 280 caracteres.")
        normalized = re.sub(r"\s+", " ", reason).strip()
        if len(normalized) > MAX_REASON_CHARS or any(ord(ch) < 32 for ch in normalized):
            raise FeedbackError("Motivo deve ter até 280 caracteres sem caracteres de controle.")
        if not normalized:
            return ""
        masked, _ = mask_secrets(normalized, include_pii=True)
        return masked[:MAX_REASON_CHARS]

    @staticmethod
    def _summarize(workspace_name: str, entries: list[dict[str, str]]) -> dict[str, object]:
        up = sum(1 for item in entries if item["verdict"] == "up")
        down = sum(1 for item in entries if item["verdict"] == "down")
        by_message = {
            item["message_id"]: {
                "verdict": item["verdict"],
                "reason": item["reason"],
                "updated_at": item["updated_at"],
            }
            for item in entries
        }
        return {
            "version": VERSION,
            "project_id": workspace_name,
            "total": len(entries),
            "up": up,
            "down": down,
            "by_message": by_message,
            "items": list(reversed(entries)),
        }

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return self._summarize(self.workspace.name, self._read_entries())

    def record(
        self,
        runtime,
        *,
        message_id: object,
        verdict: object,
        reason: object = "",
    ) -> dict[str, object]:
        if not isinstance(message_id, str) or not 1 <= len(message_id) <= 100:
            raise FeedbackError("Identificador de mensagem inválido.")
        if verdict not in VERDICTS:
            raise FeedbackError("Veredito deve ser 'up' ou 'down'.")
        message = runtime.get_message(message_id)
        if message is None or message.role is not ConversationRole.ASSISTANT:
            raise FeedbackError("Mensagem do assistente não encontrada neste projeto.")
        cleaned_reason = self._clean_reason(reason)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            entries = [item for item in self._read_entries() if item["message_id"] != message_id]
            entries.append(
                {
                    "message_id": message_id,
                    "verdict": str(verdict),
                    "reason": cleaned_reason,
                    "updated_at": now,
                }
            )
            entries = entries[-MAX_ENTRIES:]
            self._write_entries(entries)
            return self._summarize(self.workspace.name, entries)
