"""On-demand operational log monitor and reviewed-only proactive policy.

Reads only counters, states, and timestamps from local project telemetry;
never reads user content from notes/conversations and never spawns background loops.
Every proactive candidate remains a proposal requiring explicit confirmation.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal

REVIEW_TTL = 300
MAX_PENDING_REVIEWS = 3
MAX_TITLE_CHARS = 160
CANDIDATE_IDS = (
    "start_focus_25",
    "inbox_operational_digest",
    "task_review_uncertain",
    "agent_daily_triage",
)


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def _clean_text(value, limit: int, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} deve ser texto.")
    cleaned = value.strip()
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in cleaned):
        raise ValueError(f"{label} contém caracteres de controle inválidos.")
    if not cleaned:
        raise ValueError(f"{label} não pode ficar vazio.")
    if len(cleaned) > limit:
        raise ValueError(f"{label} excede o limite de {limit} caracteres.")
    return cleaned


class ProactiveAssistant:
    """On-demand operational log summary and strictly-reviewed proactive proposals."""

    def __init__(
        self,
        workspace: Path,
        *,
        runtime=None,
        capabilities=None,
        tasks=None,
        productivity=None,
        agenda=None,
        plans=None,
        plugins=None,
        agents=None,
        system_info=None,
        wall_clock=time.time,
        mono=time.monotonic,
    ) -> None:
        self.workspace = Path(workspace)
        self.project_id = self.workspace.name
        self.runtime = runtime
        self.capabilities = capabilities
        self.tasks = tasks
        self.productivity = productivity
        self.agenda = agenda
        self.plans = plans
        self.plugins = plugins
        self.agents = agents
        self.system_info = system_info
        self._clock = wall_clock
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def close(self) -> None:
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._pending.clear()

    def _expire(self) -> None:
        now = self._mono()
        for key, item in list(self._pending.items()):
            if item["expires"] <= now:
                self._pending.pop(key, None)

    def log_monitor(self) -> dict:
        """Read-only summary of operational counts and states; zero user text."""
        now_dt = datetime.fromtimestamp(self._clock(), timezone.utc)
        since_7d = (now_dt - timedelta(days=7)).isoformat()
        since_24h = (now_dt - timedelta(days=1)).isoformat()

        rows_7d = ()
        if self.runtime is not None and hasattr(self.runtime, "_store"):
            try:
                rows_7d = tuple(self.runtime._store.activity_rows(since_7d, limit=2000))
            except Exception:
                rows_7d = ()

        outcomes_7d = Counter(row.outcome for row in rows_7d)
        rows_24h = [row for row in rows_7d if str(row.occurred_at) >= since_24h]
        outcomes_24h = Counter(row.outcome for row in rows_24h)
        cap_counts = Counter(row.capability for row in rows_24h).most_common(5)

        receipt_states_24h: Counter[str] = Counter()
        if self.runtime is not None and hasattr(self.runtime, "recent_activity"):
            try:
                for entry in self.runtime.recent_activity(100):
                    if entry.kind == "receipt" and str(entry.occurred_at) >= since_24h:
                        receipt_states_24h[str(entry.state)] += 1
            except Exception:
                pass

        events_24h = max(len(rows_24h), sum(receipt_states_24h.values()))
        confirmed_24h = max(
            outcomes_24h.get("confirmed", 0), receipt_states_24h.get("confirmed", 0)
        )
        failed_24h = max(outcomes_24h.get("failed", 0), receipt_states_24h.get("failed", 0))
        uncertain_24h = max(
            outcomes_24h.get("uncertain", 0), receipt_states_24h.get("uncertain", 0)
        )

        degraded_caps: list[str] = []
        if self.capabilities is not None:
            try:
                for entry in self.capabilities.snapshot():
                    if entry.state.value in {"degraded", "failed"}:
                        degraded_caps.append(entry.name)
            except Exception:
                pass

        task_summary = {
            "open": 0,
            "overdue": 0,
            "due_today": 0,
            "due_next_7_days": 0,
            "completed": 0,
        }
        if self.tasks is not None:
            try:
                task_summary = dict(self.tasks.summary())
            except Exception:
                pass

        focus_state = "none"
        inbox_pending = 0
        if self.productivity is not None:
            try:
                prod = self.productivity.snapshot()
                focus = prod.get("focus")
                if isinstance(focus, dict):
                    focus_state = str(focus.get("state") or "none")
                inbox_pending = sum(1 for item in prod.get("items", []) if item.get("visible"))
            except Exception:
                pass

        agenda_uncertain = 0
        agenda_due = 0
        if self.agenda is not None:
            try:
                ag = self.agenda.snapshot()
                agenda_uncertain = int(ag.get("uncertain_count") or 0)
                agenda_due = len(ag.get("due") or ())
            except Exception:
                pass

        plans_uncertain = 0
        plans_active = 0
        if self.plans is not None:
            try:
                pl = self.plans.snapshot()
                for plan in pl.get("plans", ()):
                    if plan.get("state") == "active":
                        plans_active += 1
                    plans_uncertain += sum(
                        1 for st in plan.get("steps", ()) if st.get("state") == "uncertain"
                    )
            except Exception:
                pass

        agent_active = 0
        agent_uncertain = 0
        if self.agents is not None:
            try:
                ag_tel = self.agents.status().get("telemetry", {})
                agent_active = int(ag_tel.get("active_sessions") or 0)
                agent_uncertain = int(ag_tel.get("uncertain_steps") or 0)
            except Exception:
                pass

        plugins_approved = 0
        plugins_attention = 0
        if self.plugins is not None:
            try:
                for entry in self.plugins.status().get("plugins", ()):
                    if entry.get("state") == "approved":
                        plugins_approved += 1
                    else:
                        plugins_attention += 1
            except Exception:
                pass

        system_alerts_count = 0
        system_items: list[dict] = []
        if self.system_info is not None:
            try:
                alert_data = self.system_info.alerts()
                system_alerts_count = int(alert_data.get("alerts") or 0)
                for item in alert_data.get("items", ()):
                    system_items.append(
                        {
                            "kind": item.get("kind"),
                            "percent": item.get("percent"),
                            "limit": item.get("limit"),
                            "state": item.get("state"),
                        }
                    )
            except Exception:
                system_items = []

        uncertain_total = uncertain_24h + agenda_uncertain + plans_uncertain + agent_uncertain
        severity = "ok"
        if uncertain_total > 0 or degraded_caps or system_alerts_count > 0:
            severity = "warning"
        elif task_summary.get("overdue", 0) > 0 or failed_24h > 0:
            severity = "attention"

        signals = [
            {
                "id": "audit_24h",
                "label": "Auditoria (24h)",
                "severity": (
                    "warning" if uncertain_24h else ("attention" if failed_24h else "ok")
                ),
                "detail": (
                    f"{events_24h} evento(s): {confirmed_24h} confirmado(s), "
                    f"{failed_24h} falha(s), {uncertain_24h} incerto(s)."
                ),
            },
            {
                "id": "tasks_operational",
                "label": "Tarefas e prazos",
                "severity": "attention" if task_summary.get("overdue", 0) else "ok",
                "detail": (
                    f"{task_summary.get('open', 0)} aberta(s), "
                    f"{task_summary.get('overdue', 0)} vencida(s), "
                    f"{task_summary.get('due_today', 0)} hoje."
                ),
            },
            {
                "id": "execution_health",
                "label": "Agenda, planos e agentes",
                "severity": (
                    "warning" if (agenda_uncertain + plans_uncertain + agent_uncertain) else "ok"
                ),
                "detail": (
                    f"Agenda vencida: {agenda_due} · Planos ativos: {plans_active} · "
                    f"Agentes ativos: {agent_active} · Etapas incertas: "
                    f"{agenda_uncertain + plans_uncertain + agent_uncertain}."
                ),
            },
            {
                "id": "plugins_and_caps",
                "label": "Plugins e capacidades",
                "severity": "warning" if degraded_caps else "ok",
                "detail": (
                    f"Plugins aprovados: {plugins_approved} · Em revisão/outros: "
                    f"{plugins_attention} · Capacidades degradadas: {len(degraded_caps)}."
                ),
            },
        ]
        if system_items:
            signals.append(
                {
                    "id": "system_sample",
                    "label": "Amostra de recursos locais",
                    "severity": "warning" if system_alerts_count else "ok",
                    "detail": ", ".join(
                        f"{it['kind']}: {round(it['percent'])}% ({it['state']})"
                        if it.get("percent") is not None
                        else f"{it['kind']}: indisponível"
                        for it in system_items
                    ),
                }
            )

        return {
            "generated_at": now_dt.isoformat(),
            "mode": "on_demand_metadata_only",
            "background_loops": False,
            "personal_text_read": False,
            "severity": severity,
            "counts": {
                "events_24h": events_24h,
                "events_7d": max(len(rows_7d), events_24h),
                "confirmed_24h": confirmed_24h,
                "failed_24h": failed_24h,
                "uncertain_24h": uncertain_24h,
                "confirmed_7d": max(outcomes_7d.get("confirmed", 0), confirmed_24h),
                "uncertain_total": uncertain_total,
                "tasks_open": task_summary.get("open", 0),
                "tasks_overdue": task_summary.get("overdue", 0),
                "tasks_due_today": task_summary.get("due_today", 0),
                "inbox_pending": inbox_pending,
                "focus_state": focus_state,
                "agenda_due": agenda_due,
                "plans_active": plans_active,
                "agent_active": agent_active,
                "plugins_approved": plugins_approved,
                "plugins_attention": plugins_attention,
                "degraded_capabilities": degraded_caps,
                "system_alerts": system_alerts_count,
                "top_capabilities_24h": [
                    {"capability": name, "count": count} for name, count in cap_counts
                ],
            },
            "signals": signals,
        }

    def _digest_body(self, monitor: dict) -> str:
        c = monitor["counts"]
        lines = [
            f"Severidade: {monitor['severity']} · Eventos 24h: {c['events_24h']} "
            f"(falhas: {c['failed_24h']}, incertos: {c['uncertain_total']})",
            f"Tarefas: {c['tasks_open']} abertas, {c['tasks_overdue']} vencidas, "
            f"{c['tasks_due_today']} hoje · Pendências caixa: {c['inbox_pending']}",
            f"Agenda vencida: {c['agenda_due']} · Planos ativos: {c['plans_active']} · "
            f"Agentes ativos: {c['agent_active']}",
            f"Plugins aprovados: {c['plugins_approved']} · Degradadas: "
            f"{', '.join(c['degraded_capabilities']) or 'nenhuma'}",
        ]
        return "\n".join(lines)[:1800]

    def candidates(self, monitor: dict | None = None) -> list[dict]:
        """Build reviewed-only proactive candidates from local metadata."""
        m = monitor or self.log_monitor()
        c = m["counts"]
        focus_busy = c["focus_state"] in {"active", "paused"}
        has_work = c["tasks_open"] > 0 or c["inbox_pending"] > 0 or c["agenda_due"] > 0
        has_risk = (
            c["uncertain_total"] > 0
            or bool(c["degraded_capabilities"])
            or c["system_alerts"] > 0
            or c["failed_24h"] > 0
        )

        items = [
            {
                "id": "inbox_operational_digest",
                "title": "Registrar resumo operacional na caixa de produtividade",
                "why": (
                    f"{c['events_24h']} eventos em 24h, {c['tasks_overdue']} tarefa(s) vencida(s), "
                    f"{c['uncertain_total']} pendência(s) incerta(s)."
                ),
                "target_capability": "productivity",
                "target_action": "inbox_add",
                "priority": "alta" if has_risk else "media",
                "eligible": self.productivity is not None,
                "blocked_reason": (
                    "" if self.productivity is not None else "Produtividade indisponível."
                ),
                "requires_confirmation": True,
                "auto_executed": False,
            },
            {
                "id": "start_focus_25",
                "title": "Iniciar bloco de foco de 25 minutos",
                "why": (
                    "Já existe um bloco de foco ativo ou pausado."
                    if focus_busy
                    else (
                        f"Há {c['tasks_open']} tarefa(s) aberta(s) e {c['inbox_pending']} "
                        "pendência(s) na caixa."
                        if has_work
                        else "Organizar o próximo ciclo de trabalho sem interrupções."
                    )
                ),
                "target_capability": "productivity",
                "target_action": "focus_start",
                "priority": "alta" if (has_work and not focus_busy) else "baixa",
                "eligible": self.productivity is not None and not focus_busy,
                "blocked_reason": (
                    "Sessão de foco já ativa ou pausada."
                    if focus_busy
                    else ("" if self.productivity is not None else "Produtividade indisponível.")
                ),
                "requires_confirmation": True,
                "auto_executed": False,
            },
            {
                "id": "task_review_uncertain",
                "title": (
                    "Criar tarefa para revisar falhas e resultados incertos"
                    if has_risk
                    else "Criar tarefa de revisão operacional do projeto"
                ),
                "why": (
                    f"{c['uncertain_total']} incerto(s), {c['failed_24h']} falha(s), "
                    f"{len(c['degraded_capabilities'])} capacidade(s) degradada(s)."
                    if has_risk
                    else "Nenhum incidente crítico; checklist preventivo sob demanda."
                ),
                "target_capability": "tasks",
                "target_action": "create",
                "priority": "alta" if has_risk else "baixa",
                "eligible": self.tasks is not None,
                "blocked_reason": "" if self.tasks is not None else "Tarefas indisponíveis.",
                "requires_confirmation": True,
                "auto_executed": False,
            },
            {
                "id": "agent_daily_triage",
                "title": "Preparar agente revisado de triagem operacional (2 passos)",
                "why": (
                    "Cria sessão de agente revisado com checkpoint na nota + tarefa de "
                    "acompanhamento; cada passo continua exigindo confirmação individual."
                ),
                "target_capability": "agents",
                "target_action": "create_session",
                "priority": "media" if (has_work or has_risk) else "baixa",
                "eligible": self.agents is not None,
                "blocked_reason": "" if self.agents is not None else "Agentes indisponíveis.",
                "requires_confirmation": True,
                "auto_executed": False,
            },
        ]
        order = {"alta": 0, "media": 1, "baixa": 2}
        items.sort(key=lambda item: (0 if item["eligible"] else 1, order[item["priority"]]))
        return items

    def status(self) -> dict:
        with self._lock:
            self._expire()
            pending = len(self._pending)
        monitor = self.log_monitor()
        candidates = self.candidates(monitor)
        return {
            "project_id": self.project_id,
            "mode": "reviewed_proposals_only",
            "background_loops": False,
            "pending_reviews": pending,
            "max_pending_reviews": MAX_PENDING_REVIEWS,
            "log_monitor": monitor,
            "candidates": candidates,
            "policy_notes": [
                "O monitor de logs lê somente contadores, estados e horários sob consulta.",
                "Nenhum conteúdo pessoal de notas ou conversas é inspecionado.",
                "Nenhuma sugestão proativa é executada sem proposta e clique único.",
            ],
        }

    def _validate_candidate(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("Payload inválido para política proativa.")
        unknown = set(payload) - {"action", "project_id", "candidate_id", "title"}
        if unknown:
            raise ValueError(f"Campos não suportados: {', '.join(sorted(unknown))}.")
        if payload.get("action", "apply_candidate") != "apply_candidate":
            raise ValueError("Ação proativa inválida.")
        candidate_id = payload.get("candidate_id")
        if candidate_id not in CANDIDATE_IDS:
            raise ValueError("Candidato proativo desconhecido.")
        title_override = payload.get("title")
        if title_override is not None:
            title_override = _clean_text(title_override, MAX_TITLE_CHARS, "Título da sugestão")

        monitor = self.log_monitor()
        selected = next(
            (item for item in self.candidates(monitor) if item["id"] == candidate_id),
            None,
        )
        if selected is None:
            raise ValueError("Candidato proativo indisponível.")
        if not selected["eligible"]:
            raise ValueError(selected["blocked_reason"] or "Sugestão indisponível agora.")
        digest_body = self._digest_body(monitor)
        default_titles = {
            "start_focus_25": "Foco operacional (25 min)",
            "inbox_operational_digest": "Resumo operacional dos logs",
            "task_review_uncertain": (
                "Revisar eventos incertos e falhas operacionais"
                if (
                    monitor["counts"]["uncertain_total"] > 0
                    or monitor["counts"]["failed_24h"] > 0
                )
                else "Revisão operacional do projeto"
            ),
            "agent_daily_triage": "Triagem operacional revisada",
        }
        title = title_override or default_titles[candidate_id]
        return {
            "candidate_id": candidate_id,
            "title": title,
            "target_capability": selected["target_capability"],
            "target_action": selected["target_action"],
            "digest_body": digest_body,
            "severity": monitor["severity"],
            "counts_snapshot": monitor["counts"],
        }

    def preview(self, payload: dict) -> dict:
        plan = self._validate_candidate(payload)
        return {
            "preview": {
                "candidate_id": plan["candidate_id"],
                "title": plan["title"],
                "target": f"{plan['target_capability']}:{plan['target_action']}",
                "severity": plan["severity"],
                "digest_body": plan["digest_body"],
                "requires_confirmation": True,
            }
        }

    def prepare(self, action: str, payload: dict) -> dict:
        if action != "apply_candidate":
            raise ValueError("Ação proativa inválida.")
        plan = self._validate_candidate(payload)
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING_REVIEWS:
                raise ValueError("Limite de revisões proativas pendentes atingido.")
            req_id = secrets.token_hex(16)
            req_payload = {
                "action": "apply_candidate",
                "candidate_id": plan["candidate_id"],
                "title": plan["title"],
                "digest_body": plan["digest_body"],
            }
            payload_hash = _digest(req_payload)
            summary = (
                f"Aplicar sugestão proativa “{plan['title']}” em "
                f"{plan['target_capability']}:{plan['target_action']}. "
                "Execução exclusivamente sob confirmação por clique."
            )
            self._pending[req_id] = {
                "payload": req_payload,
                "hash": payload_hash,
                "summary": summary,
                "expires": self._mono() + REVIEW_TTL,
            }
        return {
            "request_id": req_id,
            "payload_hash": payload_hash,
            "expires_in": REVIEW_TTL,
            "summary": summary,
            "preview": {
                "candidate_id": plan["candidate_id"],
                "title": plan["title"],
                "target": f"{plan['target_capability']}:{plan['target_action']}",
                "severity": plan["severity"],
                "digest_body": plan["digest_body"],
            },
        }

    def _draft(self, parameters: dict) -> dict:
        if not isinstance(parameters, dict):
            raise ValueError("Revisão proativa expirada, descartada ou inválida.")
        req_id = parameters.get("request_id")
        payload_hash = parameters.get("payload_hash")
        if not isinstance(req_id, str) or not isinstance(payload_hash, str):
            raise ValueError("Revisão proativa expirada, descartada ou inválida.")
        with self._lock:
            self._expire()
            entry = self._pending.get(req_id)
            if not entry or entry["hash"] != payload_hash:
                raise ValueError("Revisão proativa expirada, descartada ou inválida.")
            return deepcopy(entry)

    def action(self, parameters: dict) -> str:
        return self._draft(parameters)["payload"]["action"]

    def summary(self, parameters: dict) -> str:
        return self._draft(parameters)["summary"]

    def discard(self, payload: dict | None = None) -> dict:
        if payload is None or payload == {}:
            with self._lock:
                removed = len(self._pending)
                self._pending.clear()
            return {"discarded": removed > 0, "cleared": removed}
        if not isinstance(payload, dict) or not isinstance(payload.get("request_id"), str):
            raise ValueError("Informe request_id para descartar.")
        with self._lock:
            removed = self._pending.pop(payload["request_id"], None) is not None
        return {"discarded": removed}

    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt:
        skipped = {"execution_skipped": True}
        if proposal.capability != "proactive" or proposal.action != "apply_candidate":
            return ExecutionReceipt(EffectState.FAILED, "Proposta proativa inválida.", skipped)
        req_id = proposal.parameters.get("request_id")
        payload_hash = proposal.parameters.get("payload_hash")
        if not isinstance(req_id, str) or not isinstance(payload_hash, str):
            return ExecutionReceipt(EffectState.FAILED, "Revisão proativa incompleta.", skipped)
        with self._lock:
            self._expire()
            entry = self._pending.get(req_id)
            if not entry or entry["hash"] != payload_hash:
                return ExecutionReceipt(
                    EffectState.FAILED, "Revisão proativa expirada, consumida ou inválida.", skipped
                )
            self._pending.pop(req_id, None)
            req = deepcopy(entry["payload"])

        try:
            cid = req["candidate_id"]
            if cid == "start_focus_25":
                if self.productivity is None:
                    return ExecutionReceipt(
                        EffectState.FAILED, "Produtividade indisponível.", skipped
                    )
                return self.productivity(
                    ActionProposal(
                        "productivity",
                        "focus_start",
                        {"title": req["title"], "minutes": 25},
                        f"Sugestão proativa revisada: {req['title']}",
                        id=proposal.id,
                    )
                )
            if cid == "inbox_operational_digest":
                if self.productivity is None:
                    return ExecutionReceipt(
                        EffectState.FAILED, "Produtividade indisponível.", skipped
                    )
                return self.productivity(
                    ActionProposal(
                        "productivity",
                        "inbox_add",
                        {"title": req["title"], "body": req["digest_body"]},
                        f"Resumo operacional revisado: {req['title']}",
                        id=proposal.id,
                    )
                )
            if cid == "task_review_uncertain":
                if self.tasks is None:
                    return ExecutionReceipt(EffectState.FAILED, "Tarefas indisponíveis.", skipped)
                return self.tasks(
                    ActionProposal(
                        "tasks",
                        "create",
                        {"title": req["title"], "due_date": None},
                        f"Tarefa proativa revisada: {req['title']}",
                        id=proposal.id,
                    )
                )
            if cid == "agent_daily_triage":
                if self.agents is None:
                    return ExecutionReceipt(EffectState.FAILED, "Agentes indisponíveis.", skipped)
                session_payload = {
                    "title": req["title"],
                    "goal": "Registrar diagnóstico operacional e criar pendência de acompanhamento",
                    "mode": "project_workflow",
                    "max_steps": 2,
                    "time_budget_minutes": 15,
                    "steps": [
                        {
                            "kind": "checkpoint_note",
                            "title": "Registrar diagnóstico operacional",
                            "parameters": {"content": req["digest_body"]},
                        },
                        {
                            "kind": "create_task",
                            "title": "Revisar diagnóstico operacional",
                            "parameters": {"title": "Revisar diagnóstico operacional"},
                        },
                    ],
                }
                review = self.agents.prepare("create_session", session_payload)
                return self.agents(
                    ActionProposal(
                        "agents",
                        "create_session",
                        {
                            "request_id": review["request_id"],
                            "payload_hash": review["payload_hash"],
                        },
                        f"Agente de triagem proativa: {req['title']}",
                        id=proposal.id,
                    )
                )
            return ExecutionReceipt(EffectState.FAILED, "Candidato proativo inválido.", skipped)
        except Exception as exc:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                f"Sugestão interrompida ({type(exc).__name__}); efeito incerto sem repetição.",
                {},
            )
