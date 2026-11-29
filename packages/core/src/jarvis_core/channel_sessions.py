"""Sessões de conversa entre canais com isolamento estrito por perfil (Fase 22.6)."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock

from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

FILE_NAME = "channel-sessions.json"
VERSION = 1
MAX_FILE_BYTES = 524_288
MAX_SESSIONS = 50
MAX_MESSAGES = 100
MAX_CONTEXTS = 20
ALLOWED_CHANNELS = frozenset(
    {
        "desktop",
        "telegram",
        "webchat",
        "webhook",
        "whatsapp",
        "discord",
        "slack",
        "signal",
        "matrix",
        "teams",
    }
)
ALLOWED_ROLES = frozenset({"user", "assistant"})
PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class ChannelSessionError(ValueError):
    """Erro de validação, isolamento de perfil ou persistência nas sessões."""


def _validate_profile_id(profile_id: object) -> str:
    if not isinstance(profile_id, str) or not PROFILE_ID_RE.fullmatch(profile_id.strip()):
        raise ChannelSessionError("profile_id inválido.")
    return profile_id.strip()


def _validate_channel(channel: object) -> str:
    if not isinstance(channel, str) or channel not in ALLOWED_CHANNELS:
        raise ChannelSessionError(f"Canal não permitido: {channel!r}")
    return channel


class ChannelSessionStore:
    """Mantém sessões compartilhadas entre canais sem vazamento entre perfis."""

    def __init__(self, data_dir: Path, *, clock=time.time) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise ChannelSessionError("Pasta das sessões entre canais deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._clock = clock
        self._lock = RLock()

    def _empty_state(self) -> dict:
        return {"version": VERSION, "sessions": []}

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise ChannelSessionError("Arquivo de sessões entre canais inválido.")
        if not self.path.exists():
            return self._empty_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise ChannelSessionError("Arquivo de sessões entre canais excede 512 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ChannelSessionError("Arquivo de sessões entre canais ilegível.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("sessions"), list)
        ):
            raise ChannelSessionError("Formato de sessões entre canais inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise ChannelSessionError("Estado de sessões entre canais excede 512 KiB.")
        if self.path.is_symlink():
            raise ChannelSessionError("Arquivo de sessões entre canais inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            with open(tmp, "x", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _find_for_profile(self, state: dict, session_id: object, profile_id: str) -> dict:
        if not isinstance(session_id, str) or not session_id:
            raise ChannelSessionError("session_id inválido.")
        found = next((s for s in state["sessions"] if s.get("id") == session_id), None)
        if found is None or found.get("profile_id") != profile_id:
            raise ChannelSessionError("Sessão não encontrada neste perfil.")
        return found

    def create_session(
        self,
        profile_id: str,
        channel: str,
        *,
        external_thread_id: str = "",
        title: str = "",
    ) -> dict:
        clean_pid = _validate_profile_id(profile_id)
        clean_channel = _validate_channel(channel)
        clean_thread = str(external_thread_id or "").strip()[:120]
        clean_title = str(title or "").strip()[:160] or "Conversa entre canais"
        now = float(self._clock())
        thread_map = {clean_channel: clean_thread or "default"}
        session = {
            "id": secrets.token_hex(12),
            "profile_id": clean_pid,
            "title": clean_title,
            "channels": thread_map,
            "messages": [],
            "reviewed_contexts": [],
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            state = self._read()
            if len(state["sessions"]) >= MAX_SESSIONS:
                raise ChannelSessionError(f"Limite de {MAX_SESSIONS} sessões atingido.")
            state["sessions"].append(session)
            self._write(state)
        return deepcopy(session)

    def link_channel(
        self,
        session_id: str,
        profile_id: str,
        channel: str,
        external_thread_id: str,
    ) -> dict:
        clean_pid = _validate_profile_id(profile_id)
        clean_channel = _validate_channel(channel)
        clean_thread = str(external_thread_id or "").strip()[:120]
        if not clean_thread:
            raise ChannelSessionError("Informe external_thread_id válido para vincular canal.")
        with self._lock:
            state = self._read()
            session = self._find_for_profile(state, session_id, clean_pid)
            session["channels"][clean_channel] = clean_thread
            session["updated_at"] = float(self._clock())
            self._write(state)
            return deepcopy(session)

    def append_message(
        self,
        session_id: str,
        profile_id: str,
        channel: str,
        role: str,
        content: str,
    ) -> dict:
        clean_pid = _validate_profile_id(profile_id)
        clean_channel = _validate_channel(channel)
        if role not in ALLOWED_ROLES:
            raise ChannelSessionError("Papel de mensagem inválido (use user ou assistant).")
        if not isinstance(content, str) or not content.strip() or len(content) > 4000:
            raise ChannelSessionError("Conteúdo deve ter entre 1 e 4000 caracteres.")
        masked, _ = mask_secrets(content.strip(), include_pii=False)
        untrusted = clean_channel != "desktop" and role == "user"
        inj = (
            inspect_untrusted_text(masked, source=f"channel:{clean_channel}")
            if untrusted
            else {"suspicious": False}
        )
        msg = {
            "id": secrets.token_hex(8),
            "channel": clean_channel,
            "role": role,
            "content": masked,
            "untrusted_content": untrusted,
            "injection_suspicious": bool(inj["suspicious"]),
            "at": float(self._clock()),
        }
        with self._lock:
            state = self._read()
            session = self._find_for_profile(state, session_id, clean_pid)
            session["messages"].append(msg)
            if len(session["messages"]) > MAX_MESSAGES:
                session["messages"] = session["messages"][-MAX_MESSAGES:]
            session["updated_at"] = msg["at"]
            self._write(state)
            return deepcopy(msg)

    def attach_reviewed_context(
        self, session_id: str, profile_id: str, context_text: str
    ) -> dict:
        clean_pid = _validate_profile_id(profile_id)
        if (
            not isinstance(context_text, str)
            or not context_text.strip()
            or len(context_text) > 4000
        ):
            raise ChannelSessionError("Contexto revisado inválido.")
        masked, _ = mask_secrets(context_text.strip(), include_pii=False)
        inj = inspect_untrusted_text(masked, source="reviewed_context")
        ctx = {
            "id": secrets.token_hex(8),
            "text": masked,
            "injection_suspicious": bool(inj["suspicious"]),
            "at": float(self._clock()),
        }
        with self._lock:
            state = self._read()
            session = self._find_for_profile(state, session_id, clean_pid)
            session["reviewed_contexts"].append(ctx)
            if len(session["reviewed_contexts"]) > MAX_CONTEXTS:
                session["reviewed_contexts"] = session["reviewed_contexts"][-MAX_CONTEXTS:]
            session["updated_at"] = ctx["at"]
            self._write(state)
            return deepcopy(ctx)

    def get_session(self, session_id: str, profile_id: str) -> dict:
        clean_pid = _validate_profile_id(profile_id)
        with self._lock:
            state = self._read()
            return deepcopy(self._find_for_profile(state, session_id, clean_pid))

    def list_sessions(self, profile_id: str) -> list[dict]:
        clean_pid = _validate_profile_id(profile_id)
        with self._lock:
            state = self._read()
            return [
                deepcopy(item)
                for item in state["sessions"]
                if item.get("profile_id") == clean_pid
            ]

    def resolve_by_channel(
        self, profile_id: str, channel: str, external_thread_id: str
    ) -> dict | None:
        clean_pid = _validate_profile_id(profile_id)
        clean_channel = _validate_channel(channel)
        clean_thread = str(external_thread_id or "").strip()
        if not clean_thread:
            return None
        with self._lock:
            state = self._read()
            for item in state["sessions"]:
                if (
                    item.get("profile_id") == clean_pid
                    and item.get("channels", {}).get(clean_channel) == clean_thread
                ):
                    return deepcopy(item)
        return None
