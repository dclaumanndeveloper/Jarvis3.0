"""Safety checks for sending one local file to Telegram, shared by the review and the worker.

The user names one file by its full path. Nothing is searched, listed or sent in bulk. The file
must be a regular, non-linked file outside the Jarvis data folder, of a plain document or image
type, not named like a secret and small. The same checks run again in the worker, on the very
bytes that are uploaded, so a file swapped after the review is refused.
"""

import hashlib
import os
import re
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
MAX_PATH = 500
EXTENSIONS = frozenset(
    ".txt .md .csv .pdf .png .jpg .jpeg .gif .webp .docx .xlsx .pptx .odt .ods .zip".split()
)
SECRET_NAME = re.compile(
    r"(^\.env|id_rsa|id_ed25519|\.pem$|\.key$|\.pfx$|\.kdbx$|credential|secret|password|"
    r"senha|token|\.netrc|\.npmrc|\.pypirc|apikey|api[-_]key)",
    re.IGNORECASE,
)


def _inside(child, parent):
    try:
        Path(child).relative_to(parent)
    except ValueError:
        return False
    return True


def _is_link(path):
    """A symlink or, on Windows, a junction; never decided by comparing spellings of the path."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def _has_link_or_dotdot(path):
    # Comparing realpath with the given text is wrong on Windows: 8.3 short names (RUNNER~1)
    # expand to the long name and would refuse every file under them. Check each component.
    if ".." in path.parts:
        return True
    return any(_is_link(part) for part in (path, *path.parents))


def check_path(value, workspace):
    """Return the validated ``Path`` or raise ``ValueError`` in Portuguese; reads nothing."""
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_PATH
        or "\0" in value
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError("Informe o caminho completo de um arquivo.")
    path = Path(value.strip())
    if not path.is_absolute():
        raise ValueError("Use o caminho completo do arquivo, começando pela raiz.")
    if _has_link_or_dotdot(path):
        raise ValueError("O caminho não pode passar por links nem por '..'.")
    if not path.is_file() or path.is_symlink():
        raise ValueError("O caminho precisa ser de um arquivo comum que exista.")
    root = Path(os.path.realpath(workspace))
    if _inside(os.path.realpath(path), root) or _inside(root, os.path.realpath(path)):
        raise ValueError("Arquivos da pasta de dados do Jarvis não são enviados.")
    if path.suffix.lower() not in EXTENSIONS:
        raise ValueError(
            "Tipo de arquivo não permitido. Aceitos: " + ", ".join(sorted(EXTENSIONS)) + "."
        )
    if SECRET_NAME.search(path.name) or any(SECRET_NAME.search(part) for part in path.parts[-3:-1]):
        raise ValueError("O nome parece guardar um segredo; esse arquivo não é enviado.")
    return path


def read_checked(value, workspace):
    """The validated file's bytes and facts, read once; the hash describes exactly those bytes."""
    path = check_path(value, workspace)
    try:
        size = path.stat().st_size
        if size < 1:
            raise ValueError("O arquivo está vazio.")
        if size > MAX_BYTES:
            raise ValueError("Arquivo maior que 5 MB; reduza antes de enviar.")
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    except OSError:
        raise ValueError("Não foi possível ler o arquivo.") from None
    if not 1 <= len(data) <= MAX_BYTES:
        raise ValueError("Arquivo maior que 5 MB; reduza antes de enviar.")
    return data, {
        "path": str(path),
        "name": path.name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
