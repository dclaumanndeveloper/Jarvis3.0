"""Optional local vision: sealed single-frame review, no cloud, no automatic actions."""

import hashlib
import json
import re
import secrets
import time
from collections import deque
from copy import deepcopy
from pathlib import Path
from threading import Event, RLock, Thread

from . import ai_protocol, edit_model
from .capabilities import CapabilityState, CapabilityStatus
from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient
from .receipts import EffectState, ExecutionReceipt
from .vision_png import validate_png

_CLOUD_REFUSAL = (
    "Perfis em nuvem são recusados na Visão: imagens da câmera, tela ou arquivos "
    "não saem deste computador."
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class LocalVision:
    def __init__(self, workspace: Path, capabilities, *, profiles=None):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve ser absoluto.")
        self.path = workspace / "vision.json"
        self.project_id = workspace.name
        self.capabilities = capabilities
        self.profiles = profiles
        self._lock, self._cancel, self._pending, self._receipts = RLock(), Event(), {}, deque()
        self._busy, self._closed, self._thread = False, False, None
        self._model_error = None
        self._state = {"state": "idle", "message": "Nenhuma análise iniciada.", "result": None}
        capabilities.publish(
            CapabilityStatus(
                "vision_settings",
                CapabilityState.READY,
                "Configuração de visão local com confirmação; captura nunca é automática.",
            )
        )
        self.publish()

    def _validated_profiles(self) -> list[dict]:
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
            result.append(valid)
        return result

    def ollama_profiles(self) -> list[dict]:
        """Local loopback Ollama profiles allowed for private vision."""
        return [
            item
            for item in self._validated_profiles()
            if item["provider"] == "ollama" and "cloud" not in item["model"].casefold()
        ]

    def llama_profiles(self) -> list[dict]:
        """Local loopback llama.cpp profiles allowed for private vision."""
        return [
            item
            for item in self._validated_profiles()
            if item["provider"] == "llama_cpp" and "cloud" not in item["model"].casefold()
        ]

    def blocked_cloud_count(self) -> int:
        """Number of cloud profiles in this project intentionally withheld from Vision."""
        return sum(
            1
            for item in self._validated_profiles()
            if item["provider"] in ai_protocol.CLOUD or "cloud" in item["model"].casefold()
        )

    def _resolve_profile(self, identifier):
        if identifier is None or identifier == "":
            return "settings", None
        if self.profiles is None or not isinstance(identifier, str):
            raise ValueError("Perfil visual indisponível.")
        try:
            found = self.profiles(identifier)
        except (ValueError, OSError, TypeError):
            found = None
        if not isinstance(found, dict):
            raise ValueError("Perfil de IA não encontrado neste projeto.")
        valid = ai_protocol.profile(found)
        consent = getattr(self, "nvidia_consent", None)
        if valid["provider"] == "nvidia" and consent is not None and consent.allowed("vision"):
            return "nvidia_profile", valid
        if valid["provider"] in ai_protocol.CLOUD or "cloud" in valid["model"].casefold():
            raise ValueError(_CLOUD_REFUSAL)
        return ("llama_cpp" if valid["provider"] == "llama_cpp" else "ollama_profile"), valid

    @staticmethod
    def validate_settings(value):
        if not isinstance(value, dict) or set(value) != {"enabled", "url", "model"}:
            raise ValueError("Preferências visuais inválidas.")
        validated = LocalAISettings.validate(value)
        if (
            not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)?(?::[A-Za-z0-9][A-Za-z0-9_.-]*)?",
                validated["model"],
            )
            or "cloud" in validated["model"].casefold()
        ):
            raise ValueError("Selecione um nome de modelo local, sem cloud ou URLs.")
        from urllib.parse import urlparse

        parsed = urlparse(validated["url"])
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Porta local inválida.")
        return validated

    def settings(self):
        if self.path.is_symlink():
            raise ValueError("Arquivo de visão inválido.")
        if not self.path.exists():
            return {"enabled": False, "url": "http://127.0.0.1:11434", "model": "gemma4"}
        if self.path.stat().st_size > 4096:
            raise ValueError("Preferências visuais excedem o limite.")
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if (
                not isinstance(value, dict)
                or set(value) != {"version", "settings"}
                or type(value["version"]) is not int
                or value["version"] != 1
            ):
                raise ValueError("Formato de preferências visuais incompatível.")
            return self.validate_settings(value["settings"])
        except RecursionError as exc:
            raise ValueError("Preferências visuais inválidas.") from exc

    def publish(self):
        try:
            settings = self.settings()
            state = CapabilityState.READY if settings["enabled"] else CapabilityState.DISABLED
            if settings["enabled"] and self._model_error:
                state = CapabilityState.DEGRADED
            message = (
                "Visão local configurada; modelo verificado ao revisar, sem captura contínua."
                if settings["enabled"]
                else "Visão desativada. Revise as preferências no painel Visão."
            )
            if state is CapabilityState.DEGRADED:
                message = self._model_error
        except (OSError, ValueError, TypeError):
            state, message = (
                CapabilityState.DEGRADED,
                "Configuração de visão inválida; original preservado.",
            )
        self.capabilities.publish(CapabilityStatus("vision", state, message))

    def status(self):
        try:
            settings, error = self.settings(), None
        except (OSError, ValueError, TypeError):
            settings, error = None, "Configuração de visão inválida; original preservado."
        with self._lock:
            self._expire()
            return {
                **deepcopy(self._state),
                "busy": self._busy,
                "settings": settings,
                "configuration_error": error,
                "model_error": self._model_error,
                "ollama_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self.ollama_profiles()
                ],
                "llama_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self.llama_profiles()
                ],
                "nvidia_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self._validated_profiles()
                    if item["provider"] == "nvidia"
                ] if hasattr(self, "_validated_profiles") else [],
                "nvidia_vision_allowed": bool(
                    getattr(self, "nvidia_consent", None) and self.nvidia_consent.allowed("vision")
                ),
                "cloud_blocked": not (
                    getattr(self, "nvidia_consent", None) and self.nvidia_consent.allowed("vision")
                ),
                "blocked_cloud_count": self.blocked_cloud_count(),
            }

    def _expire(self):
        self._pending = {
            key: item for key, item in self._pending.items() if item["expires"] > time.monotonic()
        }

    def models(self):
        settings = self.settings()
        return OllamaClient(settings["url"], settings["model"], timeout_s=5).models()

    def preview(self, png, prompt, source, profile_id=None):
        engine, selected = self._resolve_profile(profile_id)
        if (
            not isinstance(prompt, str)
            or not prompt.strip()
            or len(prompt) > 2000
            or source not in {"file", "camera", "screen", "window"}
        ):
            raise ValueError("Escolha a origem e uma pergunta de até 2.000 caracteres.")
        image = validate_png(png)
        settings = self.settings()
        if not settings["enabled"]:
            raise ValueError("Habilite a visão local antes de revisar uma imagem.")
        with self._lock:
            if self._busy or self._closed:
                raise ValueError("Aguarde ou descarte o trabalho atual.")
            self._expire()
            if len(self._pending) >= 2:
                raise ValueError("Descarte as prévias anteriores ou aguarde cinco minutos.")
        target = selected if selected is not None else settings
        try:
            if engine == "nvidia_profile":
                identity = {"name": selected["model"], "digest": selected["model"]}
            elif engine == "llama_cpp":
                identity = edit_model.identity_info(edit_model.llama_identity(selected))
            else:
                identity = OllamaClient(
                    target["url"], target["model"], timeout_s=5
                ).vision_identity()
        except Exception:
            self._model_error = "Modelo visual indisponível/remoto/sem suporte. Revise nova prévia."
            self.publish()
            raise
        self._model_error = None
        self.publish()
        with self._lock:
            if self._closed or self._busy or self.settings() != settings:
                raise ValueError("Configuração mudou; revise novamente.")
            if selected is not None:
                resolved_engine, resolved_profile = self._resolve_profile(selected["id"])
                if resolved_engine != engine or resolved_profile != selected:
                    raise ValueError("Perfil visual mudou; revise novamente.")
            value = {
                "settings": settings,
                "engine": engine,
                "profile": deepcopy(selected),
                "target_url": target["url"],
                "target_model": target["model"],
                "profile_name": selected["name"] if selected is not None else None,
                "identity": identity,
                "image": image,
                "prompt": prompt,
                "source": source,
            }
            identifier, signature = secrets.token_hex(16), digest(value)
            self._pending[identifier] = {
                "value": value,
                "hash": signature,
                "expires": time.monotonic() + 300,
            }
            return {
                "request_id": identifier,
                "payload_hash": signature,
                "sha256": image["sha256"],
                "width": image["width"],
                "height": image["height"],
                "bytes": image["bytes"],
                "png": image["png"],
                "prompt": prompt,
                "source": source,
                "identity": deepcopy(identity),
                "settings": dict(settings),
                "engine": engine,
                "profile_name": selected["name"] if selected is not None else None,
                "target_url": target["url"],
                "target_model": target["model"],
            }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if not item or item["hash"] != parameters.get("payload_hash"):
            raise ValueError("Prévia ausente, alterada, expirada ou descartada.")
        return item["value"]

    def summary(self, action, parameters):
        if action == "save":
            value = self.validate_settings(parameters.get("settings"))
            return (
                f"Salvar visão deste projeto: habilitada={value['enabled']}, "
                f"modelo={value['model']}, endereço={value['url']}. "
                "Não capturar, baixar ou analisar imagens."
            )
        if action == "pull":
            if parameters.get("settings_hash") != digest(self.settings()):
                raise ValueError("Preferências mudaram.")
            return (
                f"Solicitar ao Ollama local o download de {self.settings()['model']}. "
                "Pode acessar a internet e consumir disco; não enviar imagens "
                "nem habilitar análise automaticamente."
            )
        if action != "analyze":
            raise ValueError("Ação visual inválida.")
        with self._lock:
            item = self._draft(parameters)
            dims = f"{item['image']['width']}×{item['image']['height']}"
            if item.get("engine") == "llama_cpp":
                return (
                    f"Enviar o PNG revisado ({dims}) e a pergunta ao perfil llama.cpp local "
                    f"{item['profile_name']} ({item['target_model']}, {item['target_url']}). "
                    "Sem nuvem, identificação facial, ferramentas ou gravação da imagem no projeto."
                )
            if item.get("engine") == "ollama_profile":
                return (
                    f"Enviar o PNG revisado ({dims}) e a pergunta ao perfil Ollama local "
                    f"{item['profile_name']} ({item['target_model']}, {item['target_url']}). "
                    "Sem nuvem, identificação facial, ferramentas ou gravação da imagem no projeto."
                )
            return (
                f"Enviar o PNG revisado ({dims}) "
                f"e a pergunta ao Ollama local {item['settings']['model']}. "
                "Sem identificação facial, ferramentas ou gravação da imagem no projeto."
            )

    def __call__(self, proposal):
        allowed = (
            proposal.capability == "vision_settings" and proposal.action in {"save", "pull"}
        ) or (proposal.capability == "vision" and proposal.action == "analyze")
        if not allowed:
            return ExecutionReceipt(
                EffectState.FAILED, "Proposta visual inválida.", {"execution_skipped": True}
            )
        try:
            with self._lock:
                if self._busy or self._closed or len(self._receipts) >= 20:
                    raise ValueError("Aguarde o trabalho e a auditoria pendentes.")
                action, parameters = proposal.action, proposal.parameters
                self.summary(action, parameters)
                if action == "save":
                    if parameters.get("settings_hash") != digest(self.settings()):
                        raise ValueError("Preferências mudaram; revise novamente.")
                    settings = self.validate_settings(parameters.get("settings"))
                    temporary = self.path.with_suffix(".tmp")
                    if self.path.is_symlink() or temporary.is_symlink():
                        raise ValueError("Arquivo de visão inválido.")
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    temporary.write_text(
                        json.dumps({"version": 1, "settings": settings}), encoding="utf-8"
                    )
                    temporary.replace(self.path)
                    self._model_error = None
                    self.discard()
                    self.publish()
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Preferências de visão salvas; nenhuma captura ou inferência iniciada.",
                        {"state_verified": True},
                    )
                item = (
                    self._pending.pop(parameters["request_id"])["value"]
                    if action == "analyze"
                    else {"settings": self.settings()}
                )
                if (
                    item["settings"] != self.settings()
                    or not item["settings"]["enabled"]
                    and action == "analyze"
                ):
                    raise ValueError("Preferências mudaram; revise novamente.")
                if action == "analyze" and item.get("profile") is not None:
                    resolved_engine, resolved_profile = self._resolve_profile(item["profile"]["id"])
                    if resolved_engine != item["engine"] or resolved_profile != item["profile"]:
                        raise ValueError("Perfil visual mudou; revise novamente.")
                self._busy, self._cancel = True, Event()
                self._state = {
                    "state": "analyzing" if action == "analyze" else "downloading",
                    "message": "Trabalho local iniciado; aguarde o recibo final.",
                    "result": None,
                }
                self._thread = Thread(
                    target=self._work,
                    args=(action, item, self._cancel),
                    daemon=True,
                    name="jarvis-local-vision",
                )
                try:
                    self._thread.start()
                except Exception:
                    self._busy = False
                    self._thread = None
                    self._state = {
                        "state": "failed",
                        "message": "Worker não iniciado; nenhum envio realizado.",
                        "result": None,
                    }
                    raise
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return ExecutionReceipt(
                EffectState.FAILED,
                "Revisão visual inválida ou indisponível; revise novamente antes de tentar.",
                {"execution_skipped": True},
            )
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Trabalho visual autorizado iniciado; ainda não é resultado confirmado.",
            {},
        )

    def _check_runtime_target(self, item, config):
        if self.settings() != config:
            raise ValueError("Configuração mudou.")
        if item.get("profile") is not None:
            resolved_engine, resolved_profile = self._resolve_profile(item["profile"]["id"])
            if resolved_engine != item["engine"] or resolved_profile != item["profile"]:
                raise ValueError("Perfil visual mudou.")

    def _work(self, action, item, cancel):
        attempted = False
        result = None
        try:
            config = item["settings"]
            if action == "pull":
                metadata = OllamaClient(config["url"], config["model"], timeout_s=5)
                client = OllamaClient(config["url"], config["model"], timeout_s=600)
                if cancel.is_set():
                    raise InterruptedError()
                self._check_runtime_target(item, config)
                if cancel.is_set():
                    raise InterruptedError()
                attempted = True
                client.pull()
                identity = metadata.vision_identity()
                result = {"kind": "download", "identity": identity}
            elif item.get("engine") == "nvidia_profile":
                from .nvidia_cloud import describe_image, profile_key

                profile = item["profile"]
                if cancel.is_set():
                    raise InterruptedError()
                self._check_runtime_target(item, config)
                if cancel.is_set():
                    raise InterruptedError()
                attempted = True
                text = describe_image(
                    profile_key(str(self.path.parent), profile),
                    item["image"]["png"],
                    item["prompt"],
                    model=profile["model"],
                )
                if cancel.is_set():
                    raise InterruptedError()
                result = {
                    "kind": "analysis",
                    "text": text,
                    "identity": item["identity"],
                    "sha256": item["image"]["sha256"],
                    "prompt": item["prompt"],
                    "source": item["source"],
                }
            elif item.get("engine") == "llama_cpp":
                profile = item["profile"]
                if cancel.is_set():
                    raise InterruptedError()
                self._check_runtime_target(item, config)
                if edit_model.identity_info(edit_model.llama_identity(profile)) != item["identity"]:
                    raise ValueError("Modelo mudou.")
                if cancel.is_set():
                    raise InterruptedError()
                attempted = True
                text = edit_model.llama_describe_image(
                    profile, item["image"]["png"], item["prompt"], timeout=90
                )
                if cancel.is_set():
                    raise InterruptedError()
                if edit_model.identity_info(edit_model.llama_identity(profile)) != item["identity"]:
                    raise ValueError("Modelo mudou.")
                result = {
                    "kind": "analysis",
                    "text": text,
                    "identity": item["identity"],
                    "sha256": item["image"]["sha256"],
                    "prompt": item["prompt"],
                    "source": item["source"],
                }
            else:
                target = item.get("profile") or config
                metadata = OllamaClient(target["url"], target["model"], timeout_s=5)
                client = OllamaClient(target["url"], target["model"], timeout_s=90)
                if cancel.is_set():
                    raise InterruptedError()
                self._check_runtime_target(item, config)
                if metadata.vision_identity() != item["identity"]:
                    raise ValueError("Modelo mudou.")
                if cancel.is_set():
                    raise InterruptedError()
                attempted = True
                text = client.describe_image(item["image"]["png"], item["prompt"])
                if cancel.is_set():
                    raise InterruptedError()
                if metadata.vision_identity() != item["identity"]:
                    raise ValueError("Modelo mudou.")
                result = {
                    "kind": "analysis",
                    "text": text,
                    "identity": item["identity"],
                    "sha256": item["image"]["sha256"],
                    "prompt": item["prompt"],
                    "source": item["source"],
                }
            with self._lock:
                if cancel.is_set() or self._closed:
                    raise InterruptedError()
                self._check_runtime_target(item, config)
                is_llama = item.get("engine") == "llama_cpp"
                ready_msg = (
                    "llama.cpp local retornou texto; não comprova fatos nem autoriza ações."
                    if is_llama
                    else "Ollama retornou texto; não comprova fatos nem autoriza ações."
                )
                self._state = {
                    "state": "ready",
                    "message": ready_msg,
                    "result": result,
                }
                self._model_error = None
                receipt = ExecutionReceipt(
                    EffectState.CONFIRMED,
                    (
                        "llama.cpp local retornou texto visual."
                        if is_llama
                        else "Ollama local retornou texto visual."
                    )
                    if action == "analyze"
                    else "Modelo visual instalado e verificado no Ollama local.",
                    {"state_verified": True},
                )
                self._receipts.append(("Visão local: resultado autorizado", receipt))
        except Exception:
            with self._lock:
                if not cancel.is_set() and not self._closed:
                    self._model_error = (
                        "Modelo/configuração indisponível ou alterado. Revise nova prévia."
                    )
                state = EffectState.UNCERTAIN if attempted else EffectState.FAILED
                message = (
                    "Trabalho descartado/interrompido. Inferência ou download solicitado "
                    "pode ter ocorrido; confira antes de repetir."
                    if attempted
                    else "Não enviado: configuração/modelo indisponível ou revisão cancelada."
                )
                self._state = {
                    "state": "cancelled" if cancel.is_set() else "failed",
                    "message": message,
                    "result": None,
                }
                self._receipts.append(
                    (
                        "Visão local: trabalho encerrado",
                        ExecutionReceipt(
                            state, message, {} if attempted else {"execution_skipped": True}
                        ),
                    )
                )
        finally:
            item.clear()  # Drop raw image/prompt references when the request settles.
            with self._lock:
                self._busy = False

    def discard(self):
        with self._lock:
            self._pending.clear()
            self._cancel.set()
            self._state = {
                "state": "cancelling" if self._busy else "idle",
                "message": "Resultado descartado; solicitação enviada pode continuar no servidor local.",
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
