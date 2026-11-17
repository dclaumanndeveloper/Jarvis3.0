"""Exporta um perfil para um ZIP externo: um backup por projeto, sem segredos.

Cada projeto usa o serviço de backup existente (lista fixa de arquivos, sem links
simbólicos). O ZIP externo só acrescenta ``profile.json``. Não inclui credenciais do
cofre do sistema, o catálogo de perfis, modelos, logs nem o ``.env``. O arquivo contém
dados pessoais **sem criptografia**. Nunca sobrescreve e nunca grava dentro das pastas
de dados. Roda em subprocesso com prazo próprio; só lê o perfil.
"""

import json
import os
import re
import sys
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer

from .backups import BackupError, LocalBackupService

MAX_PROJECTS = 100
FORMAT = "jarvis3-profile-export"


class ExportError(ValueError):
    """Mensagem segura para o usuário; nunca carrega caminhos nem conteúdo."""


def _slug(name):
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")[:30].strip("-")
    return slug or "perfil"


def _projects(root):
    path = root / "projects.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
            raise ValueError
        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload["projects"]
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_PROJECTS:
            raise ValueError
        projects = []
        for item in items:
            identifier, name = item["id"], item["name"]
            if not isinstance(identifier, str) or not identifier.isidentifier() or len(identifier) > 64:
                raise ValueError
            if not isinstance(name, str) or not name.strip() or len(name) > 80:
                raise ValueError
            projects.append({"id": identifier, "name": name})
        if len({project["id"] for project in projects}) != len(projects):
            raise ValueError
        return projects
    except (OSError, KeyError, TypeError, ValueError):
        raise ExportError("Este perfil não tem projetos válidos para exportar.") from None


def _inside(path, parent):
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def export_profile(root, folder, *, profile_id, profile_name, forbidden, now=None):
    root, folder = Path(root), Path(folder)
    forbidden = [Path(item) for item in forbidden]
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise ExportError("Pasta do perfil indisponível.")
    if not isinstance(profile_name, str) or not 1 <= len(profile_name) <= 80:
        raise ExportError("Nome de perfil inválido.")
    if not isinstance(profile_id, str) or not re.fullmatch(r"main|[0-9a-f]{16}", profile_id):
        raise ExportError("Identificador de perfil inválido.")
    if not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
        raise ExportError("Informe uma pasta de destino existente, com caminho absoluto.")
    if any(_inside(folder, item) or _inside(item, folder) for item in [root, *forbidden]):
        raise ExportError("Escolha uma pasta fora das pastas de dados do Jarvis.")
    projects = _projects(root)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    destination = folder / f"jarvis-perfil-{_slug(profile_name)}-{stamp}.zip"
    partial = destination.with_name(destination.name + ".partial")
    if destination.exists() or partial.exists():
        raise ExportError("Já existe um arquivo com esse nome; nada foi sobrescrito.")
    included, skipped = [], []
    try:
        with TemporaryDirectory() as scratch:
            for project in projects:
                workspace = root / "projects" / project["id"]
                if workspace.is_symlink() or not workspace.is_dir():
                    skipped.append(project["id"])
                    continue
                inner = Path(scratch) / f"{project['id']}.zip"
                LocalBackupService(workspace).create(inner)
                included.append((project, inner))
            if not included:
                raise ExportError("Nenhum projeto com dados pôde ser exportado.")
            manifest = {
                "format": FORMAT,
                "version": 1,
                "id": profile_id,
                "name": profile_name,
                "exported_at": (now or datetime.now(timezone.utc)).isoformat(),
                "projects": [
                    {"id": project["id"], "name": project["name"], "file": f"projects/{project['id']}.zip"}
                    for project, _ in included
                ],
                "skipped_projects": skipped,
                "notice": "Dados pessoais sem criptografia. Não inclui credenciais do cofre.",
            }
            with zipfile.ZipFile(partial, "x", zipfile.ZIP_STORED) as archive:
                archive.writestr("profile.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                for project, inner in included:
                    archive.write(inner, f"projects/{project['id']}.zip")
        os.replace(partial, destination)
    except ExportError:
        partial.unlink(missing_ok=True)
        raise
    except (BackupError, OSError, zipfile.BadZipFile):
        partial.unlink(missing_ok=True)
        raise ExportError("A exportação falhou; nenhum arquivo parcial foi mantido.") from None
    return {
        "file": destination.name,
        "projects": len(included),
        "skipped": len(skipped),
        "bytes": destination.stat().st_size,
    }


def main():
    watchdog = Timer(110, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ExportError("Pedido excede o limite.")
        request = json.loads(raw)
        if not isinstance(request, dict) or set(request) != {"root", "folder", "id", "name", "forbidden"}:
            raise ExportError("Pedido inválido.")
        if not isinstance(request["forbidden"], list) or len(request["forbidden"]) > 8:
            raise ExportError("Pedido inválido.")
        result = export_profile(
            request["root"],
            request["folder"],
            profile_id=request["id"],
            profile_name=request["name"],
            forbidden=request["forbidden"],
        )
        output = {"ok": True, **result}
    except ExportError as error:
        output = {"ok": False, "error": str(error)}
    except Exception:
        output = {"ok": False, "error": "A exportação falhou; nenhum arquivo parcial foi mantido."}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
