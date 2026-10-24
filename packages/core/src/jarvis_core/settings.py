"""Configuração validada uma vez, antes de qualquer capability ser composta."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse


class SettingsError(ValueError):
    """A configuração não atende ao contrato mínimo do runtime."""


def _flag(value: str, *, name: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes"}:
        return True
    if normalized in {"0", "false", "no"}:
        return False
    raise SettingsError(f"{name} deve ser true/false.")


@dataclass(frozen=True, slots=True)
class Settings:
    """Valores seguros do processo; segredos não ficam neste objeto."""

    data_dir: Path
    local_api_url: str
    allow_network: bool
    local_ai_enabled: bool
    ollama_url: str
    ollama_model: str

    @classmethod
    def from_environ(cls, environ: Mapping[str, str], *, home: Path) -> "Settings":
        raw_data_dir = environ.get("JARVIS_DATA_DIR", "").strip()
        data_dir = Path(raw_data_dir).expanduser() if raw_data_dir else home / ".jarvis3"
        if not data_dir.is_absolute():
            raise SettingsError("JARVIS_DATA_DIR deve ser um caminho absoluto.")

        local_api_url = environ.get("JARVIS_LOCAL_API_URL", "http://127.0.0.1:8765").strip()
        parsed = urlparse(local_api_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise SettingsError("JARVIS_LOCAL_API_URL deve apontar apenas para loopback HTTP.")

        allow_network = _flag(environ.get("JARVIS_ALLOW_NETWORK", "false"), name="JARVIS_ALLOW_NETWORK")
        local_ai_enabled = _flag(environ.get("JARVIS_LOCAL_AI_ENABLED", "false"), name="JARVIS_LOCAL_AI_ENABLED")
        ollama_url = environ.get("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434").strip().rstrip("/")
        ollama = urlparse(ollama_url)
        if ollama.scheme != "http" or ollama.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise SettingsError("JARVIS_OLLAMA_URL deve apontar apenas para loopback HTTP.")
        ollama_model = environ.get("JARVIS_OLLAMA_MODEL", "qwen2.5:3b").strip()
        if not ollama_model or len(ollama_model) > 120:
            raise SettingsError("JARVIS_OLLAMA_MODEL inválido.")
        return cls(
            data_dir=data_dir,
            local_api_url=local_api_url,
            allow_network=allow_network,
            local_ai_enabled=local_ai_enabled,
            ollama_url=ollama_url,
            ollama_model=ollama_model,
        )
