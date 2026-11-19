"""Reviewed local commit inside a developer copy: what is collected, refused and verified.

Only text changes the user can read in full are committed. Nothing here pushes or touches a
remote. Paths, file contents and the commit message are untrusted data.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import developer_edit as edit

AUTHOR_NAME = "Jarvis (modo Desenvolvedor)"
AUTHOR_EMAIL = "jarvis-dev@localhost.invalid"
MAX_FILES = 50
MAX_FILE_BYTES = 1_000_000
MAX_MESSAGE = 2_000
MAX_SUBJECT = 100
SECRETISH = re.compile(
    r"(^|/)(\.env[^/]*|id_rsa[^/]*|id_ed25519[^/]*|id_ecdsa[^/]*|[^/]*\.(pem|key|pfx|p12|kdbx|jks)|"
    r"credentials[^/]*|\.npmrc|\.netrc|\.pypirc)$",
    re.IGNORECASE,
)
ALLOWED_STATUS = {"M": "modificado", "D": "removido", "A": "novo"}


class CommitError(ValueError):
    """User-facing, safe message."""


def clean_message(value) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise CommitError("A mensagem do commit é inválida.")
    text = value.replace("\r\n", "\n").strip()
    if not text or len(text) > MAX_MESSAGE:
        raise CommitError("A mensagem deve ter de 1 a 2.000 caracteres.")
    if any(ord(c) < 32 and c not in "\n\t" for c in text):
        raise CommitError("A mensagem não pode ter caracteres de controle.")
    first = text.split("\n", 1)[0]
    if not first.strip() or len(first) > MAX_SUBJECT:
        raise CommitError("A primeira linha deve ter de 1 a 100 caracteres.")
    return text


def _check_path(worktree: Path, relative: str, *, removed: bool) -> None:
    if (
        not 1 <= len(relative) <= 300
        or relative.startswith('"')
        or any(ord(c) < 32 for c in relative)
        or relative.endswith("/")
    ):
        raise CommitError("Há um arquivo com nome incomum; remova-o ou renomeie antes de commitar.")
    parts = relative.split("/")
    if any(part in {"", ".", ".."} or part.casefold() == ".git" for part in parts):
        raise CommitError(f"Caminho recusado: {relative}")
    if SECRETISH.search(relative):
        raise CommitError(f"{relative} parece conter segredos e não será commitado.")
    if removed:
        return
    current = worktree
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise CommitError(f"{relative}: links simbólicos não são commitados.")
    if not current.is_file():
        raise CommitError(f"{relative} não é um arquivo comum.")
    size = current.stat().st_size
    if size > MAX_FILE_BYTES:
        raise CommitError(f"{relative} excede 1 MB.")
    data = current.read_bytes()
    if b"\0" in data[:8192]:
        raise CommitError(f"{relative} parece binário; só texto é commitado.")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise CommitError(f"{relative} não é UTF-8.") from None


def collect(git, worktree: Path) -> dict:
    """Everything that `git add -A` would stage, validated and rendered as one diff."""
    raw = git.run(worktree, "diff", "HEAD", "--no-renames", "--name-status", "-z")
    fields = [item for item in raw.split("\0") if item]
    if len(fields) % 2:
        raise CommitError("Não foi possível interpretar as alterações da cópia.")
    entries = []
    for status, path in zip(fields[::2], fields[1::2], strict=False):
        if status not in ALLOWED_STATUS:
            raise CommitError(f"Alteração não suportada em {path} (tipo {status}).")
        entries.append((status, path))
    untracked = [name for name in git.run(worktree, "ls-files", "-o", "--exclude-standard").split("\n") if name]
    entries.extend(("A", name) for name in untracked)
    if not entries:
        raise CommitError("A cópia não tem alterações para commitar.")
    if len(entries) > MAX_FILES:
        raise CommitError("Mais de 50 arquivos alterados; reduza antes de commitar.")
    seen = set()
    for status, path in entries:
        if path in seen:
            raise CommitError(f"Arquivo repetido na lista: {path}")
        seen.add(path)
        _check_path(worktree, path, removed=status == "D")
    diff = git.run(worktree, "diff", "HEAD", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color")
    if "Binary files" in diff or "GIT binary patch" in diff:
        raise CommitError("Há alteração binária; só texto é commitado.")
    for name in untracked:
        text, _ = edit.read_text_any(worktree, name)
        diff += ("\n" if diff else "") + edit.unified(name, "", text).replace("--- a/" + name, "--- /dev/null", 1)
    if len(diff) > edit.MAX_DIFF:
        raise CommitError("O diff é grande demais para revisar; divida em commits menores.")
    entries.sort(key=lambda item: item[1])
    return {
        "entries": [[status, path] for status, path in entries],
        "diff": diff,
        "files": [{"path": path, "status": ALLOWED_STATUS[status]} for status, path in entries],
    }
