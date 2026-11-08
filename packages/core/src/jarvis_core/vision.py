"""Optional local vision: sealed single-frame review, no automatic actions."""

import hashlib
import json
import re
import secrets
import time
from collections import deque
from copy import deepcopy
from pathlib import Path
from threading import Event, RLock, Thread

from .capabilities import CapabilityState, CapabilityStatus
from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient
from .receipts import EffectState, ExecutionReceipt
from .vision_png import validate_png


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class LocalVision:
    def __init__(self, workspace: Path, capabilities):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve ser absoluto.")
        self.path = workspace / "vision.json"
        self.project_id = workspace.name
        self.capabilities = capabilities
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
            }

    def _expire(self):
        self._pending = {
            key: item for key, item in self._pending.items() if item["expires"] > time.monotonic()
        }

    def models(self):
        settings = self.settings()
        return OllamaClient(settings["url"], settings["model"], timeout_s=5).models()

    def preview(self, png, prompt, source):
        if (
            not isinstance(prompt, str)
            or not prompt.strip()
            or len(prompt) > 2000
            or source not in {"file", "camera", "screen"}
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
        try:
            identity = OllamaClient(
                settings["url"], settings["model"], timeout_s=5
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
            value = {
                "settings": settings,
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
            return (
                f"Enviar o PNG revisado ({item['image']['width']}×{item['image']['height']}) "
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

    def _work(self, action, item, cancel):
        attempted = False
        result = None
        try:
            config = item["settings"]
            metadata = OllamaClient(config["url"], config["model"], timeout_s=5)
            client = OllamaClient(
                config["url"], config["model"], timeout_s=90 if action == "analyze" else 600
            )
            if cancel.is_set():
                raise InterruptedError()
            if action == "analyze" and metadata.vision_identity() != item["identity"]:
                raise ValueError("Modelo mudou.")
            if self.settings() != config:
                raise ValueError("Configuração mudou.")
            if cancel.is_set():
                raise InterruptedError()
            attempted = True
            if action == "pull":
                client.pull()
                identity = metadata.vision_identity()
                result = {"kind": "download", "identity": identity}
            else:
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
                if self.settings() != config:
                    raise ValueError("Configuração mudou.")
                self._state = {
                    "state": "ready",
                    "message": "Ollama retornou texto; não comprova fatos nem autoriza ações.",
                    "result": result,
                }
                self._model_error = None
                receipt = ExecutionReceipt(
                    EffectState.CONFIRMED,
                    "Ollama local retornou texto visual."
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
                "message": "Resultado descartado; solicitação enviada pode continuar no Ollama.",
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
