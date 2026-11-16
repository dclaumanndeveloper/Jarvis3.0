"""Project-scoped provider profiles and one-use reviewed inference requests."""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from copy import deepcopy

from .ai_protocol import CLOUD, KEY, LABELS, SYSTEM, TEST_TEXT, endpoint, profile, text
from .capabilities import CapabilityState, CapabilityStatus
from .receipts import EffectState, ExecutionReceipt


class WorkerError(ValueError):
    def __init__(self, applied, message="Operação de IA indisponível."):
        super().__init__(message)
        self.applied = applied


def run_worker(value):
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "jarvis_core.ai_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except OSError:
        raise WorkerError(False) from None
    try:
        output, _ = child.communicate(json.dumps(value).encode(), timeout=35)
        result = json.loads(output) if len(output) <= 100000 else None
    except (subprocess.TimeoutExpired, ValueError, OSError):
        raise WorkerError(True) from None
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)
    if not isinstance(result, dict) or result.get("ok") is not True or child.returncode:
        raise WorkerError(result.get("applied") is not False if isinstance(result, dict) else True)
    return result


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class AIProviders:
    def __init__(self, workspace, capabilities, runtime, *, worker=run_worker):
        if not workspace.is_absolute():
            raise ValueError("Projeto inválido.")
        self.workspace, self.project_id = str(workspace), workspace.name
        self.path = workspace / "ai-providers.json"
        self.capabilities, self.runtime, self._worker = capabilities, runtime, worker
        self._pending = {}
        self.publish()

    def _read(self):
        if not self.path.exists():
            return {"version": 1, "default_id": "", "profiles": []}
        if self.path.is_symlink() or self.path.stat().st_size > 65536:
            raise ValueError("Arquivo de provedores inválido; original preservado.")
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except RecursionError:
            raise ValueError("Arquivo de provedores inválido; original preservado.") from None
        if (
            not isinstance(value, dict)
            or set(value) != {"version", "default_id", "profiles"}
            or type(value["version"]) is not int
            or value["version"] != 1
            or not isinstance(value["profiles"], list)
            or len(value["profiles"]) > 8
        ):
            raise ValueError("Arquivo de provedores inválido; original preservado.")
        profiles = [profile(item) for item in value["profiles"]]
        ids = {item["id"] for item in profiles}
        if len(ids) != len(profiles) or value["default_id"] not in ids | {""}:
            raise ValueError("Perfis duplicados ou destino padrão inválido.")
        return {**value, "profiles": profiles}

    def publish(self):
        state, detail = (
            CapabilityState.DISABLED,
            "Cloud desativada; nenhum perfil cloud neste projeto.",
        )
        try:
            if any(p["provider"] in CLOUD for p in self._read()["profiles"]):
                state, detail = (
                    CapabilityState.DEGRADED,
                    "Perfis cloud cadastrados; conexão não consultada. Cada envio exige revisão.",
                )
        except (OSError, ValueError, TypeError):
            state, detail = (
                CapabilityState.DEGRADED,
                "Configuração de provedores inválida; revise o arquivo preservado.",
            )
        self.capabilities.publish(CapabilityStatus("cloud_ai", state, detail))

    def snapshot(self):
        return {**self._read(), "project_id": self.project_id}

    def _save(self, value):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(".ai-providers-" + secrets.token_hex(8) + ".tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(value, stream)
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
        self.discard()
        self.publish()

    def discard(self, identifier=None):
        if identifier is not None:
            item = self._pending.pop(identifier, None)
            if item:
                item["request"].clear()
            return
        for item in self._pending.values():
            item["request"].clear()
        self._pending.clear()

    def _expire(self):
        for identifier, item in list(self._pending.items()):
            if item["expires"] <= time.monotonic():
                self._pending.pop(identifier)["request"].clear()

    def prepare(self, action, payload):
        self._expire()
        if action not in {"save", "remove", "default", "test", "chat"} or not isinstance(
            payload, dict
        ):
            raise ValueError("Operação de IA inválida.")
        if len(self._pending) >= 5:
            raise ValueError("Descarte revisões anteriores (limite de cinco).")
        config = self._read()
        identifier = payload.get("profile_id", "")
        selected = next((p for p in config["profiles"] if p["id"] == identifier), None)
        request, preview = {"action": action}, {"action": action}
        if action == "save":
            if identifier and not selected:
                raise ValueError("Perfil inexistente.")
            if not selected and len(config["profiles"]) >= 8:
                raise ValueError("Limite de oito perfis por projeto.")
            selected = profile(
                {
                    "id": identifier or secrets.token_hex(16),
                    **{k: payload.get(k) for k in ("name", "provider", "model", "url")},
                }
            )
            old = next((p for p in config["profiles"] if p["id"] == identifier), None)
            if old and old["provider"] != selected["provider"]:
                raise ValueError("Crie outro perfil para trocar de provedor.")
            key = payload.get("key", "")
            if not isinstance(key, str) or (key and not KEY.fullmatch(key)):
                raise ValueError("Chave inválida.")
            if selected["provider"] not in CLOUD and key:
                raise ValueError("Perfil local não aceita chave.")
            request["key"] = key
            preview["key"] = (
                "substituir no cofre"
                if key
                else "manter chave existente (cloud) / sem chave (local)"
            )
            preview["effect"] = (
                "Salva este perfil no projeto; chave cloud somente no cofre. "
                "Não consulta o provedor."
            )
        elif action == "default":
            if identifier and not selected:
                raise ValueError("Destino padrão inexistente.")
            request["default_id"] = identifier
            preview["effect"] = (
                "Altera somente o destino inicialmente selecionado na conversa; "
                "não autoriza envios."
            )
        elif not selected:
            raise ValueError("Selecione um perfil existente.")
        if action in {"chat", "test"}:
            request["text"] = text(payload.get("text")) if action == "chat" else TEST_TEXT
            preview.update(
                text=request["text"],
                system=SYSTEM,
                max_output_tokens=1024,
                effect="Uma geração de texto; sem histórico, memória, anexos ou ferramentas. "
                + (
                    "Envia ao provedor cloud e pode gerar cobrança. "
                    if selected["provider"] in CLOUD
                    else "Envia ao servidor local selecionado. "
                )
                + "Sem fallback ou repetição automática; "
                "resposta fica no histórico somente ao conversar.",
            )
        if action == "remove":
            preview["effect"] = (
                "Remove o perfil e sua chave do cofre. "
                "Não revoga a chave no provedor nem apaga conversas."
            )
        request["profile"] = selected
        preview.update(
            profile=deepcopy(selected),
            endpoint=endpoint(selected) if selected else "Modo local atual",
        )
        request_id = secrets.token_hex(16)
        digest = signature({"id": request_id, "request": request})
        self._pending[request_id] = {
            "request": request,
            "hash": digest,
            "base": signature(config),
            "expires": time.monotonic() + 300,
        }
        return {
            "request_id": request_id,
            "payload_hash": digest,
            "expires_in": 300,
            "preview": preview,
        }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"]
            != signature({"id": parameters.get("request_id"), "request": item["request"]})
            or item["base"] != signature(self._read())
        ):
            raise ValueError("Revisão expirada, descartada ou configuração alterada.")
        return item

    def summary(self, parameters):
        item = self._draft(parameters)["request"]
        return (
            f"IA revisada: {item['action']}; somente o destino e os dados da prévia. "
            "Sem autorização para outras ações."
        )

    def __call__(self, proposal):
        try:
            if proposal.capability != "ai_providers" or proposal.action != "apply":
                raise ValueError("Operação inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
            request = item["request"]
        except (ValueError, TypeError, KeyError):
            return ExecutionReceipt(
                EffectState.FAILED,
                "Revisão de IA indisponível; prepare outra.",
                {"execution_skipped": True},
            )
        applied = False
        try:
            config, selected, action = self._read(), request["profile"], request["action"]
            if action in {"save", "remove"}:
                if selected["provider"] in CLOUD:
                    self._worker(
                        {
                            "workspace": self.workspace,
                            "profile": selected,
                            "action": "save" if action == "save" else "forget",
                            **({"key": request["key"]} if action == "save" else {}),
                        }
                    )
                    applied = True
                config["profiles"] = [p for p in config["profiles"] if p["id"] != selected["id"]]
                if action == "save":
                    config["profiles"].append(selected)
                elif config["default_id"] == selected["id"]:
                    config["default_id"] = ""
                self._save(config)
            elif action == "default":
                self._save({**config, "default_id": request["default_id"]})
            else:
                output = self._worker(
                    {
                        "workspace": self.workspace,
                        "profile": selected,
                        "action": "generate",
                        "text": request["text"],
                    }
                )
                applied = True
                answer = output.get("text")
                if not isinstance(answer, str) or not answer.strip() or len(answer) > 9500:
                    raise WorkerError(True)
                if action == "chat":
                    self.runtime.process_local_reply(
                        request["text"],
                        f"{LABELS[selected['provider']]} · {selected['model']}\n\n{answer}",
                        kind="cloud_ai" if selected["provider"] in CLOUD else "local_ai",
                    )
                if selected["provider"] in CLOUD:
                    self.capabilities.publish(
                        CapabilityStatus(
                            "cloud_ai",
                            CapabilityState.READY,
                            "Última geração revisada recebeu resposta; "
                            "cada novo envio exige confirmação.",
                        )
                    )
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                "Resposta de IA recebida e registrada na conversa."
                if action == "chat"
                else "Teste de geração recebeu resposta completa."
                if action == "test"
                else "Preferências de IA atualizadas.",
                {"state_verified": True, "kind": action},
            )
        except WorkerError as error:
            applied = applied or error.applied
        except Exception:
            # After a worker reply or a write, an absent receipt must not invite a retry.
            applied = True
        finally:
            request.clear()
        return ExecutionReceipt(
            EffectState.UNCERTAIN if applied else EffectState.FAILED,
            "Resultado indisponível; a operação pode ter ocorrido ou gerado cobrança. "
            "Confira histórico, cofre e provedor antes de repetir. "
            "Sem fallback ou nova tentativa automática."
            if applied
            else "Operação recusada antes do efeito confirmado. Confira chave no cofre, "
            "modelo, servidor e compatibilidade do provedor.",
            {} if applied else {"execution_skipped": True},
        )
