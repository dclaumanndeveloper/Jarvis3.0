"""Preferências locais do Ollama, persistidas fora dos workspaces."""
import json
from .ollama import OllamaClient, OllamaError
from .conversation import DeterministicResponder, LocalAIResponder
from .capabilities import CapabilityStatus, CapabilityState


class LocalAISettings:
    def __init__(self, settings, runtime, capabilities):
        self.path = settings.data_dir / "local-ai.json"
        self.runtime, self.capabilities = runtime, capabilities
        self.value = {"enabled": settings.local_ai_enabled, "url": settings.ollama_url, "model": settings.ollama_model}
        self.detail = "IA local desativada."
        if self.path.exists():
            try:
                self.value = self.validate(json.loads(self.path.read_text(encoding="utf-8")))
            except (ValueError, TypeError, OSError):
                self.value["enabled"] = False
                self.detail = "Configuração salva inválida; revise em Sistema → IA local."

    @staticmethod
    def validate(value):
        from urllib.parse import urlparse
        if not isinstance(value, dict) or not isinstance(value.get("enabled"), bool):
            raise ValueError("Ativação inválida.")
        url, model = value.get("url"), value.get("model")
        if not isinstance(url, str) or not isinstance(model, str) or not model.strip() or len(model) > 120:
            raise ValueError("Endereço ou modelo inválido.")
        parsed = urlparse(url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
            raise ValueError("Use somente um endereço HTTP local, sem caminho ou credenciais.")
        return {"enabled": value["enabled"], "url": url.rstrip("/"), "model": model.strip()}

    def snapshot(self):
        return {**self.value, "detail": self.detail}

    def test(self, value):
        value = self.validate(value)
        models = OllamaClient(value["url"], value["model"], timeout_s=5).models()
        return {"models": models, "selected_available": value["model"] in models, "detail": "Ollama conectado."}

    def apply(self):
        responder = DeterministicResponder(self.capabilities)
        state = CapabilityState.DISABLED
        self.detail = "IA local desativada."
        if self.value["enabled"]:
            try:
                result = self.test(self.value)
                if not result["selected_available"]:
                    raise OllamaError("Modelo selecionado não está instalado no Ollama.")
                observability = getattr(self.runtime, "observability", None)
                breaker = None if observability is None else observability.breakers.get("local_ai_conversation", enforced=True)
                responder = LocalAIResponder(responder, OllamaClient(self.value["url"], self.value["model"]), breaker=breaker)
                state, self.detail = CapabilityState.READY, f"Ollama local: {self.value['model']}."
            except (OllamaError, ValueError) as exc:
                state, self.detail = CapabilityState.DEGRADED, str(exc)
        self.capabilities.publish(CapabilityStatus("local_ai", state, self.detail))
        self.runtime.set_responder(responder)

    def save(self, value):
        value = self.validate(value)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value), encoding="utf-8")
        temporary.replace(self.path)
        self.value = value
        self.apply()
        return self.snapshot()
