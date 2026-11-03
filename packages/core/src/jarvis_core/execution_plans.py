"""Planos MCP lineares revisados; nunca avançam ou repetem por conta própria."""
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
from threading import RLock
import time

from .mcp import fingerprint
from .receipts import EffectState, ExecutionReceipt


class ExecutionPlans:
    def __init__(self, workspace: Path, mcp):
        self.path, self.mcp = workspace / "plans.json", mcp
        self._lock, self._drafts = RLock(), {}

    def read(self):
        if self.path.is_symlink(): raise ValueError("Arquivo de planos inválido.")
        if not self.path.exists(): return {"version": 1, "plans": []}
        if self.path.stat().st_size > 2 * 1024 * 1024: raise ValueError("Planos excedem 2 MiB.")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("plans"), list) or len(data["plans"]) > 50:
            raise ValueError("Arquivo de planos inválido.")
        ids = set()
        for plan in data["plans"]:
            if not isinstance(plan, dict) or not isinstance(plan.get("id"), str) or plan["id"] in ids or not isinstance(plan.get("title"), str) or len(plan["title"]) > 200 or plan.get("state") not in {"active", "paused", "cancelled", "completed"} or type(plan.get("revision")) is not int or plan["revision"] < 1 or not isinstance(plan.get("steps"), list) or not 1 <= len(plan["steps"]) <= 20:
                raise ValueError("Plano inválido.")
            ids.add(plan["id"])
            steps = set()
            for step in plan["steps"]:
                if not isinstance(step, dict) or not isinstance(step.get("id"), str) or step["id"] in steps or step.get("state") not in {"pending", "running", "responded", "uncertain", "reviewed"} or not isinstance(step.get("server"), str) or not isinstance(step.get("tool"), str) or not isinstance(step.get("arguments"), dict) or not isinstance(step.get("binding"), dict) or not isinstance(step.get("note", ""), str):
                    raise ValueError("Etapa inválida.")
                if len(json.dumps(step["arguments"], allow_nan=False).encode()) > 32000:
                    raise ValueError("Argumentos de etapa excessivos.")
                steps.add(step["id"])
        return data

    def _write(self, data):
        text = json.dumps(data, ensure_ascii=False, allow_nan=False)
        if len(text.encode()) > 2 * 1024 * 1024: raise ValueError("Limite de 2 MiB de planos; nenhum plano foi descartado.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        if self.path.is_symlink() or temporary.is_symlink(): raise ValueError("Arquivo de planos inválido.")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(self.path)

    def snapshot(self):
        with self._lock: return self.read()

    @staticmethod
    def _find(data, identifier):
        plan = next((item for item in data["plans"] if item["id"] == identifier), None)
        if plan is None: raise ValueError("Plano não encontrado neste projeto.")
        return plan

    def prepare_creation(self, title, steps):
        if not isinstance(title, str) or not title.strip() or len(title) > 200 or not isinstance(steps, list) or not 1 <= len(steps) <= 20:
            raise ValueError("Título até 200 caracteres e de 1 a 20 etapas MCP.")
        if len(json.dumps(steps, allow_nan=False).encode()) > 48000:
            raise ValueError("Etapas do plano excedem 48 KB.")
        prepared, definitions = [], {}
        for step in steps:
            if not isinstance(step, dict) or set(step) - {"server", "tool", "arguments"} or not isinstance(step.get("arguments"), dict) or len(json.dumps(step["arguments"], allow_nan=False).encode()) > 32000:
                raise ValueError("Cada etapa exige server, tool e arguments (objeto de até 32 KB).")
            if not isinstance(step.get("server"), str) or not isinstance(step.get("tool"), str): raise ValueError("Servidor e ferramenta devem ser textos.")
            key = (step["server"], step["tool"])
            if key not in definitions: definitions[key] = self.mcp.definition(*key)[0]
            binding = definitions[key]
            prepared.append({"id": secrets.token_hex(16), "server": step["server"], "tool": step["tool"], "arguments": json.loads(json.dumps(step["arguments"], allow_nan=False)), "binding": binding, "state": "pending", "note": ""})
        with self._lock:
            self._drafts = {key: draft for key, draft in self._drafts.items() if draft["expires"] > time.monotonic()}
            if len(self._drafts) >= 10: raise ValueError("Limite de rascunhos; descarte revisões ou aguarde cinco minutos.")
            identifier = secrets.token_hex(16)
            candidate = {"title": title.strip(), "steps": prepared}
            self._drafts[identifier] = {"value": candidate, "expires": time.monotonic() + 300}
            return {"draft_id": identifier, "draft_hash": fingerprint(candidate)}

    def prepare_step(self, identifier, revision):
        if type(revision) is not int: raise ValueError("Revisão de plano inválida.")
        with self._lock:
            plan = self._find(self.read(), identifier)
            if plan["revision"] != revision or plan["state"] != "active": raise ValueError("Plano mudou ou não está ativo. Atualize antes de revisar.")
            step = next((item for item in plan["steps"] if item["state"] != "reviewed"), None)
            if step is None or step["state"] != "pending": raise ValueError("Revise o resultado anterior antes de preparar outra etapa.")
            step = json.loads(json.dumps(step))
            reference = {"plan_id": identifier, "revision": revision, "step_id": step["id"]}
        if self.mcp.definition(step["server"], step["tool"])[0] != step["binding"]:
            raise ValueError("Servidor, executável ou schema mudou desde a criação do plano. Crie um novo plano revisado; o antigo não será executado com novos vínculos.")
        parameters = self.mcp.prepare_call(step["server"], step["tool"], step["arguments"], reference)
        if parameters["binding"] != step["binding"]: raise ValueError("Vínculo mudou durante a preparação.")
        return parameters

    def reserve(self, reference, call_id):
        with self._lock:
            data = self.read()
            plan = self._find(data, reference["plan_id"])
            step = next((item for item in plan["steps"] if item["state"] != "reviewed"), None)
            if plan["state"] != "active" or plan["revision"] != reference["revision"] or not step or step["id"] != reference["step_id"] or step["state"] != "pending":
                raise ValueError("Etapa mudou, já foi iniciada ou não está autorizável. Não repetir.")
            step.update(state="running", call_id=call_id)
            plan["revision"] += 1
            self._write(data)  # Durable intent precedes even starting the server process.

    def finish(self, call_id, state):
        with self._lock:
            data = self.read()
            for plan in data["plans"]:
                for step in plan["steps"]:
                    if step.get("call_id") == call_id and step["state"] == "running":
                        step["state"] = "responded" if state == "responded" else "uncertain"
                        plan["revision"] += 1
                        self._write(data)
                        return

    def recover(self):
        with self._lock:
            self._drafts.clear()
            data, changed = self.read(), False
            for plan in data["plans"]:
                interrupted = [step for step in plan["steps"] if step["state"] == "running"]
                for step in interrupted:
                    step.update(state="uncertain", note="Interrupção detectada. Confira efeitos; esta etapa não será repetida automaticamente.")
                if interrupted:
                    plan["revision"] += 1
                    changed = True
            if changed: self._write(data)

    def discard_drafts(self):
        with self._lock: self._drafts.clear()

    def __call__(self, proposal):
        if proposal.capability != "plans" or proposal.action not in {"create", "pause", "resume", "cancel", "review"}:
            return ExecutionReceipt(EffectState.FAILED, "Ação de plano inválida.", {"execution_skipped": True})
        cancelled_calls = []
        try:
            with self._lock:
                data, parameters = self.read(), proposal.parameters
                if proposal.action == "create":
                    draft = self._drafts.pop(parameters.get("draft_id"), None)
                    if not draft or draft["expires"] <= time.monotonic() or fingerprint(draft["value"]) != parameters.get("draft_hash"):
                        raise ValueError("Rascunho expirou ou foi descartado; faça nova revisão.")
                    if len(data["plans"]) >= 50: raise ValueError("Limite de 50 planos; nenhum histórico será descartado.")
                    data["plans"].append({"id": proposal.id, **draft["value"], "state": "active", "revision": 1, "created_at": datetime.now(timezone.utc).isoformat()})
                else:
                    plan = self._find(data, parameters.get("plan_id"))
                    if type(parameters.get("revision")) is not int or plan["revision"] != parameters.get("revision"): raise ValueError("Plano mudou desde a revisão. Atualize e prepare nova proposta.")
                    if proposal.action == "review":
                        step = next((item for item in plan["steps"] if item["id"] == parameters.get("step_id")), None)
                        note = parameters.get("note")
                        if not step or step["state"] not in {"responded", "uncertain"} or not isinstance(note, str) or not note.strip() or len(note) > 1000:
                            raise ValueError("Revise uma etapa respondida/incerta com nota de até 1.000 caracteres.")
                        step.update(state="reviewed", note=note.strip())
                        if plan["state"] != "cancelled" and all(item["state"] == "reviewed" for item in plan["steps"]): plan["state"] = "completed"
                    elif proposal.action == "pause" and plan["state"] == "active": plan["state"] = "paused"
                    elif proposal.action == "resume" and plan["state"] == "paused": plan["state"] = "active"
                    elif proposal.action == "cancel" and plan["state"] in {"active", "paused"}:
                        plan["state"] = "cancelled"
                        cancelled_calls = [step.get("call_id") for step in plan["steps"] if step["state"] == "running"]
                    else: raise ValueError("Transição de plano inválida.")
                    plan["revision"] += 1
                self._write(data)
            for call_id in cancelled_calls: self.mcp.cancel_call(call_id)
        except (ValueError, TypeError, KeyError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.CONFIRMED, "Estado/revisão do plano registrado. Não comprova efeitos externos e não inicia a próxima etapa. Cancelamento não desfaz ações já realizadas.", {"state_verified": True})
