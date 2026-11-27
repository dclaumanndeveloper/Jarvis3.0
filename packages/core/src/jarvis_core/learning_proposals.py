"""Proposed preference learning, gap plugin skeleton drafts, and reviewed AI plugin selection.

Every suggestion stays a draft or proposal requiring explicit single-use confirmation:
- Identity/preference updates delegate to IdentityStore with base_sha concurrency check.
- Gap plugin templates write only non-executable skeletons into plugin_drafts/.
- Plugin ranking, AI suggestion (untrusted data), and execution accept ONLY hash-approved plugins.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from . import ai_protocol, edit_model
from . import identity as identity_mod
from .meeting_worker import run_cloud_worker
from .ollama import OllamaClient, OllamaError
from .plugins import PluginError, validate_arguments
from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal

REVIEW_TTL = 300
MAX_PENDING_REVIEWS = 3
MAX_GOAL_CHARS = 600
PLUGIN_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

GAP_TEMPLATES = {
    "resumo_agenda": {
        "file": "resumo_agenda",
        "gap_reason": "Organizar compromissos locais sem alterar a agenda original.",
        "manifest": {
            "name": "Resumo da Agenda",
            "version": "0.1.0",
            "description": "Esqueleto para formatar compromissos locais.",
            "author": "Você (rascunho)",
            "permissions": [],
            "commands": [
                {
                    "name": "formatar",
                    "description": "Formata itens enviados como argumento.",
                    "parameters": [
                        {
                            "name": "titulo",
                            "type": "str",
                            "required": True,
                            "description": "Título do resumo a gerar.",
                        }
                    ],
                }
            ],
        },
    },
    "exportador_notas": {
        "file": "exportador_notas",
        "gap_reason": "Consolidar trechos de texto passados explicitamente como argumentos.",
        "manifest": {
            "name": "Exportador de Notas",
            "version": "0.1.0",
            "description": "Esqueleto local sem acesso implícito às notas.",
            "author": "Você (rascunho)",
            "permissions": [],
            "commands": [
                {
                    "name": "formatar_markdown",
                    "description": "Monta bloco Markdown a partir do texto informado.",
                    "parameters": [
                        {
                            "name": "conteudo",
                            "type": "str",
                            "required": True,
                            "description": "Texto revisado para formatação.",
                        }
                    ],
                }
            ],
        },
    },
    "validador_local": {
        "file": "validador_local",
        "gap_reason": "Checagem determinística sob consulta em projeto local.",
        "manifest": {
            "name": "Validador Local",
            "version": "0.1.0",
            "description": "Esqueleto de checagem determinística sem rede.",
            "author": "Você (rascunho)",
            "permissions": [],
            "commands": [
                {
                    "name": "verificar",
                    "description": "Executa verificação configurada nos argumentos.",
                    "parameters": [
                        {
                            "name": "alvo",
                            "type": "str",
                            "required": True,
                            "description": "Identificador textual do alvo.",
                        }
                    ],
                }
            ],
        },
    },
}


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def _clean_text(value, limit: int, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} deve ser texto.")
    cleaned = value.strip()
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in cleaned):
        raise ValueError(f"{label} contém caracteres de controle inválidos.")
    if not allow_empty and not cleaned:
        raise ValueError(f"{label} não pode ficar vazio.")
    if len(cleaned) > limit:
        raise ValueError(f"{label} excede o limite de {limit} caracteres.")
    return cleaned


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9_áàâãéêíóôõúç]+", text.casefold()) if len(t) >= 2}


class _CloudSuggestionError(RuntimeError):
    def __init__(self, message: str, *, uncertain: bool, pre_send: bool):
        super().__init__(message)
        self.uncertain = uncertain
        self.pre_send = pre_send


class LearningProposals:
    """Proposed preference learning, plugin gap drafts, and approved AI plugin calls."""

    def __init__(
        self,
        data_dir: Path,
        *,
        runtime=None,
        identity=None,
        plugins=None,
        local_ai=None,
        profiles=None,
        ai_workspace=None,
        cloud_worker=None,
        wall_clock=time.time,
        mono=time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.runtime = runtime
        self.identity = identity
        self.plugins = plugins
        self.local_ai = local_ai
        self.profiles = profiles
        self.ai_workspace = ai_workspace
        self.cloud_worker = cloud_worker or run_cloud_worker
        self._clock = wall_clock
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}
        self._drafted_call: dict | None = None

    def reset(self) -> None:
        with self._lock:
            self._pending.clear()
            self._drafted_call = None

    close = reset

    def _expire(self) -> None:
        now = self._mono()
        for key, item in list(self._pending.items()):
            if item["expires"] <= now:
                self._pending.pop(key, None)

    def _seal(self, request: dict, preview: dict, summary: str) -> dict:
        self._expire()
        if len(self._pending) >= MAX_PENDING_REVIEWS:
            raise ValueError("Limite de revisões de aprendizado pendentes atingido.")
        req_id = secrets.token_hex(16)
        payload_hash = _digest({"id": req_id, "request": request})
        self._pending[req_id] = {
            "request": request,
            "hash": payload_hash,
            "summary": summary,
            "expires": self._mono() + REVIEW_TTL,
        }
        return {
            "request_id": req_id,
            "payload_hash": payload_hash,
            "expires_in": REVIEW_TTL,
            "summary": summary,
            "preview": preview,
        }

    def _draft(self, parameters) -> dict:
        if not isinstance(parameters, Mapping):
            raise ValueError("Revisão expirada, descartada ou inválida.")
        req_id = parameters.get("request_id")
        payload_hash = parameters.get("payload_hash")
        if not isinstance(req_id, str) or not isinstance(payload_hash, str):
            raise ValueError("Revisão expirada, descartada ou inválida.")
        self._expire()
        entry = self._pending.get(req_id)
        if not entry or entry["hash"] != payload_hash:
            raise ValueError("Revisão expirada, descartada ou inválida.")
        return deepcopy(entry)

    def action(self, parameters: dict) -> str:
        with self._lock:
            return self._draft(parameters)["request"]["action"]

    def summary(self, parameters: dict) -> str:
        with self._lock:
            return self._draft(parameters)["summary"]

    def discard(self, payload: dict | None = None) -> dict:
        with self._lock:
            if payload is None or payload == {}:
                removed = len(self._pending)
                self._pending.clear()
                return {"discarded": removed > 0, "cleared": removed}
            if not isinstance(payload, dict) or not isinstance(payload.get("request_id"), str):
                raise ValueError("Informe request_id para descartar.")
            removed = self._pending.pop(payload["request_id"], None) is not None
            return {"discarded": removed}

    # --- local AI & profile resolution -----------------------------------------

    def _local_ai_config(self) -> dict:
        if self.local_ai is None:
            return {"enabled": False, "url": "http://127.0.0.1:11434", "model": ""}
        if isinstance(self.local_ai, dict):
            return dict(self.local_ai)
        if hasattr(self.local_ai, "value") and isinstance(self.local_ai.value, dict):
            return dict(self.local_ai.value)
        if hasattr(self.local_ai, "snapshot"):
            return dict(self.local_ai.snapshot())
        return {"enabled": False, "url": "http://127.0.0.1:11434", "model": ""}

    def _cloud_workspace(self) -> str | None:
        value = self.ai_workspace() if callable(self.ai_workspace) else self.ai_workspace
        if not isinstance(value, str) or not value or "\0" in value:
            return None
        path = Path(value)
        return str(path.resolve()) if path.is_absolute() else None

    def _validated_profiles(self, providers: set[str]) -> list[dict]:
        if self.profiles is None:
            return []
        try:
            items = self.profiles()
        except (ValueError, OSError, TypeError, AttributeError):
            return []
        result = []
        for item in items:
            try:
                valid = ai_protocol.profile(item)
            except (ValueError, TypeError):
                continue
            if valid["provider"] in providers:
                result.append(valid)
        return result

    def profile_options(self) -> dict:
        cfg = self._local_ai_config()
        cloud_ws = self._cloud_workspace()
        return {
            "local_ai_ready": bool(cfg.get("enabled")),
            "ollama_profiles": [
                {"id": p["id"], "name": p["name"], "model": p["model"]}
                for p in self._validated_profiles({"ollama"})
            ],
            "llama_profiles": [
                {"id": p["id"], "name": p["name"], "model": p["model"]}
                for p in self._validated_profiles({"llama_cpp"})
            ],
            "cloud_profiles": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "provider": p["provider"],
                    "provider_label": ai_protocol.LABELS[p["provider"]],
                    "model": p["model"],
                    "url": p["url"],
                }
                for p in (self._validated_profiles(set(ai_protocol.CLOUD)) if cloud_ws else [])
            ],
        }

    def _resolve_profile(self, identifier):
        if identifier is None or identifier == "":
            return "ollama", None, None
        if self.profiles is None or not isinstance(identifier, str):
            raise ValueError("Perfil de IA indisponível.")
        try:
            found = self.profiles(identifier)
        except (ValueError, OSError, TypeError):
            found = None
        if not isinstance(found, dict):
            raise ValueError("Perfil de IA não encontrado.")
        valid = ai_protocol.profile(found)
        provider = valid["provider"]
        if provider == "ollama":
            return "ollama_profile", valid, None
        if provider == "llama_cpp":
            return "llama_cpp", valid, None
        ws = self._cloud_workspace()
        if ws is None:
            raise ValueError("Workspace de IA inválido para provedor em nuvem.")
        return "cloud", valid, ws

    # --- metadata read models ---------------------------------------------------

    def _approved_plugins(self) -> list[dict]:
        if self.plugins is None:
            return []
        items = []
        for entry in self.plugins.status().get("plugins", ()):
            if entry.get("state") != "approved":
                continue
            manifest = entry.get("manifest") or {}
            items.append(
                {
                    "id": entry["id"],
                    "name": manifest.get("name", entry["id"]),
                    "description": manifest.get("description", ""),
                    "sha256": entry.get("sha256", ""),
                    "permissions": list(manifest.get("permissions", ())),
                    "commands": list(manifest.get("commands", ())),
                }
            )
        return items

    def _preference_candidates(self) -> list[dict]:
        if self.identity is None:
            return []
        current = self.identity.status()["identity"]
        now_dt = datetime.fromtimestamp(self._clock(), timezone.utc)
        since_30d = (now_dt - timedelta(days=30)).isoformat()
        rows = ()
        if self.runtime is not None and hasattr(self.runtime, "_store"):
            try:
                rows = tuple(self.runtime._store.activity_rows(since_30d, limit=1000))
            except Exception:
                rows = ()
        outcomes = Counter(r.outcome for r in rows)
        candidates = []
        if current.get("tone") != "direto":
            candidates.append(
                {
                    "id": "tone_direct",
                    "title": "Ajustar tom de estilo para direto",
                    "why": (
                        f"Baseado em {len(rows)} registro(s) de auditoria "
                        f"({outcomes.get('confirmed', 0)} confirmado(s)); altera apenas estilo."
                    ),
                    "patch": {"tone": "direto"},
                }
            )
        if current.get("tone") != "acolhedor":
            candidates.append(
                {
                    "id": "tone_warm",
                    "title": "Ajustar tom de estilo para acolhedor",
                    "why": "Preferência de redação revisável em Identidade; nunca muda permissões.",
                    "patch": {"tone": "acolhedor"},
                }
            )
        limit_rule = "Sempre mostrar impacto antes de confirmar efeitos."
        limits = list(current.get("limits", ()))
        if limit_rule not in limits and len(limits) < 6:
            candidates.append(
                {
                    "id": "add_review_limit",
                    "title": "Adicionar regra de estilo sobre impacto explícito",
                    "why": "Inclui limite explícito na lista de Identidade do perfil.",
                    "patch": {"limits": limits + [limit_rule]},
                }
            )
        return candidates

    def _gap_candidates(self) -> list[dict]:
        if self.plugins is None:
            return []
        snap = self.plugins.status()
        existing = {p["id"] for p in snap.get("plugins", ())} | {
            d["id"] for d in snap.get("drafts", ())
        }
        items = []
        for key, tmpl in GAP_TEMPLATES.items():
            if tmpl["file"] in existing:
                continue
            items.append(
                {
                    "id": key,
                    "file": tmpl["file"],
                    "name": tmpl["manifest"]["name"],
                    "reason": tmpl["gap_reason"],
                    "target_folder": "plugin_drafts",
                }
            )
        return items

    def suggest_plugins(self, goal) -> dict:
        cleaned = _clean_text(goal, MAX_GOAL_CHARS, "Objetivo")
        approved = self._approved_plugins()
        goal_tokens = _tokens(cleaned)
        matches = []
        for plugin in approved:
            p_text = f"{plugin['id']} {plugin['name']} {plugin['description']}"
            for cmd in plugin["commands"]:
                params = " ".join(p["name"] for p in cmd.get("parameters", ()))
                c_text = f"{p_text} {cmd['name']} {cmd.get('description', '')} {params}"
                overlap = sorted(goal_tokens & _tokens(c_text))
                matches.append(
                    {
                        "plugin": plugin["id"],
                        "plugin_name": plugin["name"],
                        "command": cmd["name"],
                        "description": cmd.get("description", ""),
                        "parameters": cmd.get("parameters", []),
                        "permissions": plugin["permissions"],
                        "sha256": plugin["sha256"],
                        "score": len(overlap),
                        "matched_terms": overlap,
                        "requires_confirmation": True,
                    }
                )
        matches.sort(key=lambda item: (-item["score"], item["plugin"], item["command"]))
        return {
            "goal": cleaned,
            "approved_only": True,
            "auto_executed": False,
            "suggestions": matches,
        }

    def status(self) -> dict:
        with self._lock:
            self._expire()
            pending = len(self._pending)
            drafted = deepcopy(self._drafted_call)
        identity_state = self.identity.status() if self.identity is not None else None
        return {
            "mode": "reviewed_learning_and_approved_plugins_only",
            "pending_reviews": pending,
            "max_pending_reviews": MAX_PENDING_REVIEWS,
            "identity": identity_state["identity"] if identity_state else None,
            "identity_tones": identity_state["tones"] if identity_state else (),
            "preference_candidates": self._preference_candidates(),
            "gap_candidates": self._gap_candidates(),
            "approved_plugins": self._approved_plugins(),
            "drafted_plugin_call": drafted,
            "profile_options": self.profile_options(),
            "policy_notes": [
                "Preferências editam apenas estilo em IdentityStore após confirmação.",
                "Rascunhos de lacuna ficam apenas em plugin_drafts/ sem carregar código.",
                "Seleção determinística ou por IA aceita somente plugins já aprovados por hash.",
            ],
        }

    # --- prepare reviews --------------------------------------------------------

    def prepare(self, action: str, payload: dict) -> dict:
        if not isinstance(payload, dict) or action not in {
            "propose_preference",
            "propose_plugin_draft",
            "draft_plugin_call",
            "execute_plugin_call",
        }:
            raise ValueError("Ação de aprendizado ou plugin inválida.")
        with self._lock:
            if action == "propose_preference":
                return self._prepare_preference(payload)
            if action == "propose_plugin_draft":
                return self._prepare_plugin_draft(payload)
            if action == "draft_plugin_call":
                return self._prepare_draft_plugin_call(payload)
            return self._prepare_execute_plugin_call(payload)

    def _prepare_preference(self, payload: dict) -> dict:
        if self.identity is None:
            raise ValueError("Identidade indisponível.")
        allowed = {"action", "project_id", "identity", "name", "tone", "about", "values", "limits"}
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Campos não suportados: {', '.join(sorted(unknown))}.")
        current, base_sha, problem = self.identity._read()
        if problem:
            raise ValueError(problem)
        if isinstance(payload.get("identity"), dict):
            target = dict(current)
            target.update(payload["identity"])
        else:
            target = dict(current)
            for key in ("name", "tone", "about", "values", "limits"):
                if key in payload:
                    target[key] = payload[key]
        wanted = identity_mod.validate(target)
        changes = [
            {"field": key, "before": current[key], "after": wanted[key]}
            for key in identity_mod.DEFAULT
            if key != "version" and wanted[key] != current[key]
        ]
        if not changes:
            raise ValueError("Nada mudou em relação à identidade atual.")
        request = {
            "action": "propose_preference",
            "identity": wanted,
            "base_sha": base_sha,
        }
        return self._seal(
            request,
            {
                "kind": "propose_preference",
                "changes": changes,
                "preface": identity_mod.preface(wanted),
                "effect": "Atualiza somente o estilo de texto em Identidade após clique único.",
            },
            f"Aprendizado proposto: salvar preferência de estilo «{wanted['name']}» "
            f"(tom {wanted['tone']}); sem alterar permissões.",
        )

    def _prepare_plugin_draft(self, payload: dict) -> dict:
        if self.plugins is None:
            raise ValueError("Catálogo de plugins indisponível.")
        allowed = {"action", "project_id", "gap_id", "file", "manifest"}
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Campos não suportados: {', '.join(sorted(unknown))}.")
        gap_id = payload.get("gap_id")
        if gap_id is not None:
            if gap_id not in GAP_TEMPLATES:
                raise ValueError("Modelo de lacuna desconhecido.")
            tmpl = GAP_TEMPLATES[gap_id]
            draft_payload = {"file": tmpl["file"], "manifest": deepcopy(tmpl["manifest"])}
        else:
            file_name = payload.get("file")
            manifest = payload.get("manifest")
            if not isinstance(file_name, str) or not PLUGIN_NAME_RE.fullmatch(file_name):
                raise ValueError("Nome de arquivo de rascunho inválido.")
            if not isinstance(manifest, dict):
                raise ValueError("Manifesto do rascunho deve ser um objeto.")
            draft_payload = {"file": file_name, "manifest": deepcopy(manifest)}

        inner = self.plugins.prepare("draft", draft_payload)
        try:
            preview = inner["preview"]
        finally:
            self.plugins.discard_review({"request_id": inner["request_id"]})

        request = {
            "action": "propose_plugin_draft",
            "draft_payload": draft_payload,
            "sha256": preview["sha256"],
        }
        return self._seal(
            request,
            {
                "kind": "propose_plugin_draft",
                "file": draft_payload["file"],
                "sha256": preview["sha256"],
                "target": preview["target"],
                "source": preview["source"],
                "effect": preview["effect"],
            },
            f"Criar rascunho de plugin {draft_payload['file']}.py em plugin_drafts/ "
            "(esqueleto sem lógica e não carregado).",
        )

    def _prepare_draft_plugin_call(self, payload: dict) -> dict:
        if self.plugins is None:
            raise ValueError("Catálogo de plugins indisponível.")
        allowed = {"action", "project_id", "goal", "profile_id"}
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Campos não suportados: {', '.join(sorted(unknown))}.")
        goal = _clean_text(payload.get("goal"), MAX_GOAL_CHARS, "Objetivo da seleção")
        approved = self._approved_plugins()
        if not approved:
            raise ValueError("Nenhum plugin aprovado disponível para sugestão por IA.")
        profile_id = payload.get("profile_id") or ""
        if not isinstance(profile_id, str):
            raise ValueError("Perfil de IA inválido.")
        engine, selected, workspace = self._resolve_profile(profile_id)
        if engine == "ollama":
            cfg = self._local_ai_config()
            if not cfg.get("enabled"):
                raise ValueError("Ative a IA local em Sistema ou selecione um perfil.")
            target_url = cfg["url"]
            model_name = cfg["model"]
        else:
            target_url = ai_protocol.endpoint(selected) if engine == "cloud" else selected["url"]
            model_name = selected["model"]

        catalog_summary = [
            {
                "id": p["id"],
                "description": p["description"],
                "commands": [
                    {
                        "name": c["name"],
                        "description": c.get("description", ""),
                        "parameters": c.get("parameters", []),
                    }
                    for c in p["commands"]
                ],
            }
            for p in approved
        ]
        prompt_text = (
            f"Objetivo: {goal}\n"
            f"Plugins aprovados disponíveis: {json.dumps(catalog_summary, ensure_ascii=False)}"
        )
        request = {
            "action": "draft_plugin_call",
            "goal": goal,
            "profile_id": profile_id,
            "profile_digest": (
                _digest({"profile": selected, "workspace": workspace})
                if selected is not None
                else None
            ),
            "sent_text": prompt_text,
        }
        effect = (
            "ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR: envia apenas o objetivo e o catálogo "
            f"de plugins aprovados para {ai_protocol.LABELS[selected['provider']]} "
            f"({target_url}). Resposta tratada como dado não confiável e nunca executa plugin."
            if engine == "cloud"
            else f"Consulta IA local ({target_url}, modelo {model_name}) enviando apenas "
            "objetivo e catálogo aprovado; gera somente rascunho não confiável."
        )
        return self._seal(
            request,
            {
                "kind": "draft_plugin_call",
                "goal": goal,
                "cloud": engine == "cloud",
                "url": target_url,
                "model": model_name,
                "sent_text": prompt_text,
                "effect": effect,
            },
            "Consultar IA para sugerir plugin aprovado (somente rascunho; sem executar).",
        )

    def _prepare_execute_plugin_call(self, payload: dict) -> dict:
        if self.plugins is None:
            raise ValueError("Catálogo de plugins indisponível.")
        allowed = {"action", "project_id", "name", "command", "arguments"}
        unknown = set(payload) - allowed
        if unknown:
            raise ValueError(f"Campos não suportados: {', '.join(sorted(unknown))}.")
        name = payload.get("name")
        command = payload.get("command")
        arguments = payload.get("arguments", {})
        try:
            inner = self.plugins.prepare(
                "call", {"name": name, "command": command, "arguments": arguments}
            )
            preview = inner["preview"]
        except PluginError as exc:
            raise ValueError(str(exc)) from exc
        finally:
            if "inner" in locals():
                self.plugins.discard_review({"request_id": inner["request_id"]})

        request = {
            "action": "execute_plugin_call",
            "name": preview["name"],
            "command": preview["command"],
            "arguments": preview["arguments"],
            "sha256": preview["sha256"],
            "permission_labels": preview["permission_labels"],
        }
        return self._seal(
            request,
            {
                "kind": "execute_plugin_call",
                "name": preview["name"],
                "command": preview["command"],
                "arguments": preview["arguments"],
                "sha256": preview["sha256"],
                "permission_labels": preview["permission_labels"],
                "effect": preview["effect"],
            },
            f"Executar comando revisado {preview['command']} do plugin aprovado "
            f"{preview['name']} (hash {preview['sha256'][:12]}).",
        )

    # --- execution --------------------------------------------------------------

    def _run_model(
        self, profile_id: str, system: str, user: str, expected_digest: str | None
    ) -> tuple[str, bool]:
        engine, selected, workspace = self._resolve_profile(profile_id)
        if selected is not None and expected_digest is not None:
            if _digest({"profile": selected, "workspace": workspace}) != expected_digest:
                raise ValueError("Perfil de IA alterado desde a revisão; prepare outra.")
        if engine == "ollama":
            cfg = self._local_ai_config()
            if not cfg.get("enabled"):
                raise ValueError("IA local desativada em Sistema.")
            return OllamaClient(cfg["url"], cfg["model"], timeout_s=120).generate(
                system + "\n\n" + user, json_mode=True
            ), False
        if engine == "ollama_profile":
            return OllamaClient(selected["url"], selected["model"], timeout_s=120).generate(
                system + "\n\n" + user, json_mode=True
            ), False
        if engine == "llama_cpp":
            text = edit_model.llama_complete(
                selected, system, user, timeout=120, max_tokens=1024, json_mode=True
            )
            return text, False
        try:
            output = self.cloud_worker(
                {
                    "config": selected,
                    "workspace": workspace,
                    "system": system,
                    "user": user,
                    "json_mode": True,
                    "max_tokens": 1024,
                }
            )
        except Exception:
            raise _CloudSuggestionError(
                "Chamada cloud interrompida após envio; sem repetição automática.",
                uncertain=True,
                pre_send=False,
            ) from None
        if not isinstance(output, dict):
            raise _CloudSuggestionError(
                "Resposta inválida do worker cloud.", uncertain=True, pre_send=False
            )
        if "error" in output or not isinstance(output.get("result"), str):
            applied = output.get("applied") is True
            pre_send = (
                output.get("pre_send") is True
                and not applied
                and output.get("sent") is not True
            )
            raise _CloudSuggestionError(
                str(output.get("error") or "Falha no provedor cloud.")[:300],
                uncertain=applied,
                pre_send=pre_send,
            )
        return output["result"], True

    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt:
        skipped = {"execution_skipped": True}
        with self._lock:
            try:
                if proposal.capability != "learning":
                    raise ValueError("Proposta inválida.")
                entry = self._draft(proposal.parameters)
                req = entry["request"]
                if req["action"] != proposal.action:
                    raise ValueError("Ação não corresponde à revisão.")
                self._pending.pop(proposal.parameters["request_id"], None)
            except ValueError as exc:
                return ExecutionReceipt(EffectState.FAILED, str(exc)[:300], skipped)

        action = req["action"]
        if action == "propose_preference":
            return self._exec_preference(proposal.id, req)
        if action == "propose_plugin_draft":
            return self._exec_plugin_draft(proposal.id, req)
        if action == "draft_plugin_call":
            return self._exec_draft_plugin_call(req)
        return self._exec_plugin_call(proposal.id, req)

    def _exec_preference(self, proposal_id: str, req: dict) -> ExecutionReceipt:
        skipped = {"execution_skipped": True}
        if self.identity is None:
            return ExecutionReceipt(EffectState.FAILED, "Identidade indisponível.", skipped)
        try:
            _, current_sha, problem = self.identity._read()
            if problem or current_sha != req["base_sha"]:
                raise ValueError(
                    "Identidade mudou após a revisão; nenhuma preferência foi salva."
                )
            inner = self.identity.prepare("save", {"identity": req["identity"]})
        except ValueError as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc)[:300], skipped)
        return self.identity(
            ActionProposal(
                "identity",
                "save",
                {"request_id": inner["request_id"], "payload_hash": inner["payload_hash"]},
                "Aprendizado de preferência revisado",
                id=proposal_id,
            )
        )

    def _exec_plugin_draft(self, proposal_id: str, req: dict) -> ExecutionReceipt:
        skipped = {"execution_skipped": True}
        if self.plugins is None:
            return ExecutionReceipt(EffectState.FAILED, "Plugins indisponíveis.", skipped)
        try:
            inner = self.plugins.prepare("draft", req["draft_payload"])
            if inner["preview"]["sha256"] != req["sha256"]:
                self.plugins.discard_review({"request_id": inner["request_id"]})
                raise ValueError("Conteúdo do rascunho divergiu após a revisão.")
        except (PluginError, ValueError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc)[:300], skipped)
        return self.plugins(
            ActionProposal(
                "plugins",
                "draft",
                {"request_id": inner["request_id"], "payload_hash": inner["payload_hash"]},
                "Rascunho de lacuna de plugin revisado",
                id=proposal_id,
            )
        )

    def _exec_draft_plugin_call(self, req: dict) -> ExecutionReceipt:
        skipped = {"execution_skipped": True}
        system = (
            "Escolha exatamente um comando dentre os plugins aprovados listados e responda "
            'apenas JSON válido: {"plugin":"...","command":"...","arguments":{...},'
            '"rationale":"..."}. Não invente plugins nem argumentos não declarados.'
        )
        try:
            raw_text, is_cloud = self._run_model(
                req["profile_id"], system, req["sent_text"], req["profile_digest"]
            )
        except _CloudSuggestionError as exc:
            return ExecutionReceipt(
                EffectState.UNCERTAIN if exc.uncertain else EffectState.FAILED,
                str(exc)[:300],
                skipped if (exc.pre_send and not exc.uncertain) else {},
            )
        except (OllamaError, ValueError, RuntimeError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc)[:300], skipped)

        try:
            parsed = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError):
            return ExecutionReceipt(
                EffectState.FAILED,
                "Resposta da IA não retornou JSON válido; nenhuma ação preparada.",
                skipped,
            )
        if not isinstance(parsed, dict) or not set(parsed) <= {
            "plugin",
            "command",
            "arguments",
            "rationale",
        }:
            return ExecutionReceipt(
                EffectState.FAILED,
                "Sugestão da IA fora do esquema esperado; tratado como dado não confiável.",
                skipped,
            )
        plugin_id = parsed.get("plugin")
        command_name = parsed.get("command")
        raw_args = parsed.get("arguments", {})
        rationale = _clean_text(
            parsed.get("rationale", "Sugestão gerada pela IA"),
            300,
            "Justificativa da IA",
        )
        approved = {p["id"]: p for p in self._approved_plugins()}
        if not isinstance(plugin_id, str) or plugin_id not in approved:
            return ExecutionReceipt(
                EffectState.FAILED,
                "Modelo sugeriu plugin não aprovado ou alterado; bloqueado.",
                skipped,
            )
        try:
            spec = self.plugins.command_spec(plugin_id, command_name)
            arguments = validate_arguments(spec, raw_args)
            for val in arguments.values():
                if isinstance(val, str) and any(ord(ch) < 32 and ch not in "\n\t" for ch in val):
                    raise ValueError("Argumento retornado pela IA contém controle inválido.")
        except (PluginError, ValueError) as exc:
            return ExecutionReceipt(
                EffectState.FAILED,
                f"Sugestão não confiável recusada: {str(exc)[:220]}",
                skipped,
            )

        draft = {
            "plugin": plugin_id,
            "command": command_name,
            "arguments": arguments,
            "rationale": rationale,
            "sha256": approved[plugin_id]["sha256"],
            "untrusted_model_output": True,
            "auto_executed": False,
            "via_cloud": is_cloud,
        }
        with self._lock:
            self._drafted_call = draft
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Sugestão de plugin validada como dado não confiável; confirme a execução "
            "separadamente em 'Preparar execução'.",
            {"state_verified": True, "auto_executed": False},
        )

    def _exec_plugin_call(self, proposal_id: str, req: dict) -> ExecutionReceipt:
        skipped = {"execution_skipped": True}
        if self.plugins is None:
            return ExecutionReceipt(EffectState.FAILED, "Plugins indisponíveis.", skipped)
        try:
            inner = self.plugins.prepare(
                "call",
                {
                    "name": req["name"],
                    "command": req["command"],
                    "arguments": req["arguments"],
                },
            )
            prev = inner["preview"]
            if (
                prev["sha256"] != req["sha256"]
                or prev["permission_labels"] != req["permission_labels"]
            ):
                self.plugins.discard_review({"request_id": inner["request_id"]})
                raise ValueError(
                    "Plugin ou permissões mudaram depois da revisão; execução bloqueada."
                )
        except (PluginError, ValueError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc)[:300], skipped)
        return self.plugins(
            ActionProposal(
                "plugins",
                "call",
                {"request_id": inner["request_id"], "payload_hash": inner["payload_hash"]},
                f"Execução separada de plugin sugerido: {req['name']}:{req['command']}",
                id=proposal_id,
            )
        )
