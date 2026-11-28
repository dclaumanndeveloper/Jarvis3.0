"""Foco, caixa de entrada e briefing locais; eventos não autorizam ações."""
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import time

from .project_notebook import ProjectNotebook
from .receipts import EffectState, ExecutionReceipt


class ProductivityHub:
    ACTIONS = {"focus_start", "focus_pause", "focus_resume", "focus_cancel", "inbox_add", "inbox_resolve", "inbox_reopen", "inbox_snooze"}

    def __init__(self, workspace: Path, tasks, *, page_alerts=None, rules=None):
        self.workspace, self.tasks = workspace, tasks
        self.page_alerts = page_alerts
        # ``rules(visible_items) -> derived items``: event-rule suggestions; text only, never actions.
        self.rules = rules
        self.external = None  # phase 16.2: callable returning rule-only items (no inbox entries)
        if not workspace.is_absolute():
            raise ValueError("Workspace deve ser absoluto.")
        self.path = workspace / "productivity.json"

    def read(self):
        if self.path.is_symlink():
            raise ValueError("Arquivo de produtividade inválido.")
        if not self.path.exists():
            return {"version": 1, "focus": None, "items": {}, "decisions": {}}
        if self.path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("Arquivo excede o limite.")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("Formato de produtividade inválido.")
        for key in ("items", "decisions"):
            if not isinstance(data.get(key), dict) or len(data[key]) > 1000:
                raise ValueError("Caixa de entrada inválida.")
        for key, item in data["items"].items():
            if not isinstance(key, str) or not isinstance(item, dict) or any(not isinstance(item.get(k), str) for k in ("id", "title", "body", "kind")):
                raise ValueError("Item inválido.")
        for item in data["decisions"].values():
            if not isinstance(item, dict) or item.get("state") not in {"open", "resolved"} or type(item.get("snoozed_until")) not in (int, float) or not math.isfinite(item["snoozed_until"]) or item["snoozed_until"] < 0:
                raise ValueError("Estado inválido.")
        focus = data.get("focus")
        if focus is not None and (not isinstance(focus, dict) or focus.get("state") not in {"active", "paused", "cancelled"} or any(type(focus.get(k)) not in (int, float) or not math.isfinite(focus[k]) or focus[k] < 0 for k in ("deadline", "remaining", "duration")) or not isinstance(focus.get("title"), str)):
            raise ValueError("Sessão de foco inválida.")
        return data

    def snapshot(self):
        data, now = self.read(), time.time()
        items = dict(data["items"])
        if self.page_alerts is not None:
            items.update((item["id"], item) for item in self.page_alerts())
        for alert in self.tasks.alerts():
            key = hashlib.sha256((alert["id"] + ":" + alert["due_date"]).encode()).hexdigest()[:32]
            items[key] = {"id": key, "title": alert["title"], "body": "Prazo: " + alert["due_date"], "kind": "task", "task_id": alert["id"]}
        visible = []
        for key, item in items.items():
            decision = data["decisions"].get(key, {"state": "open", "snoozed_until": 0})
            visible.append({**item, **decision, "visible": decision["state"] == "open" and decision["snoozed_until"] <= now})
        if self.rules is not None:
            try:
                # Phase 16.2: messages and calendar changes already read only feed rules; they
                # never become inbox items themselves.
                external = []
                if self.external is not None:
                    try:
                        external = [item for item in self.external()[:50] if isinstance(item, dict)]
                    except (OSError, ValueError, TypeError, KeyError):
                        external = []
                derived = self.rules([item for item in visible if item["visible"]] + external)
            except (OSError, ValueError, TypeError, KeyError):
                derived = []  # a broken rule file never hides the rest of the inbox
            for item in derived:
                decision = data["decisions"].get(item["id"], {"state": "open", "snoozed_until": 0})
                visible.append({**item, **decision, "visible": decision["state"] == "open" and decision["snoozed_until"] <= now})
        focus = data["focus"]
        if focus:
            remaining = max(0, math.ceil(focus["deadline"] - now)) if focus["state"] == "active" else math.ceil(focus["remaining"])
            focus = {**focus, "remaining": remaining, "state": "completed" if focus["state"] == "active" and remaining == 0 else focus["state"]}
        notebook = ProjectNotebook(self.workspace).read()
        summary = self.tasks.summary()
        lines = ["Resumo do projeto · " + datetime.now().astimezone().strftime("%d/%m/%Y %H:%M"),
                 f"Tarefas abertas: {summary['open']} · Vencidas: {summary['overdue']} · Hoje: {summary['due_today']} · Próximos 7 dias: {summary['due_next_7_days']}"]
        if notebook["objective"]: lines.append("Objetivo: " + notebook["objective"])
        if notebook["next_step"]: lines.append("Próximo passo: " + notebook["next_step"])
        pending = [item for item in visible if item["visible"]]
        lines.append(f"Caixa de entrada: {len(pending)} pendência(s).")
        lines.extend("• " + item["title"] + ": " + item["body"] for item in pending[:10])
        return {"focus": focus, "items": visible, "digest": "\n".join(lines), "generated_at": now}

    def __call__(self, proposal):
        if proposal.capability != "productivity" or proposal.action not in self.ACTIONS:
            return ExecutionReceipt(EffectState.FAILED, "Proposta inválida.", {"execution_skipped": True})
        try:
            data = self.read()
            parameters, action, now = proposal.parameters, proposal.action, time.time()
            focus = self.snapshot()["focus"]
            if action == "focus_start":
                minutes, title = parameters.get("minutes"), parameters.get("title", "Foco")
                if type(minutes) is not int or not 1 <= minutes <= 240 or not isinstance(title, str) or len(title) > 200:
                    raise ValueError("Duração entre 1 e 240 minutos; título até 200 caracteres.")
                if focus and focus["state"] in {"active", "paused"}:
                    raise ValueError("Encerre a sessão atual antes de iniciar outra.")
                data["focus"] = {"title": title.strip() or "Foco", "state": "active", "duration": minutes * 60, "remaining": minutes * 60, "deadline": now + minutes * 60}
            elif action.startswith("focus_"):
                if not focus or focus["state"] not in {"active", "paused"}:
                    raise ValueError("Nenhuma sessão em andamento.")
                if action == "focus_pause" and focus["state"] == "active":
                    focus["state"] = "paused"
                elif action == "focus_resume" and focus["state"] == "paused":
                    focus.update(state="active", deadline=now + focus["remaining"])
                elif action == "focus_cancel":
                    focus.update(state="cancelled", remaining=0)
                else:
                    raise ValueError("Estado de foco incompatível.")
                data["focus"] = focus
            elif action == "inbox_add":
                title, body = parameters.get("title"), parameters.get("body", "")
                if not isinstance(title, str) or not title.strip() or len(title) > 200 or not isinstance(body, str) or len(body) > 2000 or len(data["items"]) >= 500:
                    raise ValueError("Título até 200 e texto até 2.000 caracteres; limite de 500 itens.")
                data["items"][proposal.id] = {"id": proposal.id, "title": title.strip(), "body": body, "kind": "manual"}
            else:
                identifier = parameters.get("item_id")
                if not any(item["id"] == identifier for item in self.snapshot()["items"]):
                    raise ValueError("Pendência indisponível.")
                if identifier not in data["decisions"] and len(data["decisions"]) >= 1000:
                    raise ValueError("Limite de decisões da caixa atingido.")
                until = 0
                if action == "inbox_snooze":
                    minutes = parameters.get("minutes")
                    if type(minutes) is not int or not 15 <= minutes <= 10080:
                        raise ValueError("Adiamento entre 15 minutos e 7 dias.")
                    until = now + minutes * 60
                data["decisions"][identifier] = {"state": "resolved" if action == "inbox_resolve" else "open", "snoozed_until": until}
            self.workspace.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.path)
        except (ValueError, TypeError, KeyError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.CONFIRMED, "Produtividade atualizada no projeto.", {"state_verified": True})
