"""Ferramenta de Git, leitura de arquivos e aplicação de patches por diff (Fase 24.6).

- Confinamento estrito ao diretório raiz do workspace (rejeita ``..``, caminhos absolutos e
  links simbólicos que escapem da raiz).
- Inspeção somente leitura (``git_status``, ``git_diff``, ``git_log``, ``read_file``) com
  mascaramento de segredos e marcação ``untrusted_content: true``.
- Escrita sempre orientada a diff unificado (``prepare_patch`` + ``confirm_patch`` de uso único
  com trava otimista via ``before_sha256``), gerando ``ExecutionReceipt``.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import secrets
import subprocess
import time
from pathlib import Path
from threading import Lock
from typing import Any

from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets

MAX_FILE_BYTES = 64 * 1024
MAX_OUTPUT_LINES = 400
REVIEW_TTL_SECONDS = 300
READONLY_ACTIONS = frozenset({"git_status", "git_diff", "git_log", "read_file"})


class GitPatchToolError(ValueError):
    """Erro de confinamento, inspeção Git, conflito de patch ou confirmação."""


def _validate_root(root: Path) -> Path:
    base = Path(root)
    if base.is_symlink() or not base.is_dir():
        raise GitPatchToolError("Diretório raiz de workspace inválido ou inexistente.")
    return base.resolve()


def _resolve_inside_root(
    root: Path,
    rel_path: str,
    *,
    allow_missing: bool = False,
) -> tuple[Path, str]:
    base = _validate_root(root)
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise GitPatchToolError("Informe um caminho relativo dentro do workspace.")
    clean_rel = rel_path.strip().replace("\\", "/")
    if any(ch in clean_rel for ch in ("\0", "\r", "\n")):
        raise GitPatchToolError("Caminho contém caracteres de controle inválidos.")
    candidate_rel = Path(clean_rel)
    if candidate_rel.is_absolute() or ".." in candidate_rel.parts:
        raise GitPatchToolError("Travessia de caminho ('..' ou absoluto) bloqueada.")
    if candidate_rel.parts and candidate_rel.parts[0] == ".git":
        raise GitPatchToolError("Alteração ou leitura direta de metadados '.git' bloqueada.")

    joined = base / candidate_rel
    if joined.is_symlink():
        raise GitPatchToolError("Links simbólicos não são permitidos no workspace.")
    resolved = joined.resolve()
    if not resolved.is_relative_to(base):
        raise GitPatchToolError("Caminho resolve para fora do diretório raiz do workspace.")
    if not allow_missing and not resolved.is_file():
        raise GitPatchToolError(f"Arquivo não encontrado no workspace: {clean_rel}")
    return resolved, candidate_rel.as_posix()


def inspect_workspace(
    root: str | Path,
    action: str,
    *,
    rel_path: str | None = None,
    max_lines: int = 200,
) -> dict[str, Any]:
    """Inspeciona status/diff/log Git ou lê arquivo confinado em modo somente leitura."""
    act = str(action or "").strip().lower()
    if act not in READONLY_ACTIONS:
        raise GitPatchToolError(
            "Ação inválida; use git_status, git_diff, git_log ou read_file."
        )
    base = _validate_root(Path(root))
    line_cap = max(1, min(int(max_lines), MAX_OUTPUT_LINES))

    if act == "read_file":
        target, rel_posix = _resolve_inside_root(base, str(rel_path or ""), allow_missing=False)
        raw_bytes = target.read_bytes()
        if len(raw_bytes) > MAX_FILE_BYTES:
            raise GitPatchToolError("Arquivo excede o limite de 64 KiB para leitura direta.")
        if b"\0" in raw_bytes:
            raise GitPatchToolError("Arquivo binário não é aceito em read_file.")
        text = raw_bytes.decode("utf-8", errors="replace")
        lines = text.splitlines()[:line_cap]
        snippet = "\n".join(lines)
        masked, _ = mask_secrets(snippet)
        inj = inspect_untrusted_text(snippet, source=f"workspace:{rel_posix}")
        return {
            "action": act,
            "path": rel_posix,
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "lines": len(lines),
            "truncated": len(text.splitlines()) > line_cap,
            "content": masked,
            "untrusted_content": True,
            "injection_warnings": list(inj["signals"]),
        }

    git_args = {
        "git_status": ["git", "status", "--short"],
        "git_diff": ["git", "diff", "--no-color"],
        "git_log": ["git", "log", "-n", str(min(line_cap, 50)), "--oneline"],
    }[act]
    try:
        proc = subprocess.run(
            git_args,
            cwd=str(base),
            capture_output=True,
            text=True,
            env={key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")},
            timeout=10,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitPatchToolError("Executável 'git' não encontrado no ambiente.") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitPatchToolError("Comando git excedeu o tempo limite.") from exc

    if proc.returncode != 0:
        err = mask_secrets(proc.stderr or "Falha ao executar comando git.")[0][:300]
        raise GitPatchToolError(err)

    lines = proc.stdout.splitlines()[:line_cap]
    snippet = "\n".join(lines)
    masked, _ = mask_secrets(snippet)
    inj = inspect_untrusted_text(snippet, source=f"git:{act}")
    return {
        "action": act,
        "lines": len(lines),
        "truncated": len(proc.stdout.splitlines()) > line_cap,
        "content": masked,
        "untrusted_content": True,
        "injection_warnings": list(inj["signals"]),
    }


class GitPatchToolService:
    """Gerencia preparação de diffs e confirmação com trava otimista por projeto."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._pending: dict[str, dict[str, Any]] = {}

    def reset_pending(self, project_id: str | None = None) -> None:
        with self._lock:
            if project_id is None:
                self._pending.clear()
            else:
                for token in [
                    k for k, v in self._pending.items() if v.get("project_id") == project_id
                ]:
                    self._pending.pop(token, None)

    def prepare_patch(
        self,
        project_id: str,
        root: str | Path,
        rel_path: str,
        new_content: str,
        *,
        developer_mode: bool = False,
    ) -> dict[str, Any]:
        """Calcula diff unificado revisável e emite token de confirmação de uso único."""
        if not project_id:
            raise GitPatchToolError("project_id é obrigatório.")
        if not isinstance(new_content, str):
            raise GitPatchToolError("new_content deve ser texto UTF-8.")
        new_bytes = new_content.encode("utf-8")
        if len(new_bytes) > MAX_FILE_BYTES:
            raise GitPatchToolError("Conteúdo proposto excede o limite de 64 KiB.")
        if b"\0" in new_bytes:
            raise GitPatchToolError("Conteúdo proposto contém bytes nulos.")

        target, rel_posix = _resolve_inside_root(Path(root), rel_path, allow_missing=True)
        existed = target.exists()
        if existed:
            if not target.is_file():
                raise GitPatchToolError("Destino existe e não é um arquivo regular.")
            old_bytes = target.read_bytes()
            if b"\0" in old_bytes:
                raise GitPatchToolError("Arquivo destino atual é binário.")
            old_text = old_bytes.decode("utf-8", errors="replace")
            before_sha = hashlib.sha256(old_bytes).hexdigest()
        else:
            old_text = ""
            before_sha = ""

        diff_lines = list(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{rel_posix}",
                tofile=f"b/{rel_posix}",
            )
        )
        raw_diff = "".join(diff_lines)
        diff_sha = hashlib.sha256(raw_diff.encode("utf-8")).hexdigest()
        after_sha = hashlib.sha256(new_bytes).hexdigest()
        masked_diff, secret_hits = mask_secrets(raw_diff)

        token = secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            for key in [k for k, v in self._pending.items() if v["expires_at"] <= now]:
                self._pending.pop(key, None)
            self._pending[token] = {
                "project_id": project_id,
                "root": str(Path(root).resolve()),
                "rel_path": rel_posix,
                "existed": existed,
                "before_sha256": before_sha,
                "diff_sha256": diff_sha,
                "after_sha256": after_sha,
                "new_content": new_content,
                "developer_mode": bool(developer_mode),
                "expires_at": now + REVIEW_TTL_SECONDS,
            }

        return {
            "confirmation_token": token,
            "project_id": project_id,
            "path": rel_posix,
            "existed": existed,
            "before_sha256": before_sha,
            "diff_sha256": diff_sha,
            "after_sha256": after_sha,
            "developer_mode": bool(developer_mode),
            "requires_diff_review": True,
            "requires_confirmation": True,
            "secret_warnings": len(secret_hits),
            "diff_preview": masked_diff[:12_000],
        }

    def confirm_patch(
        self,
        project_id: str,
        confirmation_token: str,
        *,
        expected_diff_sha256: str = "",
    ) -> dict[str, Any]:
        """Aplica o patch revisado após verificar hash atual no disco e posse do projeto."""
        if not confirmation_token:
            raise GitPatchToolError("confirmation_token é obrigatório.")
        with self._lock:
            pending = self._pending.pop(confirmation_token, None)
        if pending is None:
            raise GitPatchToolError("Patch pendente não encontrado ou já utilizado.")
        if pending["expires_at"] <= time.monotonic():
            raise GitPatchToolError("Solicitação de patch expirada.")
        if pending["project_id"] != project_id:
            raise GitPatchToolError("Token de patch pertence a outro projeto.")
        if expected_diff_sha256 and expected_diff_sha256 != pending["diff_sha256"]:
            raise GitPatchToolError("Hash do diff não confere com a prévia aprovada.")

        target, rel_posix = _resolve_inside_root(
            Path(pending["root"]),
            pending["rel_path"],
            allow_missing=not pending["existed"],
        )
        if pending["existed"]:
            current_sha = hashlib.sha256(target.read_bytes()).hexdigest()
            if current_sha != pending["before_sha256"]:
                raise GitPatchToolError(
                    "Conflito de concorrência: arquivo modificado em disco após a prévia do diff."
                )
        elif target.exists():
            raise GitPatchToolError(
                "Conflito de concorrência: arquivo foi criado em disco após a prévia."
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(pending["new_content"], encoding="utf-8")
        tmp.replace(target)

        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message=f"Patch aplicado em '{rel_posix}'.",
            evidence={
                "state_verified": True,
                "capability": "workspace_patch",
                "path": rel_posix,
                "diff_sha256": pending["diff_sha256"],
                "after_sha256": pending["after_sha256"],
            },
        )
        return {
            "path": rel_posix,
            "after_sha256": pending["after_sha256"],
            "receipt": {
                "id": receipt.id,
                "state": str(receipt.state),
                "message": receipt.message,
                "evidence": dict(receipt.evidence),
            },
        }
