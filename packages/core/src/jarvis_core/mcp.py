"""Catálogo MCP opt-in. Metadados nunca autorizam ferramentas ou processos."""
from collections import deque
import hashlib
import json
import importlib
import subprocess
import sys
import secrets
import time
from pathlib import Path
from threading import Event, RLock, Thread, Timer

from .mcp_client import StdioMCPClient, validate_servers
from .receipts import EffectState, ExecutionReceipt
from .mcp_arguments import validate_arguments, validator_available


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class LocalMCP:
    def __init__(self, workspace):
        self.workspace = workspace
        self.path = workspace / "mcp.json"
        self._lock, self._cancel = RLock(), Event()
        self._thread, self._busy, self._closed = None, False, False
        self._notice = "Nenhum processo MCP iniciado."
        self._receipts = deque()
        self._calls = {}
        self._last_call = None
        self.plans = None

    def validate(self, servers):
        if len(json.dumps(servers, allow_nan=False).encode()) > 32000:
            raise ValueError("Configuração excede 32 KB.")
        servers = validate_servers(json.dumps(servers))
        for spec in servers.values():
            command = Path(spec["command"])
            if not command.is_absolute() or spec["command"].startswith(("\\\\", "//")) or len(spec["command"]) > 4000 or command.suffix.lower() in {".cmd", ".bat", ".ps1", ".sh"}:
                raise ValueError("Use caminho absoluto de executável, não scripts shell. Para Python/JS, use o interpretador como command e o script em args.")
            if len(spec.get("args", [])) > 100 or len(spec.get("env_names", [])) > 20 or any(len(value) > 1000 for value in spec.get("args", [])):
                raise ValueError("Argumentos ou nomes de ambiente excessivos.")
        return servers

    def read(self):
        if self.path.is_symlink(): raise ValueError("Configuração MCP inválida.")
        if not self.path.exists(): return {"enabled": False, "servers": {}, "catalog": {}}
        if self.path.stat().st_size > 2 * 1024 * 1024: raise ValueError("Catálogo MCP excessivo.")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or type(data.get("enabled")) is not bool or not isinstance(data.get("catalog"), dict):
            raise ValueError("Configuração MCP inválida.")
        self.validate(data.get("servers"))
        for name, entry in data["catalog"].items():
            if name not in data["servers"] or not isinstance(entry, dict) or not isinstance(entry.get("binding"), dict) or not isinstance(entry.get("tools"), list) or not all(isinstance(tool, dict) for tool in entry["tools"]):
                raise ValueError("Catálogo MCP inválido.")
            entry["tools"] = self._tools(entry["tools"])
        return data

    def _write(self, data):
        content = json.dumps(data, ensure_ascii=False, allow_nan=False)
        if len(content.encode()) > 2 * 1024 * 1024: raise ValueError("Catálogo excede 2 MiB.")
        self.workspace.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        if self.path.is_symlink() or temporary.is_symlink(): raise ValueError("Configuração MCP inválida.")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(self.path)

    def snapshot(self):
        data = self.read()
        with self._lock:
            return {"enabled": data["enabled"], "servers": data["servers"], "catalog": data["catalog"] if data["enabled"] else {}, "busy": self._busy, "message": self._notice, "validator_available": validator_available(), "last_call": self._last_call}

    @property
    def busy(self):
        with self._lock: return self._busy

    def binding(self, name):
        data = self.read()
        if not data["enabled"] or name not in data["servers"]: raise ValueError("Ative e salve este servidor antes de descobrir ferramentas.")
        spec = data["servers"][name]
        path = Path(spec["command"])
        if not path.is_file() or path.stat().st_size > 256 * 1024 * 1024: raise ValueError("Executável ausente ou maior que 256 MiB.")
        digest = hashlib.sha256()
        total = 0
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
                if total > 256 * 1024 * 1024: raise ValueError("Executável excedeu 256 MiB durante a leitura.")
                digest.update(chunk)
        return {"config": fingerprint(spec), "executable": digest.hexdigest()}

    def summary(self, action, parameters):
        if action == "install_validator":
            return "Baixar jsonschema 4.25.1 e dependências do PyPI no Python do aplicativo, para validar argumentos MCP. Requer rede, mas não envia argumentos ou dados de projeto."
        if action == "save":
            servers = self.validate(parameters.get("servers"))
            if type(parameters.get("enabled")) is not bool: raise ValueError("Ativação inválida.")
            return f"Salvar configuração MCP para {len(servers)} servidores, {'habilitada' if parameters['enabled'] else 'desabilitada'}. Não iniciar processos. Argumentos e nomes de ambiente ficam em arquivo local/backup sem criptografia."
        if action != "discover": raise ValueError("Ação MCP inválida.")
        return "Iniciar o processo MCP local revisado e listar ferramentas, sem chamar ferramentas. O servidor tem as permissões do seu usuário; não há sandbox. Confie no programa e confira executável, argumentos e nomes de ambiente."

    @staticmethod
    def _tools(tools):
        if len(json.dumps(tools, allow_nan=False).encode()) > 1024 * 1024: raise ValueError("Metadados MCP excedem 1 MiB.")
        names, cleaned = set(), []
        for item in tools:
            name, schema = item.get("name"), item.get("inputSchema", {"type": "object"})
            if not isinstance(name, str) or not name or len(name) > 200 or name in names or not isinstance(schema, dict):
                raise ValueError("Ferramenta inválida ou duplicada.")
            names.add(name)
            stack = [(schema, 0)]
            while stack:
                value, depth = stack.pop()
                if depth > 32: raise ValueError("Schema MCP excessivamente profundo.")
                if isinstance(value, dict):
                    for key, child in value.items():
                        if key in {"$ref", "$dynamicRef"} and (not isinstance(child, str) or not child.startswith("#")):
                            raise ValueError("Referências externas em schemas MCP são proibidas.")
                        stack.append((child, depth + 1))
                elif isinstance(value, list): stack.extend((child, depth + 1) for child in value)
            cleaned.append({"name": name, "description": str(item.get("description", ""))[:1000], "inputSchema": schema})
        return cleaned

    def __call__(self, proposal):
        if proposal.capability != "mcp" or proposal.action not in {"save", "discover", "call", "install_validator"}:
            return ExecutionReceipt(EffectState.FAILED, "Proposta MCP inválida.", {"execution_skipped": True})
        if proposal.action == "call": return self.execute_call(proposal)
        if proposal.action == "install_validator": return self.install_validator()
        try:
            with self._lock:
                if self._busy or self._closed: raise ValueError("Aguarde ou cancele a descoberta atual.")
                self.summary(proposal.action, proposal.parameters)
                data = self.read()
                if proposal.action == "save":
                    self._write({"enabled": proposal.parameters["enabled"], "servers": proposal.parameters["servers"], "catalog": {}})
                    self._notice = "Configuração salva; catálogo invalidado e nenhum processo iniciado."
                    self._calls.clear()
                    return ExecutionReceipt(EffectState.CONFIRMED, "Configuração MCP salva; nenhum processo iniciado. Catálogo anterior invalidado.", {"state_verified": True})
                name = proposal.parameters.get("server")
                binding = self.binding(name)
                if binding != proposal.parameters.get("binding"): raise ValueError("Configuração/executável mudou desde a revisão. Prepare nova proposta.")
                spec = data["servers"][name]
                self._busy, self._cancel = True, Event()
                self._notice = "Descobrindo ferramentas em processo local autorizado…"
                cancel = self._cancel
                def discover():
                    client = StdioMCPClient(spec, cancel_event=cancel, terminate_tree=True, cwd=str(self.workspace))
                    deadline = Timer(60, cancel.set)
                    deadline.daemon = True
                    try:
                        deadline.start()
                        tools = self._tools(client.list_tools())
                        if cancel.is_set(): raise ValueError("Descoberta cancelada ou expirada.")
                        current = self.read()
                        if not current["enabled"] or self.binding(name) != binding: raise ValueError("Configuração mudou durante a descoberta.")
                        current["catalog"][name] = {"binding": binding, "tools": tools}
                        self._write(current)
                        message = f"Catálogo MCP atualizado: {len(tools)} ferramentas. Nenhuma ferramenta chamada; metadados não são instruções."
                        receipt = ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True})
                    except Exception:
                        message = "Descoberta MCP falhou, foi cancelada ou expirou. Confira possíveis efeitos do processo antes de repetir. Não há repetição automática."
                        receipt = ExecutionReceipt(EffectState.UNCERTAIN, message, {})
                    finally:
                        deadline.cancel()
                        try: client.close()
                        except Exception:
                            message = "Não foi possível confirmar o encerramento do processo MCP. Confira o sistema antes de repetir."
                            receipt = ExecutionReceipt(EffectState.UNCERTAIN, message, {})
                        with self._lock:
                            self._notice, self._busy = message, False
                            self._receipts.append(("Descoberta MCP autorizada", receipt))
                self._thread = Thread(target=discover, daemon=True, name="jarvis-mcp-discovery")
                try: self._thread.start()
                except Exception:
                    self._busy = False
                    raise
        except (ValueError, TypeError, KeyError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.DISPATCHED, "Descoberta autorizada iniciada; acompanhe o resultado no painel e na auditoria.", {})

    def cancel(self):
        self._cancel.set()

    def cancel_call(self, call_id):
        with self._lock:
            if self._last_call and self._last_call["id"] == call_id and self._last_call["state"] == "running":
                self._cancel.set()

    def definition(self, name, tool):
        if not isinstance(name, str) or not isinstance(tool, str): raise ValueError("Servidor ou ferramenta inválidos.")
        data, binding = self.read(), self.binding(name)
        catalog = data["catalog"].get(name)
        if not catalog or catalog["binding"] != binding:
            raise ValueError("Descubra novamente o catálogo: configuração ou executável mudou.")
        definition = next((item for item in catalog["tools"] if item["name"] == tool), None)
        if definition is None: raise ValueError("Ferramenta ausente do catálogo aprovado.")
        return {**binding, "schema": fingerprint(definition["inputSchema"])}, definition["inputSchema"]

    def prepare_call(self, name, tool, arguments, plan_ref=None):
        with self._lock:
            if self._busy or self._closed: raise ValueError("Aguarde o trabalho MCP atual.")
            self._calls = {key: item for key, item in self._calls.items() if item["expires"] > time.monotonic()}
            if len(self._calls) >= 20: raise ValueError("Limite de 20 chamadas em revisão; aguarde cinco minutos ou descarte as revisões.")
            binding, schema = self.definition(name, tool)
            validate_arguments(schema, arguments)
            identifier = secrets.token_hex(16)
            self._calls[identifier] = {"server": name, "tool": tool, "arguments": json.loads(json.dumps(arguments, allow_nan=False)), "binding": binding, "expires": time.monotonic() + 300, "plan_ref": plan_ref}
            return {"call_id": identifier, "arguments_hash": fingerprint(arguments), "binding": binding}

    def invalidate_calls(self):
        with self._lock: self._calls.clear()

    def _background(self, title, worker):
        with self._lock:
            if self._busy or self._closed: raise ValueError("Trabalho MCP em andamento.")
            self._busy, self._cancel = True, Event()
            cancel = self._cancel
            self._notice = title
            def run():
                try:
                    message, receipt = worker(cancel)
                except Exception:
                    message = "Trabalho MCP interrompido ou falhou. Não há repetição automática; confira possíveis efeitos antes de tentar novamente."
                    receipt = ExecutionReceipt(EffectState.UNCERTAIN, message, {})
                with self._lock:
                    self._notice, self._busy = message, False
                    self._receipts.append((title, receipt))
            self._thread = Thread(target=run, daemon=True, name="jarvis-mcp-operation")
            try: self._thread.start()
            except Exception:
                self._busy = False
                raise

    def install_validator(self):
        def install(cancel):
            process = subprocess.Popen([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--only-binary=:all:", "--index-url", "https://pypi.org/simple", "jsonschema==4.25.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 180
                while process.poll() is None:
                    if cancel.wait(0.2) or time.monotonic() >= deadline: raise ValueError("Instalação interrompida.")
                if process.returncode: raise ValueError("Instalação falhou.")
                importlib.invalidate_caches()
                if not validator_available(): raise ValueError("Validador indisponível.")
                message = "Validador JSON Schema instalado; nenhuma ferramenta MCP chamada."
                return message, ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True})
            finally:
                if process.poll() is None: process.kill()
                process.wait()
        try: self._background("Instalação autorizada do validador MCP", install)
        except ValueError as exc: return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.DISPATCHED, "Instalação iniciada. Acompanhe o resultado; se interrompida, o ambiente pode ter sido alterado.", {})

    def execute_call(self, proposal):
        try:
            with self._lock:
                if self._busy or self._closed: raise ValueError("Aguarde o trabalho MCP atual.")
                call = self._calls.pop(proposal.parameters.get("call_id"), None)
                if call is None or call["expires"] <= time.monotonic(): raise ValueError("Revisão ausente ou expirada. Prepare uma nova chamada.")
                binding, schema = self.definition(call["server"], call["tool"])
                if binding != call["binding"] or fingerprint(call["arguments"]) != proposal.parameters.get("arguments_hash") or binding != proposal.parameters.get("binding"):
                    raise ValueError("Vínculo da chamada mudou. Faça nova revisão.")
                validate_arguments(schema, call["arguments"])
                spec = self.read()["servers"][call["server"]]
                if call["plan_ref"]:
                    if self.plans is None: raise ValueError("Plano indisponível.")
                    self.plans.reserve(call["plan_ref"], proposal.parameters["call_id"])
                self._last_call = {"id": proposal.parameters["call_id"], "server": call["server"], "tool": call["tool"], "state": "running", "result": None}
                def invoke(cancel):
                    client = StdioMCPClient(spec, cancel_event=cancel, terminate_tree=True, cwd=str(self.workspace))
                    timer = Timer(60, cancel.set)
                    timer.daemon = True
                    result, state = None, "uncertain"
                    try:
                        timer.start()
                        # Revalidate the tool schema from the actual fresh session before tools/call.
                        fresh = self._tools(client.list_tools())
                        current = next((item for item in fresh if item["name"] == call["tool"]), None)
                        if current is None or fingerprint(current["inputSchema"]) != binding["schema"]:
                            raise ValueError("Schema mudou na sessão atual.")
                        validate_arguments(current["inputSchema"], call["arguments"])
                        if self.definition(call["server"], call["tool"])[0] != binding: raise ValueError("Vínculo mudou antes do envio.")
                        result = client.request("tools/call", {"name": call["tool"], "arguments": call["arguments"]})
                        state = "uncertain" if result.get("isError", False) is not False else "responded"
                    finally:
                        timer.cancel()
                        try: client.close()
                        except Exception: state = "uncertain"
                        with self._lock:
                            self._last_call = {"id": proposal.parameters["call_id"], "server": call["server"], "tool": call["tool"], "state": state, "result": result}
                        if call["plan_ref"] and self.plans:
                            try: self.plans.finish(proposal.parameters["call_id"], state)
                            except Exception:
                                with self._lock: self._last_call["state"] = "uncertain"
                                raise
                    message = "Resposta MCP recebida. Efeitos externos não foram verificados; revise o resultado." if state == "responded" else "Resultado MCP incerto ou erro reportado. Confira efeitos antes de qualquer nova ação."
                    return message, ExecutionReceipt(EffectState.DISPATCHED if state == "responded" else EffectState.UNCERTAIN, message, {"response_received": result is not None})
                try: self._background("Chamada MCP explicitamente autorizada", invoke)
                except Exception:
                    if call["plan_ref"] and self.plans: self.plans.finish(proposal.parameters["call_id"], "uncertain")
                    raise
        except (ValueError, TypeError, KeyError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.DISPATCHED, "Chamada MCP autorizada iniciada; aguarde o resultado. Não repita sem conferir os efeitos.", {})

    def drain_audit(self, callback):
        while self._receipts:
            callback(*self._receipts[0])
            self._receipts.popleft()

    def close(self):
        self._closed = True
        self.cancel()
        if self._thread: self._thread.join(timeout=2)
