"""Opt-in research: sealed review -> one public HTTPS request -> cited text."""

import hashlib
import json
import secrets
import subprocess
import sys
import time
from collections import deque
from copy import deepcopy
from threading import Event, RLock, Thread
from urllib.parse import urlsplit

from .capabilities import CapabilityState, CapabilityStatus
from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient
from .receipts import EffectState, ExecutionReceipt
from .research_comparison import clean_criteria, validate_comparison
from .research_synthesis import validate_response
from .web_fetch import public_url


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def run_worker(request, cancel, *, module="jarvis_core.web_fetch_worker", timeout=20):
    if cancel.is_set():
        raise InterruptedError()
    process = subprocess.Popen(
        [sys.executable, "-m", module],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    deadline, pending = time.monotonic() + timeout, json.dumps(request).encode()
    try:
        while True:
            if cancel.is_set():
                raise InterruptedError()
            if time.monotonic() >= deadline:
                raise TimeoutError()
            try:
                output, _ = process.communicate(input=pending, timeout=0.1)
                if process.returncode != 0 or len(output) > 200_000:
                    raise ValueError("Worker indisponível ou resposta excede limite.")
                return json.loads(output)
            except subprocess.TimeoutExpired:
                pending = None
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()


def run_synthesis(request, cancel):
    return run_worker(request, cancel, module="jarvis_core.research_synthesis_worker", timeout=90)


class WebResearch:
    def __init__(
        self,
        workspace,
        capabilities,
        *,
        worker=run_worker,
        local_ai=None,
        synthesis_worker=run_synthesis,
    ):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve usar um caminho absoluto.")
        self.path, self.project_id = workspace / "web-research.json", workspace.name
        self.capabilities, self.worker = capabilities, worker
        self.local_ai, self.synthesis_worker = local_ai, synthesis_worker
        # Set by the API server: profiles(identifier=None) lists or finds this project's AI profiles.
        self.profiles = None
        self._sources, self._synthesis = {}, None
        self._lock, self._cancel, self._pending, self._receipts = RLock(), Event(), {}, deque()
        self._busy, self._closed, self._thread = False, False, None
        self._state = {
            "state": "idle",
            "message": "Nenhuma consulta externa iniciada.",
            "result": None,
        }
        capabilities.publish(
            CapabilityStatus(
                "research_settings",
                CapabilityState.READY,
                "Configuração de pesquisa com confirmação, sem acesso externo automático.",
            )
        )
        self.publish()

    @staticmethod
    def validate_settings(value):
        if (
            not isinstance(value, dict)
            or set(value) != {"enabled", "endpoint"}
            or type(value["enabled"]) is not bool
            or not isinstance(value["endpoint"], str)
        ):
            raise ValueError("Preferências de pesquisa inválidas.")
        endpoint = public_url(value["endpoint"]) if value["endpoint"] else ""
        if endpoint and urlsplit(endpoint).query:
            raise ValueError("Endpoint SearXNG sem query, credenciais ou chave de API.")
        return {"enabled": value["enabled"], "endpoint": endpoint}

    def settings(self):
        if self.path.is_symlink():
            raise ValueError("Arquivo de pesquisa inválido; original preservado.")
        if not self.path.exists():
            return {"enabled": False, "endpoint": ""}
        if self.path.stat().st_size > 4096:
            raise ValueError("Configuração excede limite.")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if (
            not isinstance(payload, dict)
            or set(payload) != {"version", "settings"}
            or type(payload["version"]) is not int
            or payload["version"] != 1
        ):
            raise ValueError("Formato de pesquisa incompatível.")
        return self.validate_settings(payload["settings"])

    def publish(self):
        try:
            enabled = self.settings()["enabled"]
            state = CapabilityState.READY if enabled else CapabilityState.DISABLED
            message = (
                "Pesquisa externa configurada; conectividade só é testada após confirmação."
                if enabled
                else "Pesquisa externa desativada. Configure o painel Pesquisa."
            )
        except (OSError, ValueError, TypeError, RecursionError):
            state, message = (
                CapabilityState.DEGRADED,
                "Configuração de pesquisa inválida; original preservado.",
            )
        self.capabilities.publish(CapabilityStatus("research", state, message))
        self._publish_synthesis(state is CapabilityState.READY)

    def _publish_synthesis(self, research_ready):
        """Synthesis is ready with an enabled Ollama or at least one local llama.cpp profile."""
        try:
            configured = research_ready and (self._ai()["enabled"] or bool(self.llama_profiles()))
        except (OSError, ValueError, TypeError):
            configured = research_ready and bool(self.llama_profiles())
        self.capabilities.publish(
            CapabilityStatus(
                "research_synthesis",
                CapabilityState.READY if configured else CapabilityState.DISABLED,
                "Síntese exige fontes lidas, pesquisa habilitada, IA local (Ollama ou perfil "
                "llama.cpp) configurada e confirmação separada.",
            )
        )

    def _ai(self):
        if self.local_ai is None:
            raise ValueError("Configure e habilite o Ollama em Sistema → IA local.")
        return LocalAISettings.validate(self.local_ai.snapshot())

    def llama_profiles(self):
        """Local llama.cpp profiles of this project; cloud profiles would send the texts away."""
        if self.profiles is None:
            return []
        try:
            return [item for item in self.profiles() if item.get("provider") == "llama_cpp"]
        except (ValueError, OSError, TypeError, AttributeError):
            return []

    def _llama(self, identifier):
        if self.profiles is None or not isinstance(identifier, str):
            raise ValueError("Perfil de IA indisponível.")
        try:
            found = self.profiles(identifier)
        except (ValueError, OSError, TypeError):
            found = None
        if not isinstance(found, dict):
            raise ValueError("Perfil de IA não encontrado neste projeto.")
        if found.get("provider") != "llama_cpp":
            raise ValueError(
                "Só perfis llama.cpp locais podem sintetizar: perfis em nuvem enviariam os "
                "textos ao provedor."
            )
        return found

    def _engine_config(self, value):
        """The live config an item was reviewed against: Ollama settings or a llama.cpp profile."""
        if value.get("engine") == "llama_cpp":
            return self._llama(value["config"]["id"])
        return self._ai()

    def _llama_identity(self, config):
        from . import edit_model

        try:
            return edit_model.identity_info(edit_model.llama_identity(config))
        except (edit_model.EditModelError, ValueError, OSError):
            raise ValueError(
                "O servidor llama.cpp local está indisponível ou não respondeu como esperado."
            ) from None

    def status(self):
        try:
            settings, error = self.settings(), None
        except (OSError, ValueError, TypeError, RecursionError):
            settings, error = None, "Configuração de pesquisa inválida; original preservado."
        self._publish_synthesis(error is None and settings["enabled"])
        with self._lock:
            self._expire()
            return {
                **deepcopy(self._state),
                "busy": self._busy,
                "llama_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self.llama_profiles()
                ],
                "settings": settings,
                "configuration_error": error,
                "read_sources": deepcopy(list(self._sources.values())),
                "synthesis": deepcopy(self._synthesis),
                "synthesis_available": self.capabilities.status("research_synthesis").state
                is CapabilityState.READY,
            }

    def _expire(self):
        self._pending = {
            key: item for key, item in self._pending.items() if item["expires"] > time.monotonic()
        }

    def preview(self, kind, value):
        settings = self.settings()
        if not settings["enabled"]:
            raise ValueError("Habilite pesquisa externa e confirme as preferências primeiro.")
        if kind == "search":
            if not settings["endpoint"]:
                raise ValueError(
                    "Configure uma instância SearXNG HTTPS com JSON habilitado, ou use Ler URL."
                )
            if (
                not isinstance(value, str)
                or not value.strip()
                or len(value) > 500
                or any(ord(c) < 32 for c in value)
            ):
                raise ValueError("Consulta de 1 a 500 caracteres, sem controles.")
            value = value.strip()
            destination = settings["endpoint"]
        elif kind == "read":
            destination = value = public_url(value)
        else:
            raise ValueError("Escolha buscar ou ler uma URL.")
        with self._lock:
            self._expire()
            if self._busy or self._closed or len(self._pending) >= 2:
                raise ValueError("Descarte revisões anteriores ou aguarde o trabalho atual.")
            item = {
                "kind": kind,
                "value": value,
                "endpoint": settings["endpoint"],
                "settings": settings,
            }
            identifier, signature = secrets.token_hex(16), digest(item)
            self._pending[identifier] = {
                "value": deepcopy(item),
                "hash": signature,
                "expires": time.monotonic() + 300,
            }
            return {
                "request_id": identifier,
                "payload_hash": signature,
                "kind": kind,
                "value": value,
                "destination": destination,
                "expires_in": 300,
            }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or digest(item["value"]) != item["hash"]
            or item["value"]["settings"] != self.settings()
        ):
            raise ValueError("Revisão expirada, alterada ou descartada. Revise novamente.")
        value = item["value"]
        if value["kind"] == "synthesize" and (
            value["config"] != self._engine_config(value)
            or not value["config"].get("enabled", True)
            or any(
                source["source_id"] not in self._sources
                or digest(
                    {
                        key: field
                        for key, field in self._sources[source["source_id"]].items()
                        if key != "source_id"
                    }
                )
                != source["source_id"]
                for source in value["sources"]
            )
        ):
            raise ValueError("Fontes/modelo/configuração mudaram. Prepare nova revisão.")
        return item["value"]

    def preview_synthesis(self, source_ids, question, criteria=None, profile_id=None):
        if criteria is not None:
            criteria = clean_criteria(criteria)
        if (
            not isinstance(source_ids, list)
            or not (2 if criteria is not None else 1) <= len(source_ids) <= 3
            or any(not isinstance(identifier, str) for identifier in source_ids)
            or len(set(source_ids)) != len(source_ids)
            or not isinstance(question, str)
            or not question.strip()
            or len(question) > 1000
        ):
            raise ValueError(
                "Selecione de duas a três fontes lidas e um objetivo até 1.000 caracteres."
                if criteria is not None
                else "Selecione de uma a três fontes lidas e uma pergunta até 1.000 caracteres."
            )
        engine = "ollama" if profile_id in (None, "") else "llama_cpp"
        settings = self.settings()
        config = self._ai() if engine == "ollama" else self._llama(profile_id)
        if not settings["enabled"] or not config.get("enabled", True):
            raise ValueError("Habilite pesquisa e IA local antes de revisar a síntese.")
        with self._lock:
            self._expire()
            if self._busy or self._closed or len(self._pending) >= 2:
                raise ValueError("Descarte revisões anteriores ou aguarde o trabalho atual.")
            if any(identifier not in self._sources for identifier in source_ids):
                raise ValueError(
                    "Fonte não lida/descartada. Trechos do buscador não são elegíveis."
                )
            sources = [
                {
                    **{
                        key: deepcopy(field)
                        for key, field in self._sources[identifier].items()
                        if key != "excerpt"
                    },
                    "label": f"S{index + 1}",
                    "text": self._sources[identifier]["text"][:6000],
                    "truncated": self._sources[identifier]["truncated"]
                    or len(self._sources[identifier]["text"]) > 6000,
                }
                for index, identifier in enumerate(source_ids)
            ]
        identity = (
            OllamaClient(config["url"], config["model"], timeout_s=5).text_identity()
            if engine == "ollama"
            else self._llama_identity(config)
        )
        value = {
            "kind": "synthesize",
            "engine": engine,
            "sources": sources,
            "question": question.strip(),
            "criteria": criteria,
            "config": config,
            "identity": identity,
            "settings": settings,
        }
        with self._lock:
            if (
                self._closed
                or self._busy
                or self._engine_config({"engine": engine, "config": config}) != config
                or self.settings() != settings
            ):
                raise ValueError("Configuração mudou durante a revisão.")
            identifier, signature = secrets.token_hex(16), digest(value)
            self._pending[identifier] = {
                "value": value,
                "hash": signature,
                "expires": time.monotonic() + 300,
            }
            return {
                "request_id": identifier,
                "payload_hash": signature,
                "kind": "synthesize",
                "sources": deepcopy(sources),
                "question": value["question"],
                "criteria": deepcopy(criteria),
                "destination": config["url"],
                "engine": engine,
                "profile_name": config["name"] if engine == "llama_cpp" else None,
                "identity": identity,
                "expires_in": 300,
            }

    def summary(self, action, parameters):
        if action == "save":
            settings = self.validate_settings(parameters.get("settings"))
            if parameters.get("settings_hash") != digest(self.settings()):
                raise ValueError("Preferências mudaram.")
            return (
                f"Salvar preferências de pesquisa: enabled={settings['enabled']}; "
                f"endpoint={settings['endpoint'] or 'sem buscador'}. "
                "Nenhum acesso à internet agora."
            )
        if action not in {"fetch", "synthesize"}:
            raise ValueError("Ação de pesquisa inválida.")
        with self._lock:
            item = self._draft(parameters)
            if action == "synthesize":
                if item["kind"] != "synthesize":
                    raise ValueError("Prévia de síntese ausente.")
                target = (
                    "ao Ollama local"
                    if item.get("engine", "ollama") == "ollama"
                    else f"ao servidor llama.cpp local (perfil {item['config']['name']})"
                )
                if item.get("criteria") is not None:
                    return (
                        "Enviar somente o objetivo, os critérios e os textos selecionados/revisados "
                        f"{target} para uma tabela comparativa, sem ferramentas. Valores com "
                        "citação literal não comprovam fatos nem preços vigentes; a recomendação é "
                        "opinião. Não buscar outras fontes."
                    )
                return (
                    f"Enviar somente a pergunta e os textos selecionados/revisados {target}, "
                    "sem ferramentas. Validar citações não comprova interpretação ou fatos. "
                    "Não buscar outras fontes."
                )
            if item["kind"] == "synthesize":
                raise ValueError("Prévia não é de leitura externa.")
            destination = item["endpoint"] if item["kind"] == "search" else item["value"]
            # Do not copy the query/full URL into audit messages.
            return (
                f"Autorizar um GET HTTPS para {urlsplit(destination).hostname}, "
                "com os dados exatos da prévia. O destino pode registrar IP e consulta/URL; "
                "sem cookies, login, redirecionamentos ou ferramentas."
            )

    def __call__(self, proposal):
        allowed = (proposal.capability, proposal.action) in {
            ("research_settings", "save"),
            ("research", "fetch"),
            ("research_synthesis", "synthesize"),
        }
        try:
            with self._lock:
                if not allowed or self._busy or self._closed or len(self._receipts) >= 20:
                    raise ValueError("Pesquisa indisponível.")
                self.summary(proposal.action, proposal.parameters)
                if proposal.action == "save":
                    settings = self.validate_settings(proposal.parameters["settings"])
                    temporary = self.path.with_suffix(".tmp")
                    if self.path.is_symlink() or temporary.is_symlink():
                        raise ValueError("Arquivo de pesquisa inválido.")
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    temporary.write_text(
                        json.dumps({"version": 1, "settings": settings}), encoding="utf-8"
                    )
                    temporary.replace(self.path)
                    self.discard()
                    self.publish()
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Preferências de pesquisa salvas; nenhum acesso externo iniciado.",
                        {"state_verified": True},
                    )
                item = self._pending.pop(proposal.parameters["request_id"])["value"]
                self._synthesis = None
                self._busy, self._cancel = True, Event()
                self._state = {
                    "state": "running",
                    "message": "Trabalho autorizado em andamento; aguarde o recibo final.",
                    "result": None,
                }
                self._thread = Thread(
                    target=self._work,
                    args=(item, self._cancel),
                    daemon=True,
                    name="jarvis-web-research",
                )
                try:
                    self._thread.start()
                except Exception:
                    self._busy, self._thread = False, None
                    self._state = {
                        "state": "failed",
                        "message": "Worker não iniciado; nenhum envio realizado.",
                        "result": None,
                    }
                    raise
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return ExecutionReceipt(
                EffectState.FAILED,
                "Revisão de pesquisa inválida ou indisponível. Prepare novamente.",
                {"execution_skipped": True},
            )
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Pesquisa autorizada iniciada; ainda não é resultado confirmado.",
            {},
        )

    def _work(self, item, cancel):
        attempted, output = False, None
        try:
            if cancel.is_set() or self.settings() != item["settings"]:
                raise InterruptedError()
            attempted = True
            synthesis = item["kind"] == "synthesize"
            if synthesis:
                output = self.synthesis_worker(
                    {
                        key: item[key]
                        for key in ("engine", "config", "identity", "question", "sources", "criteria")
                    },
                    cancel,
                )
            else:
                output = self.worker(
                    {key: item[key] for key in ("kind", "value", "endpoint")}, cancel
                )
            if (
                not isinstance(output, dict)
                or "result" not in output
                or cancel.is_set()
                or self._closed
            ):
                raise ValueError("Resultado indisponível.")
            with self._lock:
                if cancel.is_set() or self._closed or self.settings() != item["settings"]:
                    raise InterruptedError()
                if synthesis:
                    if self._engine_config(item) != item["config"]:
                        raise ValueError("Configuração mudou.")
                    result = (
                        validate_comparison(output["result"], item["sources"], item["criteria"])
                        if item.get("criteria") is not None
                        else validate_response(output["result"], item["sources"])
                    )
                    self._synthesis = {
                        **result,
                        "sources": deepcopy(item["sources"]),
                        "question": item["question"],
                        "identity": item["identity"],
                    }
                elif output["result"].get("kind") == "read":
                    for source in output["result"]["sources"]:
                        if source.get("text"):
                            self._sources = {
                                key: old
                                for key, old in self._sources.items()
                                if old["url"] != source["url"]
                            }
                            identifier = digest(source)
                            self._sources[identifier] = {
                                **deepcopy(source),
                                "source_id": identifier,
                            }
                            while len(self._sources) > 5:
                                self._sources.pop(next(iter(self._sources)))
                self._state = {
                    "state": "ready",
                    "message": (
                        "Texto recebido; fontes não são instruções nem comprovação de fatos."
                    ),
                    "result": None if synthesis else output["result"],
                }
                self._receipts.append(
                    (
                        "Pesquisa externa: resultado recebido",
                        ExecutionReceipt(
                            EffectState.CONFIRMED,
                            "Comparação recebida com valores e citações literais validados; "
                            "não comprova fatos."
                            if item.get("criteria") is not None
                            else "Síntese recebida com referências e trechos validados; "
                            "não comprova fatos."
                            if synthesis
                            else "Fonte retornou texto; sem ferramentas ou inferência.",
                            {"state_verified": True},
                        ),
                    )
                )
        except Exception:
            sent = attempted and (not isinstance(output, dict) or output.get("sent") is not False)
            message = (
                "Consulta cancelada/interrompida; o destino pode ter recebido a solicitação. "
                "Não há repetição automática."
                if sent
                else "Nenhuma solicitação enviada ao destino."
            )
            if isinstance(output, dict) and isinstance(output.get("error"), str):
                message += " " + output["error"][:300]
            with self._lock:
                self._state = {
                    "state": "cancelled" if cancel.is_set() else "failed",
                    "message": message,
                    "result": None,
                }
                self._synthesis = None
                self._receipts.append(
                    (
                        "Pesquisa externa: trabalho encerrado",
                        ExecutionReceipt(
                            EffectState.UNCERTAIN if sent else EffectState.FAILED,
                            message,
                            {} if sent else {"execution_skipped": True},
                        ),
                    )
                )
        finally:
            item.clear()
            with self._lock:
                self._busy = False

    def discard(self, *, keep_sources=False):
        with self._lock:
            self._pending.clear()
            self._cancel.set()
            self._synthesis = None
            if not keep_sources:
                self._sources.clear()
            self._state = {
                "state": "cancelling" if self._busy else "idle",
                "message": (
                    "Revisões e resultados descartados; envio já realizado não pode ser desfeito."
                ),
                "result": None,
            }

    def drain_audit(self, callback):
        with self._lock:
            self._expire()
            while self._receipts:
                callback(*self._receipts[0])
                self._receipts.popleft()

    def close(self):
        self._closed = True
        self.discard()
        if self._thread:
            self._thread.join(timeout=2)
