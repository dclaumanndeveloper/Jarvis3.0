"""Plugin catalog and approval by file hash. Nothing here imports or runs plugin code.

A plugin is one reviewed ``.py`` file the user placed in the plugins folder. The catalog reads
its bytes and parses its ``PLUGIN`` manifest with ``ast`` only. Approving ties the exact bytes (a
SHA-256) to the user's confirmation; any change to the file voids the approval. Approvals live
outside project backups, so restoring a backup never restores an authorization.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt

MAX_SOURCE = 64 * 1024
MAX_FILES = 100
MAX_APPROVED = 50
MAX_APPROVALS_FILE = 32 * 1024
MAX_COMMANDS = 20
MAX_PARAMETERS = 8
REVIEW_TTL = 300
PERMISSIONS = {
    "network": "usar a rede",
    "write_files": "criar, alterar ou apagar arquivos fora da pasta de trabalho do plugin",
    "run_programs": "iniciar outros programas",
    "native_code": "carregar código nativo (ctypes)",
}
TYPES = {"str", "int", "float", "bool"}
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
SHA = re.compile(r"[0-9a-f]{64}")
APPROVALS = "plugin_approvals.json"


class PluginError(ValueError):
    """User-facing, safe message."""


def _text(value, limit, field, *, required=False):
    if value is None and not required:
        return ""
    if (
        not isinstance(value, str)
        or len(value) > limit
        or any(ord(c) < 32 and c not in "\n\t" for c in value)
        or (required and not value.strip())
    ):
        raise PluginError(f"Manifesto inválido: {field}.")
    return value.strip()


def parse_manifest(source: str) -> dict:
    """Read the literal ``PLUGIN = {...}`` without executing anything."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        raise PluginError("O arquivo não é um módulo Python válido.") from None
    found = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "PLUGIN"
    ]
    if len(found) != 1:
        raise PluginError("O arquivo precisa definir exatamente um `PLUGIN = {...}` no nível do módulo.")
    try:
        value = ast.literal_eval(found[0].value)
    except (ValueError, SyntaxError, RecursionError, MemoryError, TypeError):
        raise PluginError("`PLUGIN` precisa ser um literal (texto, números, listas e dicionários), sem código.") from None
    return validate_manifest(value)


def validate_manifest(value) -> dict:
    allowed = {"name", "version", "description", "author", "permissions", "commands"}
    if not isinstance(value, dict) or not set(value) <= allowed or "commands" not in value:
        raise PluginError("Manifesto inválido: use name, version, description, author, permissions e commands.")
    permissions = value.get("permissions", [])
    if (
        not isinstance(permissions, list)
        or len(permissions) != len(set(map(str, permissions)))
        or any(p not in PERMISSIONS for p in permissions)
    ):
        raise PluginError("Manifesto inválido: permissões permitidas são " + ", ".join(PERMISSIONS) + ".")
    commands = value["commands"]
    if not isinstance(commands, list) or len(commands) > MAX_COMMANDS:
        raise PluginError(f"Manifesto inválido: de 0 a {MAX_COMMANDS} comandos.")
    normalized, seen = [], set()
    for command in commands:
        if not isinstance(command, dict) or not set(command) <= {"name", "description", "parameters"}:
            raise PluginError("Manifesto inválido: comando mal formado.")
        name = command.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in seen:
            raise PluginError("Manifesto inválido: nome de comando repetido ou fora de [a-z][a-z0-9_]{0,39}.")
        seen.add(name)
        parameters = command.get("parameters", [])
        if not isinstance(parameters, list) or len(parameters) > MAX_PARAMETERS:
            raise PluginError(f"Manifesto inválido: até {MAX_PARAMETERS} parâmetros por comando.")
        items, names = [], set()
        for parameter in parameters:
            if not isinstance(parameter, dict) or not set(parameter) <= {"name", "type", "required", "description"}:
                raise PluginError("Manifesto inválido: parâmetro mal formado.")
            pname = parameter.get("name")
            if (
                not isinstance(pname, str)
                or not NAME.fullmatch(pname)
                or pname in names
                or parameter.get("type") not in TYPES
                or not isinstance(parameter.get("required", True), bool)
            ):
                raise PluginError("Manifesto inválido: parâmetro com nome, tipo ou obrigatoriedade inválidos.")
            names.add(pname)
            items.append(
                {
                    "name": pname,
                    "type": parameter["type"],
                    "required": parameter.get("required", True),
                    "description": _text(parameter.get("description"), 120, "descrição do parâmetro"),
                }
            )
        normalized.append(
            {"name": name, "description": _text(command.get("description"), 300, "descrição do comando"), "parameters": items}
        )
    return {
        "name": _text(value.get("name"), 80, "name"),
        "version": _text(value.get("version"), 20, "version"),
        "description": _text(value.get("description"), 300, "description"),
        "author": _text(value.get("author"), 80, "author"),
        "permissions": sorted(permissions),
        "commands": normalized,
    }


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class PluginCatalog:
    """Executor for capability ``plugins`` (approve or revoke). Never executes plugin code."""

    def __init__(self, data_dir, *, clock=time.monotonic, now=None):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.folder = data_dir / "plugins"
        self._approvals_path = data_dir / APPROVALS
        self._clock = clock
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._pending = {}

    # --- reading ---------------------------------------------------------------

    def _read_approvals(self):
        """Returns (approved_by_name, ok). A broken file denies everything; it is never repaired."""
        path = self._approvals_path
        try:
            if not path.exists():
                return {}, True
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_APPROVALS_FILE:
                return {}, False
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}, False
        if not isinstance(value, dict) or set(value) != {"version", "approved"} or value["version"] != 1:
            return {}, False
        entries = value["approved"]
        if not isinstance(entries, list) or len(entries) > MAX_APPROVED:
            return {}, False
        result = {}
        for entry in entries:
            if (
                not isinstance(entry, dict)
                or set(entry) != {"name", "sha256", "permissions", "approved_at"}
                or not isinstance(entry["name"], str)
                or not NAME.fullmatch(entry["name"])
                or entry["name"] in result
                or not isinstance(entry["sha256"], str)
                or not SHA.fullmatch(entry["sha256"])
                or not isinstance(entry["permissions"], list)
                or any(p not in PERMISSIONS for p in entry["permissions"])
                or not isinstance(entry["approved_at"], str)
                or len(entry["approved_at"]) > 64
            ):
                return {}, False
            result[entry["name"]] = entry
        return result, True

    def _write_approvals(self, approved):
        document = {"version": 1, "approved": [approved[name] for name in sorted(approved)]}
        self._approvals_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._approvals_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self._approvals_path)

    def _load(self, name):
        """Read one plugin file safely. Returns (source, sha256); raises PluginError."""
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise PluginError("Nome de plugin inválido: use letras minúsculas, números e _.")
        path = self.folder / (name + ".py")
        if self.folder.is_symlink() or path.is_symlink():
            raise PluginError("Links simbólicos não são aceitos.")
        if not path.is_file():
            raise PluginError("Plugin não encontrado na pasta de plugins.")
        try:
            if path.stat().st_size > MAX_SOURCE:
                raise PluginError("O plugin excede 64 KB; é pequeno de propósito para poder ser lido por inteiro.")
            data = path.read_bytes()
            source = data.decode("utf-8")
        except UnicodeDecodeError:
            raise PluginError("O plugin não é UTF-8.") from None
        except OSError:
            raise PluginError("Não foi possível ler o plugin.") from None
        if "\0" in source:
            raise PluginError("O plugin parece binário.")
        return source, hashlib.sha256(data).hexdigest()

    def status(self):
        approved, approvals_ok = self._read_approvals()
        plugins, ignored = [], 0
        if self.folder.is_dir() and not self.folder.is_symlink():
            names = sorted(p.name for p in self.folder.iterdir())[: MAX_FILES * 2]
            for filename in names:
                stem = filename[:-3] if filename.endswith(".py") else None
                if stem is None or not NAME.fullmatch(stem):
                    ignored += 1
                    continue
                if len(plugins) >= MAX_FILES:
                    ignored += 1
                    continue
                item = {"id": stem, "state": "invalid", "reason": "", "sha256": None, "size": None, "manifest": None}
                try:
                    source, digest = self._load(stem)
                    item["sha256"], item["size"] = digest, len(source.encode("utf-8"))
                    item["manifest"] = parse_manifest(source)
                    entry = approved.get(stem)
                    item["state"] = "new" if entry is None else "approved" if entry["sha256"] == digest else "changed"
                except PluginError as error:
                    item["reason"] = str(error)
                    if stem in approved:
                        item["state"] = "changed"
                plugins.append(item)
        for name, entry in approved.items():
            if not any(p["id"] == name for p in plugins):
                plugins.append(
                    {"id": name, "state": "missing", "reason": "O arquivo não está mais na pasta.", "sha256": None,
                     "size": None, "manifest": None}
                )
        return {
            "folder": str(self.folder),
            "plugins": plugins,
            "ignored_files": ignored,
            "approvals_ok": approvals_ok,
            "limits": {"max_source": MAX_SOURCE, "max_approved": MAX_APPROVED},
            "permissions": PERMISSIONS,
        }

    # --- review ----------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def _seal(self, request, preview):
        request_id = secrets.token_hex(16)
        signature = _digest({"id": request_id, "request": request})
        self._pending[request_id] = {"request": request, "hash": signature, "expires": self._clock() + REVIEW_TTL}
        return {"request_id": request_id, "payload_hash": signature, "expires_in": REVIEW_TTL, "preview": preview}

    def prepare(self, action, payload):
        if not isinstance(payload, dict) or action not in {"approve", "revoke"}:
            raise PluginError("Ação de plugin inválida.")
        self._expire()
        if len(self._pending) >= 3:
            raise PluginError("Descarte as revisões anteriores antes de preparar outra.")
        approved, ok = self._read_approvals()
        if not ok:
            raise PluginError(
                "O arquivo de aprovações está inválido e todos os plugins ficam negados. Corrija ou apague "
                f"{self._approvals_path.name} na pasta de dados."
            )
        name = payload.get("name")
        if action == "revoke":
            if not isinstance(name, str) or name not in approved:
                raise PluginError("Esse plugin não está aprovado.")
            return self._seal(
                {"kind": "revoke", "name": name},
                {
                    "kind": "revoke",
                    "name": name,
                    "effect": "Remove a aprovação. O plugin deixa de poder ser executado até uma nova aprovação. "
                    "O arquivo não é apagado.",
                },
            )
        if name not in approved and len(approved) >= MAX_APPROVED:
            raise PluginError("Limite de 50 plugins aprovados atingido; revogue algum antes.")
        source, digest = self._load(name)
        manifest = parse_manifest(source)
        return self._seal(
            {"kind": "approve", "name": name, "sha256": digest, "permissions": manifest["permissions"]},
            {
                "kind": "approve",
                "name": name,
                "sha256": digest,
                "size": len(source.encode("utf-8")),
                "manifest": manifest,
                "permission_labels": {p: PERMISSIONS[p] for p in manifest["permissions"]},
                "source": source,
                "replaces": name in approved,
                "effect": (
                    "Aprovar autoriza ESTE arquivo exato (o hash acima) a ser executado como o seu usuário quando "
                    "você mandar rodar um de seus comandos. Qualquer alteração no arquivo anula a aprovação. As "
                    "permissões declaradas são um limite de melhor esforço, não uma garantia: não há sandbox contra "
                    "código malicioso. Leia o código-fonte inteiro abaixo e aprove só o que você entende e confia."
                ),
            },
        )

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != _digest({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        return self._draft(parameters)["request"]["kind"]

    def summary(self, parameters):
        request = self._draft(parameters)["request"]
        if request["kind"] == "revoke":
            return f"Plugins: revogar a aprovação do plugin {request['name']}."
        return (
            f"Plugins: aprovar o plugin {request['name']} (arquivo com hash {request['sha256'][:12]}) para execução "
            "futura, sob confirmação a cada chamada."
        )

    def discard(self):
        self._pending.clear()

    reset = close = discard

    # --- execution -------------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "plugins" or proposal.action not in {"approve", "revoke"}:
                raise ValueError("Ação de plugin inválida.")
            item = self._draft(proposal.parameters)
            if item["request"]["kind"] != proposal.action:
                raise ValueError("A revisão não corresponde à ação.")
            self._pending.pop(proposal.parameters["request_id"])
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        request = item["request"]
        approved, ok = self._read_approvals()
        if not ok:
            return ExecutionReceipt(EffectState.FAILED, "O arquivo de aprovações está inválido; nada foi alterado.", skipped)
        try:
            if request["kind"] == "approve":
                source, digest = self._load(request["name"])
                if digest != request["sha256"] or parse_manifest(source)["permissions"] != request["permissions"]:
                    raise PluginError("O arquivo mudou depois da revisão; nada foi aprovado.")
                if request["name"] not in approved and len(approved) >= MAX_APPROVED:
                    raise PluginError("Limite de 50 plugins aprovados atingido.")
                approved[request["name"]] = {
                    "name": request["name"],
                    "sha256": digest,
                    "permissions": request["permissions"],
                    "approved_at": self._now().isoformat(),
                }
            else:
                if request["name"] not in approved:
                    raise PluginError("Esse plugin não está mais aprovado; nada foi alterado.")
                approved.pop(request["name"])
        except PluginError as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            self._write_approvals(approved)
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar a gravação do arquivo de aprovações. Confira a lista de plugins antes de "
                "repetir. Sem nova tentativa automática.",
                {},
            )
        after, ok = self._read_approvals()
        wanted = request["name"] in after if request["kind"] == "approve" else request["name"] not in after
        if ok and wanted and (request["kind"] == "revoke" or after[request["name"]]["sha256"] == request["sha256"]):
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"Plugin {request['name']} " + ("aprovado." if request["kind"] == "approve" else "revogado."),
                {"state_verified": True},
            )
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "A gravação não confere na releitura. Confira a lista de plugins antes de repetir. "
            "Sem nova tentativa automática.",
            {},
        )
