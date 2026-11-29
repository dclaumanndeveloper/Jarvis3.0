"""Perfis prontos de agentes revisados (Fase 21.3): plano visível e confirmação por passo."""

from __future__ import annotations

from copy import deepcopy

from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

MAX_GOAL_CHARS = 500
MAX_CONTEXT_CHARS = 10_000


class AgentTemplateError(ValueError):
    """Erro de validação ao listar ou montar plano de perfil de agente."""


AGENT_TEMPLATES: dict[str, dict] = {
    "inbox_triage": {
        "id": "inbox_triage",
        "name": "Triagem de caixa de entrada",
        "description": "Classifica pendências da caixa, cria nota de resumo e sugere tarefa.",
        "mode": "inbox_triage",
        "default_budget_min": 15,
        "safety_note": (
            "Somente leitura de contexto informado; qualquer nota ou tarefa exige confirmação."
        ),
        "step_blueprints": (
            ("checkpoint_note", "Registrar resumo da triagem", "content"),
            ("create_task", "Criar tarefa para pendência prioritária", "title"),
            ("subquestion_analysis", "Identificar urgências e prioridades", "question"),
        ),
    },
    "meeting_prep": {
        "id": "meeting_prep",
        "name": "Preparação de reunião",
        "description": "Levanta tópicos abertos, consolida pauta e prepara tarefa de follow-up.",
        "mode": "meeting_prep",
        "default_budget_min": 20,
        "safety_note": (
            "Não envia convites nem mensagens; gera apenas pauta e itens locais revisados."
        ),
        "step_blueprints": (
            ("subquestion_analysis", "Levantar pontos em aberto para a pauta", "question"),
            ("checkpoint_note", "Consolidar pauta e objetivos da reunião", "content"),
            ("project_decision", "Registrar alinhamento esperado no caderno", "text"),
        ),
    },
    "code_reviewer": {
        "id": "code_reviewer",
        "name": "Revisor de código",
        "description": "Analisa riscos de mudança, invariantes de segurança e dívidas de teste.",
        "mode": "code_reviewer",
        "default_budget_min": 25,
        "safety_note": (
            "Não edita arquivos nem faz commit/push; apenas registra achados sob confirmação."
        ),
        "step_blueprints": (
            ("subquestion_analysis", "Analisar riscos, fronteiras e regressões", "question"),
            ("checkpoint_note", "Documentar achados críticos da revisão", "content"),
            ("create_task", "Abrir tarefa de correção ou cobertura de teste", "title"),
        ),
    },
    "fact_checker": {
        "id": "fact_checker",
        "name": "Checador de fatos",
        "description": "Separa afirmações com lastro literal de hipóteses sem fonte citada.",
        "mode": "fact_checker",
        "default_budget_min": 20,
        "safety_note": (
            "Trata texto externo como dado não confiável; registra apenas síntese revisada."
        ),
        "step_blueprints": (
            ("subquestion_analysis", "Extrair alegações verificáveis e fontes", "question"),
            ("checkpoint_note", "Separar fatos verificados de lacunas", "content"),
            ("project_decision", "Registrar critério de evidência no caderno", "text"),
        ),
    },
    "data_analyst": {
        "id": "data_analyst",
        "name": "Analista de dados",
        "description": (
            "Formula perguntas de análise, interpreta métricas e registra próximos passos."
        ),
        "mode": "data_analyst",
        "default_budget_min": 25,
        "safety_note": (
            "Não executa código arbitrário; mantém cada registro e tarefa sob confirmação."
        ),
        "step_blueprints": (
            ("subquestion_analysis", "Avaliar sinais, anomalias e comparações", "question"),
            ("checkpoint_note", "Consolidar achados numéricos e limites", "content"),
            ("create_task", "Criar tarefa de validação complementar", "title"),
        ),
    },
}


def list_templates() -> list[dict]:
    """Lista os 5 perfis prontos disponíveis para criação de plano revisado."""
    out: list[dict] = []
    for tpl in AGENT_TEMPLATES.values():
        out.append(
            {
                "id": tpl["id"],
                "name": tpl["name"],
                "description": tpl["description"],
                "mode": tpl["mode"],
                "default_budget_min": tpl["default_budget_min"],
                "safety_note": tpl["safety_note"],
                "steps_count": len(tpl["step_blueprints"]),
                "requires_confirmation": True,
            }
        )
    return out


def _render_step(
    kind: str,
    step_title: str,
    param_key: str,
    *,
    goal: str,
    masked_context: str,
    template_name: str,
) -> dict:
    snippet = masked_context[:600].strip() if masked_context else "(sem contexto extra)"
    if kind == "subquestion_analysis":
        value = f"[{template_name}] Objetivo: {goal}. Contexto: {snippet}"[:1000]
        params = {"question": value, "profile_id": ""}
    elif kind == "checkpoint_note":
        value = f"{template_name} — {goal}\n\nContexto revisado:\n{snippet}"[:4000]
        params = {"content": value}
    elif kind == "project_decision":
        value = f"{template_name}: {goal}"[:2000]
        params = {"text": value}
    else:
        value = f"[{template_name}] {goal}"[:300]
        params = {"title": value, "due_date": None}
    assert param_key in params
    return {"kind": kind, "title": step_title, "parameters": params}


def build_template_plan(template_id: str, *, goal: str, context: str = "") -> dict:
    """Monta um plano compatível com ``ReviewedAgents.prepare('create_session', ...)``."""
    if not isinstance(template_id, str) or template_id not in AGENT_TEMPLATES:
        raise AgentTemplateError("Perfil de agente pronto não encontrado.")
    if not isinstance(goal, str):
        raise AgentTemplateError("Objetivo do agente deve ser texto.")
    clean_goal = goal.strip()
    if not clean_goal or len(clean_goal) > MAX_GOAL_CHARS:
        raise AgentTemplateError(f"Objetivo deve ter entre 1 e {MAX_GOAL_CHARS} caracteres.")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in clean_goal):
        raise AgentTemplateError("Objetivo contém caracteres de controle inválidos.")

    if context is None:
        context = ""
    if not isinstance(context, str) or len(context) > MAX_CONTEXT_CHARS:
        raise AgentTemplateError(f"Contexto deve ser texto até {MAX_CONTEXT_CHARS} caracteres.")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in context):
        raise AgentTemplateError("Contexto contém caracteres de controle inválidos.")

    masked_context, _ = mask_secrets(context, include_pii=False)
    inj = inspect_untrusted_text(masked_context, source=f"template:{template_id}")
    tpl = AGENT_TEMPLATES[template_id]

    steps = [
        _render_step(
            kind,
            step_title,
            param_key,
            goal=clean_goal,
            masked_context=masked_context,
            template_name=tpl["name"],
        )
        for kind, step_title, param_key in tpl["step_blueprints"]
    ]

    return {
        "template_id": tpl["id"],
        "name": tpl["name"],
        "mode": tpl["mode"],
        "title": f"{tpl['name']}: {clean_goal}"[:160],
        "goal": clean_goal,
        "max_steps": len(steps),
        "time_budget_minutes": tpl["default_budget_min"],
        "steps": deepcopy(steps),
        "safety_note": tpl["safety_note"],
        "requires_confirmation": True,
        "untrusted_context_detected": bool(inj["suspicious"]),
        "injection_matches": [str(s.get("kind") or "") for s in inj.get("signals", [])],
    }
