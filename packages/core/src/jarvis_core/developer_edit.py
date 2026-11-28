"""Bounded, symlink-safe reading and verified writing of text files in a developer copy.

File contents and model output are untrusted data: nothing here executes them, and a
write only happens through a reviewed diff with hashes checked immediately before it.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
from pathlib import Path

ALLOWED = frozenset({
    ".py", ".pyi", ".md", ".markdown", ".rst", ".toml", ".txt",
    ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx",
    ".json", ".jsonc", ".yaml", ".yml", ".ini", ".cfg", ".conf",
    ".html", ".htm", ".css", ".scss", ".less", ".svg", ".xml",
    ".rs", ".go", ".java", ".kt", ".kts", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".cs", ".rb", ".php", ".swift",
    ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".sql", ".graphql", ".gql", ".proto", ".tf", ".hcl", ".nix", ".lua", ".r", ".csv",
})
ALLOWED_NAMES = frozenset({
    "dockerfile", "makefile", "justfile", "procfile",
    ".gitignore", ".gitattributes", ".editorconfig", ".dockerignore",
    ".prettierignore", ".eslintignore",
    "license", "readme", "changelog",
})
BLOCKED_DIRS = frozenset({".git", ".ssh", ".aws", ".kube"})
SECRETISH = re.compile(
    r"(^|/)(\.env[^/]*|id_rsa[^/]*|id_ed25519[^/]*|id_ecdsa[^/]*|"
    r"[^/]*\.(pem|key|pfx|p12|kdbx|jks)|credentials[^/]*|\.npmrc|\.netrc|\.pypirc)$",
    re.IGNORECASE,
)
MAX_FILES = 5
MAX_FILE = 20_000
MAX_TOTAL = 50_000
MAX_DIFF = 60_000
MAX_INSTRUCTION = 1_000
_DRIVE = re.compile(r"^[A-Za-z]:")


class EditError(ValueError):
    """User-facing, safe message."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_path(value) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 200
        or "\0" in value
        or any(ord(c) < 32 for c in value)
    ):
        raise EditError("Caminho de arquivo inválido.")
    text = value.replace("\\", "/")
    if text.startswith("/") or _DRIVE.match(text):
        raise EditError("Use caminhos relativos à raiz da cópia.")
    parts = text.split("/")
    for part in parts:
        cf = part.casefold()
        if part in {"", ".", ".."} or cf in BLOCKED_DIRS or cf.startswith(".env"):
            raise EditError("Caminho recusado: use apenas arquivos comuns dentro da cópia.")
    joined = "/".join(parts)
    if SECRETISH.search(joined):
        raise EditError("Caminho recusado: arquivos que podem conter segredos não são aceitos.")
    leaf = parts[-1].casefold()
    if Path(leaf).suffix not in ALLOWED and leaf not in ALLOWED_NAMES:
        raise EditError(
            "Tipo de arquivo não suportado para edição "
            "(use apenas arquivos de texto/código permitidos)."
        )
    return joined


def locate(worktree: Path, relative: str) -> Path:
    """Resolve to a regular file with no symlink in any component below the copy root."""
    current = worktree
    for part in relative.split("/"):
        current = current / part
        if current.is_symlink():
            raise EditError("Links simbólicos não são aceitos.")
    if not current.is_file():
        raise EditError(f"Arquivo não encontrado na cópia: {relative}")
    return current


def read_text(worktree: Path, relative: str) -> tuple[str, str]:
    path = locate(worktree, relative)
    try:
        if path.stat().st_size > MAX_FILE:
            raise EditError(f"{relative} excede 20 KB.")
        data = path.read_bytes()
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise EditError(f"{relative} não é UTF-8.") from error
    except OSError as error:
        raise EditError(f"Não foi possível ler {relative}.") from error
    if "\0" in text:
        raise EditError(f"{relative} parece binário.")
    return text, sha(data)


def read_text_any(worktree: Path, relative: str) -> tuple[str, str]:
    """Like read_text, for already validated paths of any extension and up to 1 MB."""
    path = locate(worktree, relative)
    data = path.read_bytes()
    try:
        return data.decode("utf-8"), sha(data)
    except UnicodeDecodeError as error:
        raise EditError(f"{relative} não é UTF-8.") from error


def read_files(worktree: Path, paths) -> list[dict]:
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_FILES:
        raise EditError("Informe de 1 a 5 arquivos.")
    cleaned = [clean_path(item) for item in paths]
    if len({item.casefold() for item in cleaned}) != len(cleaned):
        raise EditError("Arquivos repetidos.")
    files, total = [], 0
    for relative in cleaned:
        text, digest = read_text(worktree, relative)
        total += len(text.encode("utf-8"))
        if total > MAX_TOTAL:
            raise EditError("Os arquivos somam mais de 50 KB.")
        files.append({"path": relative, "text": text, "sha256": digest})
    return files


def match_newlines(before: str, after: str) -> str:
    """Keep CRLF files CRLF, so a diff shows the edit and not a line-ending rewrite."""
    if "\r\n" in before and "\n" not in before.replace("\r\n", ""):
        return after.replace("\r\n", "\n").replace("\n", "\r\n")
    return after


def validate_result(output, sent: list[dict]) -> list[dict]:
    """Keep only changed files among those sent; anything else is refused."""
    items = output.get("files") if isinstance(output, dict) else None
    if not isinstance(items, list) or len(items) > len(sent):
        raise EditError("A proposta do modelo é inválida.")
    originals = {item["path"]: item for item in sent}
    seen, changed, diff_size = set(), [], 0
    for item in items:
        if not isinstance(item, dict) or set(item) != {"path", "content"} or not isinstance(item["content"], str):
            raise EditError("A proposta do modelo é inválida.")
        original = originals.get(item["path"]) if isinstance(item["path"], str) else None
        if original is None or item["path"] in seen:
            raise EditError("O modelo citou um arquivo que não foi enviado.")
        seen.add(item["path"])
        content = match_newlines(original["text"], item["content"])
        if "\0" in content or len(content.encode("utf-8")) > MAX_FILE:
            raise EditError("A proposta excede 20 KB em um arquivo ou é inválida.")
        if content == original["text"]:
            continue
        diff = unified(item["path"], original["text"], content)
        diff_size += len(diff)
        changed.append(
            {"path": item["path"], "before_sha": original["sha256"], "after": content,
             "after_sha": sha(content.encode("utf-8")), "diff": diff}
        )
    if not changed:
        raise EditError("O modelo não propôs nenhuma alteração.")
    if diff_size > MAX_DIFF:
        raise EditError("A proposta é grande demais para revisar; peça uma alteração menor.")
    return changed


def unified(path: str, before: str, after: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True), after.splitlines(keepends=True),
            "a/" + path, "b/" + path,
        )
    )


def write_verified(worktree: Path, relative: str, expected_before: str, text: str, expected_after: str) -> None:
    """Replace one file atomically, only if it still has the reviewed content."""
    path = locate(worktree, relative)
    if sha(path.read_bytes()) != expected_before:
        raise EditError(f"{relative} mudou depois da revisão.")
    temporary = path.with_name("." + path.name + ".jarvis-tmp")
    if temporary.exists() or temporary.is_symlink():
        raise EditError(f"Arquivo temporário já existe para {relative}.")
    try:
        temporary.write_bytes(text.encode("utf-8"))
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    if sha(path.read_bytes()) != expected_after:
        raise EditError(f"{relative} não confere depois da escrita.")
