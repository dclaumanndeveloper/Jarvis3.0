"""Ferramentas de interpretador Python, geração de imagem e voz para agentes (Fase 24.7-24.9).

- Interpretador Python (24.7): valida sintaxe via ``ast.parse`` e delega exclusivamente ao
  ``CodeActSandbox`` (Windows Sandbox sem rede, ``<Networking>Disable</Networking>``), com
  prévia e confirmação de uso único ligada ao ``project_id``.
- Geração de imagem (24.8): aceita provedor ``local`` (somente loopback) ou ``cloud`` (HTTPS
  público validado contra SSRF), mascara segredos no prompt e exige confirmação única.
- Voz como ferramenta (24.9): opt-in explícito por projeto; transcrição local marca saída como
  ``untrusted_content: true``; síntese de fala exige confirmação única e gera ``ExecutionReceipt``.
"""

from __future__ import annotations

import ast
import hashlib
import json
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from threading import Lock
from typing import Any, Callable
from urllib.parse import urlsplit

from . import react_codeact
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, build_pinned_https_opener, validate_public_https_url
from .webchat_webhook import WebchatWebhookError, validate_loopback_host

REVIEW_TTL_SECONDS = 300
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_PROMPT_CHARS = 1500
MAX_SPEAK_CHARS = 2000
MAX_AUDIO_BYTES = 20 * 1024 * 1024
ALLOWED_IMAGE_SIZES = frozenset({"256x256", "512x512", "1024x1024"})
ALLOWED_AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".m4a", ".ogg", ".flac"})


class MediaCodeToolError(ValueError):
    """Erro de validação, sandbox, SSRF, opt-in ou confirmação nas ferramentas de mídia/código."""


def _receipt_dict(receipt: ExecutionReceipt) -> dict[str, Any]:
    return {
        "id": receipt.id,
        "state": str(receipt.state),
        "message": receipt.message,
        "evidence": dict(receipt.evidence),
    }


def _validate_image_endpoint(provider: str, endpoint: str) -> tuple[str, str]:
    prov = str(provider or "").strip().lower()
    if prov not in {"local", "cloud"}:
        raise MediaCodeToolError("Provedor de imagem inválido; use 'local' ou 'cloud'.")
    raw_url = str(endpoint or "").strip()
    if not raw_url:
        raise MediaCodeToolError("Endpoint do gerador de imagem é obrigatório.")
    if prov == "local":
        parsed = urlsplit(raw_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise MediaCodeToolError("Endpoint local de imagem deve usar http:// ou https://.")
        try:
            validate_loopback_host(parsed.hostname)
        except WebchatWebhookError as exc:
            raise MediaCodeToolError(f"Endpoint local fora de loopback: {exc}") from exc
        return prov, raw_url
    try:
        safe_url = validate_public_https_url(raw_url)
    except SSRFError as exc:
        raise MediaCodeToolError(f"Endpoint de nuvem bloqueado pela guarda SSRF: {exc}") from exc
    return prov, safe_url


def _default_image_runner(provider: str, endpoint: str, prompt: str, size: str) -> bytes:
    payload = json.dumps({"prompt": prompt, "size": size}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "Jarvis-Core/3.0"},
        method="POST",
    )
    try:
        if provider == "cloud":
            opener = build_pinned_https_opener()
            with opener.open(req, timeout=20.0) as resp:
                data = resp.read(MAX_IMAGE_BYTES + 1)
        else:
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                data = resp.read(MAX_IMAGE_BYTES + 1)
    except (urllib.error.URLError, SSRFError, TimeoutError, OSError) as exc:
        raise MediaCodeToolError(f"Falha ao gerar imagem: {exc}") from exc
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise MediaCodeToolError("Imagem retornada vazia ou acima de 4 MiB.")
    return data


def _default_stt_runner(audio_file: Path, language: str) -> str:
    whisper = shutil.which("whisper") or shutil.which("whisper-cli")
    if whisper is None:
        raise MediaCodeToolError(
            "Motor local de transcrição (whisper) não encontrado no PATH."
        )
    try:
        proc = subprocess.run(
            [whisper, str(audio_file), "--language", language],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaCodeToolError("Transcrição de áudio excedeu o tempo limite.") from exc
    if proc.returncode != 0:
        raise MediaCodeToolError("Falha ao transcrever áudio localmente.")
    return proc.stdout.strip()


def _default_tts_runner(text: str, output_wav: Path, voice: str) -> Path:
    piper = shutil.which("piper")
    if piper is None:
        raise MediaCodeToolError("Sintetizador local Piper não encontrado no PATH.")
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [piper, "--model", voice, "--output_file", str(output_wav)],
            input=text,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaCodeToolError("Síntese de voz excedeu o tempo limite.") from exc
    if proc.returncode != 0 or not output_wav.is_file():
        raise MediaCodeToolError("Falha ao sintetizar áudio com Piper.")
    return output_wav


class MediaCodeToolsService:
    """Orquestra interpretador CodeAct, geração de imagem e voz revisada por projeto."""

    def __init__(
        self,
        data_dir: Path,
        *,
        sandbox_runner: Callable[[str, str, int], str] | None = None,
        image_runner: Callable[[str, str, str, str], bytes] | None = None,
        stt_runner: Callable[[Path, str], str] | None = None,
        tts_runner: Callable[[str, Path, str], Path] | None = None,
    ) -> None:
        self._data_dir = Path(data_dir).resolve()
        self._sandbox = react_codeact.CodeActSandbox(
            self._data_dir,
            sandbox_runner=sandbox_runner,
        )
        self._image_runner = image_runner or _default_image_runner
        self._stt_runner = stt_runner or _default_stt_runner
        self._tts_runner = tts_runner or _default_tts_runner
        self._lock = Lock()
        self._code_pending: dict[str, dict[str, Any]] = {}
        self._image_pending: dict[str, dict[str, Any]] = {}
        self._speak_pending: dict[str, dict[str, Any]] = {}
        self._voice_opt_in: dict[str, bool] = {}

    def reset_pending(self, project_id: str | None = None) -> None:
        with self._lock:
            for store in (self._code_pending, self._image_pending, self._speak_pending):
                if project_id is None:
                    store.clear()
                else:
                    for key in [k for k, v in store.items() if v.get("project_id") == project_id]:
                        store.pop(key, None)

    def _prune_expired(self, store: dict[str, dict[str, Any]]) -> None:
        now = time.monotonic()
        for key in [k for k, v in store.items() if v.get("expires_at", 0.0) <= now]:
            store.pop(key, None)

    # --- 24.7 Interpretador de código Python no Windows Sandbox ---

    def prepare_code_exec(
        self,
        project_id: str,
        *,
        code: str,
        purpose: str = "",
        timeout_seconds: int = 60,
    ) -> dict[str, Any]:
        if not project_id:
            raise MediaCodeToolError("project_id é obrigatório.")
        try:
            ast.parse(code)
        except (SyntaxError, ValueError, TypeError) as exc:
            raise MediaCodeToolError(f"Código Python inválido: {exc}") from exc

        try:
            prep = self._sandbox.prepare_code(
                code,
                purpose=purpose,
                timeout_seconds=timeout_seconds,
            )
        except react_codeact.ReactCodeActError as exc:
            raise MediaCodeToolError(str(exc)) from exc

        token = secrets.token_urlsafe(24)
        with self._lock:
            self._prune_expired(self._code_pending)
            self._code_pending[token] = {
                "project_id": project_id,
                "request_id": prep["request_id"],
                "payload_hash": prep["payload_hash"],
                "expires_at": time.monotonic() + REVIEW_TTL_SECONDS,
            }
        return {
            "confirmation_token": token,
            "project_id": project_id,
            "payload_hash": prep["payload_hash"],
            "requires_confirmation": True,
            "preview": prep["preview"],
        }

    def confirm_code_exec(self, project_id: str, confirmation_token: str) -> dict[str, Any]:
        if not confirmation_token:
            raise MediaCodeToolError("confirmation_token é obrigatório.")
        with self._lock:
            entry = self._code_pending.pop(confirmation_token, None)
        if entry is None:
            raise MediaCodeToolError("Execução de código não encontrada ou já confirmada.")
        if entry["expires_at"] <= time.monotonic():
            raise MediaCodeToolError("Solicitação de execução expirada.")
        if entry["project_id"] != project_id:
            raise MediaCodeToolError("Token de execução pertence a outro projeto.")

        try:
            result = self._sandbox.confirm_run(entry["request_id"], entry["payload_hash"])
        except react_codeact.ReactCodeActError as exc:
            raise MediaCodeToolError(str(exc)) from exc

        masked_out, _ = mask_secrets(str(result.get("output") or ""))
        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message="Código Python executado em Windows Sandbox isolado.",
            evidence={
                "state_verified": True,
                "capability": "code_interpreter",
                "sandbox_only": True,
                "payload_hash": entry["payload_hash"],
            },
        )
        return {
            "executed_in_sandbox": bool(result.get("executed_in_sandbox", True)),
            "output": masked_out,
            "wsb_xml_preview": result.get("wsb_xml_preview", ""),
            "receipt": _receipt_dict(receipt),
        }

    # --- 24.8 Geração de imagem ---

    def prepare_image_generation(
        self,
        project_id: str,
        *,
        prompt: str,
        provider: str = "local",
        endpoint: str = "",
        size: str = "512x512",
    ) -> dict[str, Any]:
        if not project_id:
            raise MediaCodeToolError("project_id é obrigatório.")
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt or len(clean_prompt) > MAX_PROMPT_CHARS:
            raise MediaCodeToolError(f"Prompt deve ter entre 1 e {MAX_PROMPT_CHARS} caracteres.")
        if size not in ALLOWED_IMAGE_SIZES:
            raise MediaCodeToolError(
                "Tamanho inválido; use 256x256, 512x512 ou 1024x1024."
            )
        prov, clean_endpoint = _validate_image_endpoint(provider, endpoint)
        masked_prompt, secret_hits = mask_secrets(clean_prompt)
        inj = inspect_untrusted_text(clean_prompt, source="image_prompt")

        token = secrets.token_urlsafe(24)
        with self._lock:
            self._prune_expired(self._image_pending)
            self._image_pending[token] = {
                "project_id": project_id,
                "provider": prov,
                "endpoint": clean_endpoint,
                "prompt": masked_prompt,
                "size": size,
                "expires_at": time.monotonic() + REVIEW_TTL_SECONDS,
            }
        return {
            "confirmation_token": token,
            "project_id": project_id,
            "requires_confirmation": True,
            "preview": {
                "provider": prov,
                "endpoint": clean_endpoint,
                "size": size,
                "prompt_preview": masked_prompt,
                "secret_warnings": len(secret_hits),
                "injection_warnings": list(inj["signals"]),
            },
        }

    def confirm_image_generation(self, project_id: str, confirmation_token: str) -> dict[str, Any]:
        if not confirmation_token:
            raise MediaCodeToolError("confirmation_token é obrigatório.")
        with self._lock:
            entry = self._image_pending.pop(confirmation_token, None)
        if entry is None:
            raise MediaCodeToolError("Geração de imagem pendente não encontrada ou já usada.")
        if entry["expires_at"] <= time.monotonic():
            raise MediaCodeToolError("Solicitação de imagem expirada.")
        if entry["project_id"] != project_id:
            raise MediaCodeToolError("Token de imagem pertence a outro projeto.")

        image_bytes = self._image_runner(
            entry["provider"],
            entry["endpoint"],
            entry["prompt"],
            entry["size"],
        )
        if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
            raise MediaCodeToolError("Gerador retornou imagem inválida ou vazia.")
        raw = bytes(image_bytes)
        if len(raw) > MAX_IMAGE_BYTES:
            raise MediaCodeToolError("Imagem gerada excede o limite de 4 MiB.")

        img_sha = hashlib.sha256(raw).hexdigest()
        out_dir = self._data_dir / "generated-images"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"img-{img_sha[:12]}.png"
        out_path.write_bytes(raw)
        rel_out = out_path.relative_to(self._data_dir).as_posix()

        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message=f"Imagem {entry['size']} gerada via provedor '{entry['provider']}'.",
            evidence={
                "state_verified": True,
                "capability": "image_generation",
                "provider": entry["provider"],
                "sha256": img_sha,
                "path": rel_out,
            },
        )
        return {
            "path": rel_out,
            "sha256": img_sha,
            "size_bytes": len(raw),
            "provider": entry["provider"],
            "receipt": _receipt_dict(receipt),
        }

    # --- 24.9 Voz como ferramenta (opt-in explícito por projeto) ---

    def voice_status(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            enabled = bool(self._voice_opt_in.get(project_id, False))
        return {"project_id": project_id, "enabled": enabled}

    def set_voice_tools_opt_in(self, project_id: str, enabled: bool) -> dict[str, Any]:
        if not project_id:
            raise MediaCodeToolError("project_id é obrigatório.")
        with self._lock:
            self._voice_opt_in[project_id] = bool(enabled)
        return {"project_id": project_id, "enabled": bool(enabled)}

    def transcribe_audio_tool(
        self,
        project_id: str,
        rel_audio_path: str,
        *,
        language: str = "pt",
    ) -> dict[str, Any]:
        if not self.voice_status(project_id)["enabled"]:
            raise MediaCodeToolError(
                "Ferramenta de voz desativada neste projeto; habilite o opt-in antes."
            )
        clean_rel = str(rel_audio_path or "").strip().replace("\\", "/")
        if not clean_rel or ".." in Path(clean_rel).parts or Path(clean_rel).is_absolute():
            raise MediaCodeToolError("Caminho de áudio fora do workspace é bloqueado.")
        target = self._data_dir / clean_rel
        if target.is_symlink() or not target.resolve().is_relative_to(self._data_dir):
            raise MediaCodeToolError("Caminho de áudio inválido ou symlink.")
        if target.suffix.lower() not in ALLOWED_AUDIO_SUFFIXES or not target.is_file():
            raise MediaCodeToolError("Arquivo de áudio inexistente ou formato não suportado.")
        if target.stat().st_size > MAX_AUDIO_BYTES:
            raise MediaCodeToolError("Arquivo de áudio excede o limite de 20 MiB.")

        raw_text = str(self._stt_runner(target, str(language or "pt")[:12]) or "")
        masked, _ = mask_secrets(raw_text)
        inj = inspect_untrusted_text(raw_text, source="voice_stt")
        return {
            "project_id": project_id,
            "path": Path(clean_rel).as_posix(),
            "text": masked,
            "untrusted_content": True,
            "injection_warnings": list(inj["signals"]),
        }

    def prepare_speak_tool(
        self,
        project_id: str,
        text: str,
        *,
        voice: str = "pt_BR-faber-medium",
    ) -> dict[str, Any]:
        if not self.voice_status(project_id)["enabled"]:
            raise MediaCodeToolError(
                "Ferramenta de voz desativada neste projeto; habilite o opt-in antes."
            )
        clean_text = str(text or "").strip()
        if not clean_text or len(clean_text) > MAX_SPEAK_CHARS:
            raise MediaCodeToolError(f"Texto para fala deve ter entre 1 e {MAX_SPEAK_CHARS} chars.")
        masked, secret_hits = mask_secrets(clean_text)
        clean_voice = str(voice or "pt_BR-faber-medium").strip()[:80]
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._prune_expired(self._speak_pending)
            self._speak_pending[token] = {
                "project_id": project_id,
                "text": masked,
                "voice": clean_voice,
                "expires_at": time.monotonic() + REVIEW_TTL_SECONDS,
            }
        return {
            "confirmation_token": token,
            "project_id": project_id,
            "requires_confirmation": True,
            "preview": {
                "voice": clean_voice,
                "text_preview": masked,
                "secret_warnings": len(secret_hits),
            },
        }

    def confirm_speak_tool(self, project_id: str, confirmation_token: str) -> dict[str, Any]:
        if not confirmation_token:
            raise MediaCodeToolError("confirmation_token é obrigatório.")
        if not self.voice_status(project_id)["enabled"]:
            raise MediaCodeToolError("Ferramenta de voz desativada neste projeto.")
        with self._lock:
            entry = self._speak_pending.pop(confirmation_token, None)
        if entry is None:
            raise MediaCodeToolError("Síntese de fala pendente não encontrada ou já confirmada.")
        if entry["expires_at"] <= time.monotonic():
            raise MediaCodeToolError("Solicitação de fala expirada.")
        if entry["project_id"] != project_id:
            raise MediaCodeToolError("Token de fala pertence a outro projeto.")

        out_dir = self._data_dir / "voice-output"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"tts-{secrets.token_hex(6)}.wav"
        produced = Path(self._tts_runner(entry["text"], out_path, entry["voice"]))
        rel_out = produced.resolve().relative_to(self._data_dir).as_posix()

        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message="Áudio sintetizado localmente via ferramenta de voz.",
            evidence={
                "state_verified": True,
                "capability": "voice_tts_tool",
                "voice": entry["voice"],
                "path": rel_out,
            },
        )
        return {
            "path": rel_out,
            "voice": entry["voice"],
            "receipt": _receipt_dict(receipt),
        }
