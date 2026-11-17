"""Apaga do cofre do sistema os segredos de um perfil, antes de a pasta ser removida.

O cofre não lista entradas; por isso os nomes são reconstruídos como o core os cria, a
partir de cada pasta de projeto do perfil: Telegram (um por projeto), chave de cada
perfil de IA listado em ``ai-providers.json`` e os grupos de cada provedor de calendário
(o próprio cofre de calendários sabe listá-los). Cada remoção é conferida de volta. Se o
cofre estiver indisponível ou algo não puder ser listado ou confirmado, **nada além do
que já foi apagado muda e a pasta continua intacta**: o chamador só remove os dados
depois de um resultado ``ok``. É idempotente, então repetir conclui uma limpeza interrompida.
"""

import json
import os
import re
import sys
from pathlib import Path
from threading import Timer

from .ai_worker import service as ai_service
from .calendar_auth import CalendarVault
from .calendar_providers import PROVIDERS
from .telegram_worker import service as telegram_service

MAX_PROJECTS = 200
MAX_AI_FILE = 256 * 1024
ID = re.compile(r"[0-9a-f]{16}")


class PurgeError(ValueError):
    """Mensagem segura para o usuário; nunca carrega caminhos nem valores de segredos."""


class _Vault(CalendarVault):
    """CalendarVault with the backend supplied by the caller (real vault or a test double)."""

    def __init__(self, workspace, backend):
        super().__init__(workspace)
        self._injected = backend

    def backend(self):  # type: ignore[override]
        return self._injected


def _delete(vault, name, user):
    if vault.get_password(name, user) is None:
        return 0
    vault.delete_password(name, user)
    if vault.get_password(name, user) is not None:
        raise PurgeError("A remoção de um segredo no cofre não foi confirmada; nada foi apagado do disco.")
    return 1


def _ai_profiles(workspace):
    path = workspace / "ai-providers.json"
    if path.is_symlink():
        raise PurgeError("Arquivo de perfis de IA inválido; as chaves não puderam ser listadas.")
    if not path.exists():
        return []
    try:
        if not path.is_file() or path.stat().st_size > MAX_AI_FILE:
            raise ValueError
        profiles = json.loads(path.read_text(encoding="utf-8"))["profiles"]
        if not isinstance(profiles, list) or len(profiles) > 8:
            raise ValueError
        found = []
        for item in profiles:
            provider, identifier = item["provider"], item["id"]
            if not isinstance(provider, str) or not isinstance(identifier, str):
                raise ValueError
            found.append({"provider": provider, "id": identifier})
        return found
    except (OSError, ValueError, KeyError, TypeError):
        raise PurgeError("Perfis de IA ilegíveis; as chaves não puderam ser listadas e nada foi apagado.") from None


def _workspaces(root):
    projects = root / "projects"
    if projects.is_symlink():
        raise PurgeError("Pasta de projetos inválida.")
    if not projects.exists():
        return []
    if not projects.is_dir():
        raise PurgeError("Pasta de projetos inválida.")
    found = []
    for entry in sorted(projects.iterdir()):
        if entry.is_symlink():
            raise PurgeError("Projeto com link simbólico; nada foi apagado.")
        if entry.is_dir():
            if not entry.name.isidentifier():
                raise PurgeError("Pasta de projeto com nome inesperado; nada foi apagado.")
            found.append(entry)
    if len(found) > MAX_PROJECTS:
        raise PurgeError("Projetos demais para limpar de uma vez.")
    return found


def purge_secrets(root, *, vault=None):
    root = Path(root)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise PurgeError("Pasta do perfil indisponível.")
    workspaces = _workspaces(root)
    if not workspaces:
        return {"projects": 0, "secrets": 0}  # nothing could hold a secret: no vault needed
    try:
        vault = vault if vault is not None else CalendarVault.backend()
    except ValueError:
        raise PurgeError(
            "Cofre do sistema indisponível ou bloqueado; nada foi apagado. Habilite o cofre ou "
            "exporte o perfil e tente de novo."
        ) from None
    removed = 0
    try:
        for workspace in workspaces:
            removed += _delete(vault, telegram_service(workspace), "bot")
            for profile in _ai_profiles(workspace):
                removed += _delete(vault, ai_service(str(workspace), profile), "api-key")
            for provider in sorted(PROVIDERS):
                before = _calendar_groups(vault, workspace, provider)
                _Vault(workspace, vault).forget(provider)
                removed += before
    except PurgeError:
        raise
    except Exception:
        raise PurgeError("O cofre recusou uma remoção; nada foi apagado do disco. Tente de novo.") from None
    return {"projects": len(workspaces), "secrets": removed}


def _calendar_groups(vault, workspace, provider):
    """How many stored entries the calendar vault holds for a provider (for the report)."""
    helper = _Vault(workspace, vault)
    manifest = helper._manifest(vault, provider)
    if not manifest:
        return 0
    groups = [manifest["active"], manifest["pending"], *manifest["retired"]]
    return 1 + sum(group["count"] for group in groups if group is not None)


def main():
    watchdog = Timer(55, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise PurgeError("Pedido excede o limite.")
        request = json.loads(raw)
        if not isinstance(request, dict) or set(request) != {"base", "id"}:
            raise PurgeError("Pedido inválido.")
        base, identifier = request["base"], request["id"]
        if not isinstance(base, str) or not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise PurgeError("Pedido inválido.")
        result = purge_secrets(Path(base) / "profiles" / identifier)
        output = {"ok": True, **result}
    except PurgeError as error:
        output = {"ok": False, "error": str(error)}
    except Exception:
        output = {"ok": False, "error": "A limpeza do cofre falhou; nada foi apagado do disco."}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
