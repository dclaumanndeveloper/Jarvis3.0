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
import math
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import plugin_runner, plugin_vm
from .receipts import EffectState, ExecutionReceipt

MAX_SOURCE = 64 * 1024
MAX_FILES = 100
MAX_APPROVED = 50
MAX_APPROVALS_FILE = 32 * 1024
MAX_COMMANDS = 20
MAX_PARAMETERS = 8
REVIEW_TTL = 300
CALL_TIMEOUT = plugin_runner.TIMEOUT
MAX_RESULTS = 5
MAX_RESULT_TEXT = 8_000
MAX_ARGUMENTS = 8_000
MAX_TEXT_ARGUMENT = 2_000
PERMISSIONS = {
    "network": "usar a rede",
    "write_files": "criar, alterar ou apagar arquivos fora da pasta de trabalho do plugin",
    "run_programs": "iniciar outros programas",
    "native_code": "carregar código nativo (ctypes)",
    "read_files": "ler arquivos fora da pasta de trabalho do plugin",
}
TYPES = {"str", "int", "float", "bool"}
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
SHA = re.compile(r"[0-9a-f]{64}")
APPROVALS = "plugin_approvals.json"
DRAFTS = "plugin_drafts"
MAX_DRAFTS = 50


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


def validate_arguments(spec, arguments):
    """Exact, typed arguments only; booleans are not integers and nothing is coerced."""
    if not isinstance(arguments, dict):
        raise PluginError("Os argumentos devem ser um objeto.")
    declared = {p["name"]: p for p in spec["parameters"]}
    if not set(arguments) <= set(declared):
        raise PluginError("Argumento não declarado no manifesto.")
    for name, parameter in declared.items():
        if parameter["required"] and name not in arguments:
            raise PluginError(f"Falta o argumento obrigatório {name}.")
    for name, value in arguments.items():
        kind = declared[name]["type"]
        good = (
            (kind == "str" and isinstance(value, str) and len(value) <= MAX_TEXT_ARGUMENT and "\0" not in value)
            or (kind == "int" and isinstance(value, int) and not isinstance(value, bool) and abs(value) <= 2**53)
            or (kind == "float" and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value))
            or (kind == "bool" and isinstance(value, bool))
        )
        if not good:
            raise PluginError(f"O argumento {name} não é {kind} válido.")
    if len(json.dumps(arguments, ensure_ascii=False)) > MAX_ARGUMENTS:
        raise PluginError("Os argumentos excedem 8.000 caracteres.")
    return {name: arguments[name] for name in sorted(arguments)}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class PluginCatalog:
    """Executor for capability ``plugins`` (approve or revoke). Never executes plugin code."""

    def __init__(self, data_dir, *, clock=time.monotonic, now=None, runner=None, vm_runner=None, vm_available=None):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.folder = data_dir / "plugins"
        self.drafts_folder = data_dir / DRAFTS
        self._approvals_path = data_dir / APPROVALS
        self._clock = clock
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._pending = {}
        self._runner = runner
        # Phase 15.11: optional disposable VM (Windows Sandbox), chosen per call in the review.
        self._vm_runner = vm_runner
        self._vm_available = vm_available or plugin_vm.available
        self._results = []
        self._busy = threading.Lock()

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
        for name in approved:
            if not any(p["id"] == name for p in plugins):
                plugins.append(
                    {"id": name, "state": "missing", "reason": "O arquivo não está mais na pasta.", "sha256": None,
                     "size": None, "manifest": None}
                )
        return {
            "folder": str(self.folder),
            "drafts_folder": str(self.drafts_folder),
            "drafts": self._drafts_listing(),
            "plugins": plugins,
            "ignored_files": ignored,
            "approvals_ok": approvals_ok,
            "limits": {"max_source": MAX_SOURCE, "max_approved": MAX_APPROVED},
            "permissions": PERMISSIONS,
            "results": list(reversed(self._results)),
            "busy": self._busy.locked(),
            "vm_available": bool(self._vm_available()),
            "vm_timeout": plugin_vm.VM_TIMEOUT,
        }

    def _drafts_listing(self):
        folder = self.drafts_folder
        if not folder.is_dir() or folder.is_symlink():
            return []
        items = []
        for path in sorted(folder.iterdir())[: MAX_DRAFTS * 2]:
            if path.suffix == ".py" and NAME.fullmatch(path.stem) and path.is_file() and not path.is_symlink():
                items.append({"id": path.stem, "size": path.stat().st_size})
        return items[:MAX_DRAFTS]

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
        if not isinstance(payload, dict) or action not in {"approve", "revoke", "call", "draft"}:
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
        if action == "call":
            return self._prepare_call(payload)
        if action == "draft":
            return self._prepare_draft(payload)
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

    def _prepare_draft(self, payload):
        from . import plugin_draft

        file_name = payload.get("file")
        manifest = validate_manifest(payload.get("manifest"))
        source = plugin_draft.render(file_name, manifest)
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        target = self.drafts_folder / f"{file_name}.py"
        if target.exists() or target.is_symlink() or (self.folder / f"{file_name}.py").exists():
            raise PluginError("Já existe um arquivo com esse nome (rascunho ou plugin); escolha outro nome.")
        if len(self._drafts_listing()) >= MAX_DRAFTS:
            raise PluginError(f"Limite de {MAX_DRAFTS} rascunhos atingido; apague algum antes.")
        return self._seal(
            {"kind": "draft", "file": file_name, "sha256": digest, "manifest": manifest},
            {
                "kind": "draft",
                "name": file_name,
                "sha256": digest,
                "size": len(source.encode("utf-8")),
                "manifest": manifest,
                "permission_labels": {p: PERMISSIONS[p] for p in manifest["permissions"]},
                "source": source,
                "target": str(target),
                "effect": (
                    f"Cria o arquivo {target.name} na pasta de rascunhos, que não é carregada, aprovada nem "
                    "executada. Os comandos são esqueletos que lançam NotImplementedError. Para usar, você "
                    "mesmo escreve a lógica, relê tudo e move o arquivo para a pasta plugins; a aprovação "
                    "(por hash) e cada execução continuam sendo revisões separadas. Nada é sobrescrito."
                ),
            },
        )

    def _write_draft(self, request):
        from . import plugin_draft

        skipped = {"execution_skipped": True}
        try:
            source = plugin_draft.render(request["file"], request["manifest"])
            if hashlib.sha256(source.encode("utf-8")).hexdigest() != request["sha256"]:
                raise PluginError("O rascunho mudou depois da revisão; nada foi criado.")
            if self.drafts_folder.is_symlink():
                raise PluginError("A pasta de rascunhos é um link simbólico; nada foi criado.")
            target = self.drafts_folder / f"{request['file']}.py"
            if target.exists() or target.is_symlink() or (self.folder / target.name).exists():
                raise PluginError("Já existe um arquivo com esse nome; nada foi sobrescrito.")
            if len(self._drafts_listing()) >= MAX_DRAFTS:
                raise PluginError(f"Limite de {MAX_DRAFTS} rascunhos atingido; nada foi criado.")
        except PluginError as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            self.drafts_folder.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as handle:
                handle.write(source.encode("utf-8"))
        except FileExistsError:
            return ExecutionReceipt(EffectState.FAILED, "Já existe um arquivo com esse nome; nada foi sobrescrito.", skipped)
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar a criação do rascunho. Confira a pasta de rascunhos antes de repetir. "
                "Sem nova tentativa automática.",
                {},
            )
        try:
            written = target.read_bytes()
        except OSError:
            written = None
        if written is not None and hashlib.sha256(written).hexdigest() == request["sha256"]:
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"Rascunho {target.name} criado na pasta de rascunhos; não foi carregado nem aprovado.",
                {"state_verified": True, "file": target.name},
            )
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "O arquivo foi criado, mas a releitura não confere. Confira a pasta de rascunhos antes de repetir. "
            "Sem nova tentativa automática.",
            {},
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
        if request["kind"] == "call":
            return (
                f"Plugins: EXECUTAR o comando {request['command']} do plugin {request['name']} (hash "
                f"{request['sha256'][:12]}) com os argumentos revisados"
                + (", numa máquina virtual descartável do Windows Sandbox." if request.get("isolation") == "vm" else ".")
            )
        if request["kind"] == "draft":
            return f"Plugins: criar o rascunho {request['file']}.py (esqueleto sem lógica; não é carregado nem executado)."
        if request["kind"] == "revoke":
            return f"Plugins: revogar a aprovação do plugin {request['name']}."
        return (
            f"Plugins: aprovar o plugin {request['name']} (arquivo com hash {request['sha256'][:12]}) para execução "
            "futura, sob confirmação a cada chamada."
        )

    def discard(self):
        self._pending.clear()

    def reset(self):
        self.discard()
        self._results = []

    close = reset

    # --- running a command (phase 10b) -----------------------------------------

    def _spec(self, manifest, command):
        for item in manifest["commands"]:
            if item["name"] == command:
                return item
        raise PluginError("O plugin não declara esse comando.")

    def command_spec(self, name, command):
        """Read-only: the declared command of an approved, unchanged plugin (for the conversation)."""
        approved, ok = self._read_approvals()
        entry = approved.get(name) if ok and isinstance(name, str) else None
        if entry is None:
            raise PluginError("Esse plugin não está aprovado. Aprove-o em Sistema → Plugins.")
        source, digest = self._load(name)
        if digest != entry["sha256"]:
            raise PluginError("O plugin mudou depois da aprovação; revise e aprove de novo em Sistema → Plugins.")
        return self._spec(parse_manifest(source), command)

    def listing(self):
        """Read-only summary for the conversation; never imports or runs a plugin."""
        return [
            {"id": p["id"], "state": p["state"], "commands": [c["name"] for c in (p["manifest"] or {}).get("commands", [])]}
            for p in self.status()["plugins"]
        ]

    def discard_review(self, parameters):
        self._pending.pop(parameters.get("request_id"), None)

    def _prepare_call(self, payload):
        approved, _ = self._read_approvals()
        name = payload.get("name")
        entry = approved.get(name) if isinstance(name, str) else None
        if entry is None:
            raise PluginError("Esse plugin não está aprovado.")
        source, digest = self._load(name)
        if digest != entry["sha256"]:
            raise PluginError("O arquivo mudou depois da aprovação; revise e aprove de novo antes de executar.")
        manifest = parse_manifest(source)
        if manifest["permissions"] != entry["permissions"]:
            raise PluginError("As permissões do manifesto mudaram depois da aprovação.")
        spec = self._spec(manifest, payload.get("command"))
        arguments = validate_arguments(spec, payload.get("arguments", {}))
        isolation = payload.get("isolation", "process")
        if isolation not in {"process", "vm"}:
            raise PluginError("Isolamento inválido.")
        if isolation == "vm" and not self._vm_available():
            raise PluginError(
                "O Windows Sandbox não está disponível neste computador (exige Windows Pro, Enterprise ou "
                "Education com o recurso Área Restrita do Windows ativado)."
            )
        request = {
            "kind": "call", "name": name, "sha256": digest, "command": spec["name"],
            "arguments": arguments, "permissions": manifest["permissions"], "isolation": isolation,
        }
        if isolation == "vm":
            network = "com rede, porque o plugin a declarou" if "network" in manifest["permissions"] else "sem rede"
            effect = (
                "EXECUTA o código deste plugin (o arquivo aprovado, conferido pelo hash) com estes argumentos exatos "
                "dentro de uma MÁQUINA VIRTUAL DESCARTÁVEL do Windows Sandbox: ela começa limpa, roda "
                f"{network}, sem área de transferência, impressora, câmera nem microfone, e só enxerga a "
                "instalação do Python (somente leitura) e uma pasta com o pedido. Tudo o que o plugin gravar lá "
                f"some quando a máquina fecha. Prazo total de {plugin_vm.VM_TIMEOUT} s, contando a inicialização "
                "(costuma levar de 30 s a 1 min). Uma janela do Windows Sandbox aparece durante a execução. "
                "O resultado é dado não confiável: nunca é enviado à IA nem autoriza nada."
            )
        else:
            effect = (
                "EXECUTA o código deste plugin (o arquivo aprovado, conferido pelo hash) como o seu usuário, "
                "com estes argumentos exatos. Ele roda num subprocesso com ambiente mínimo, uma pasta de trabalho "
                f"temporária e prazo de {CALL_TIMEOUT} s. As permissões declaradas são aplicadas por melhor "
                "esforço (o que não foi declarado é bloqueado); ler arquivos não é restrito e isto NÃO é uma "
                "garantia contra código malicioso. O resultado é dado não confiável: nunca é enviado à IA nem "
                "autoriza nada. O Jarvis não verifica efeitos fora dele."
            )
        return self._seal(
            request,
            {
                "kind": "call",
                "name": name,
                "sha256": digest,
                "command": spec["name"],
                "description": spec["description"],
                "arguments": arguments,
                "permission_labels": {p: PERMISSIONS[p] for p in manifest["permissions"]},
                "timeout": plugin_vm.VM_TIMEOUT if isolation == "vm" else CALL_TIMEOUT,
                "isolation": isolation,
                "effect": effect,
            },
        )

    def _call(self, request):
        skipped = {"execution_skipped": True}
        approved, ok = self._read_approvals()
        try:
            entry = approved.get(request["name"])
            if not ok or entry is None or entry["sha256"] != request["sha256"]:
                raise PluginError("A aprovação foi revogada ou mudou; nada foi executado.")
            source, digest = self._load(request["name"])
            if digest != request["sha256"]:
                raise PluginError("O arquivo mudou depois da revisão; nada foi executado.")
            manifest = parse_manifest(source)
            if manifest["permissions"] != entry["permissions"]:
                raise PluginError("As permissões do manifesto mudaram; nada foi executado.")
            self._spec(manifest, request["command"])
            validate_arguments(self._spec(manifest, request["command"]), request["arguments"])
        except PluginError as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        if not self._busy.acquire(blocking=False):
            return ExecutionReceipt(EffectState.FAILED, "Já há um plugin em execução; nada foi executado.", skipped)
        vm = request.get("isolation") == "vm"
        limit = plugin_vm.VM_TIMEOUT if vm else CALL_TIMEOUT
        try:
            if vm and not self._vm_available():
                raise OSError("Windows Sandbox indisponível.")
            runner = (self._vm_runner or plugin_vm.run_in_sandbox) if vm else (self._runner or plugin_runner.run_plugin)
            result = runner(
                self.folder.parent, request["name"], request["command"], source, request["arguments"],
                request["permissions"], timeout=limit,
            )
        except OSError as error:
            where = "a máquina virtual do Windows Sandbox" if vm else "o processo do plugin"
            detail = f" ({str(error)[:120]})" if vm and str(error) else ""
            return ExecutionReceipt(EffectState.FAILED, f"Não foi possível iniciar {where}{detail}; nada foi executado.", skipped)
        finally:
            self._busy.release()
        outcome = result.get("outcome")
        entry_log = {
            "plugin": request["name"], "command": request["command"], "seconds": result.get("seconds"),
            "ok": bool(outcome and outcome.get("ok")), "truncated": bool(result.get("truncated")),
            "at": self._now().isoformat(), "output": "", "error": "",
            "isolation": [str(item) for item in result.get("isolation", [])][:6],
        }
        if result.get("timed_out"):
            entry_log["error"] = f"Excedeu {limit} s e foi encerrado."
            self._results = (self._results + [entry_log])[-MAX_RESULTS:]
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                (f"O plugin excedeu {limit} s e a máquina virtual foi fechada. O que ele gravou dentro dela foi apagado; "
                 "com rede declarada, pode ter tido efeitos fora. Sem nova tentativa automática.") if vm else
                (f"O plugin excedeu {limit} s e a árvore de processos foi encerrada. Ele pode ter causado efeitos "
                 "antes disso. Sem nova tentativa automática."),
                {"timed_out": True},
            )
        if outcome is None:
            entry_log["error"] = "O processo terminou sem devolver um resultado válido."
            self._results = (self._results + [entry_log])[-MAX_RESULTS:]
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "O processo do plugin terminou sem devolver um resultado válido; ele pode ter causado efeitos. "
                "Sem nova tentativa automática.",
                {"exit_code": result.get("exit_code")},
            )
        if not outcome["ok"]:
            kind = str(outcome.get("error", "Erro"))[:60]
            entry_log["error"] = f"{kind}: {str(outcome.get('message', ''))[:200]}"
            self._results = (self._results + [entry_log])[-MAX_RESULTS:]
            return ExecutionReceipt(EffectState.FAILED, f"O plugin terminou com erro ({kind}).", {})
        entry_log["output"] = str(outcome.get("result", ""))[:MAX_RESULT_TEXT]
        self._results = (self._results + [entry_log])[-MAX_RESULTS:]
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Plugin executado; o resultado está abaixo. O Jarvis não verifica efeitos fora dele.",
            {"state_verified": False, "kind": "call"},
        )

    # --- execution -------------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "plugins" or proposal.action not in {"approve", "revoke", "call", "draft"}:
                raise ValueError("Ação de plugin inválida.")
            item = self._draft(proposal.parameters)
            if item["request"]["kind"] != proposal.action:
                raise ValueError("A revisão não corresponde à ação.")
            self._pending.pop(proposal.parameters["request_id"])
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        request = item["request"]
        if request["kind"] == "call":
            return self._call(request)
        if request["kind"] == "draft":
            return self._write_draft(request)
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
