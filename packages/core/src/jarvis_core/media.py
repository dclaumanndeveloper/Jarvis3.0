"""Reviewed system volume and media keys through one bounded Windows worker."""

import json
import subprocess
import sys

from .capabilities import CapabilityState
from .receipts import EffectState, ExecutionReceipt

KEYS = ("play_pause", "next", "previous")
UNSUPPORTED = "Volume e mídia disponíveis somente no Windows nesta entrega."


class MediaError(ValueError):
    """Worker failed; ``applied`` tells whether an effect may have happened."""

    def __init__(self, applied):
        super().__init__("Controle de volume/mídia indisponível.")
        self.applied = applied


def run_media_worker(value):
    """Run one operation with a five-second deadline; never retried here."""
    writes = value.get("action") != "status"
    child = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.media_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        output, _ = child.communicate(input=json.dumps(value).encode(), timeout=5)
        if len(output) > 4096:
            raise MediaError(writes)
        result = json.loads(output)
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        if isinstance(exc, MediaError):
            raise
        # Silence, garbage or deadline after a write request may hide an effect.
        raise MediaError(writes) from None
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)
    if not isinstance(result, dict) or result.get("ok") is not True or child.returncode:
        applied = result.get("applied") if isinstance(result, dict) else None
        raise MediaError(applied if isinstance(applied, bool) else writes)
    return result


def _state(result):
    volume, muted = result.get("volume"), result.get("muted")
    if (
        not isinstance(volume, int)
        or isinstance(volume, bool)
        or not 0 <= volume <= 100
        or not isinstance(muted, bool)
    ):
        raise MediaError(True)
    return {"volume": volume, "muted": muted}


class MediaControl:
    """Executor for capability ``media``; each action is one confirmed proposal.

    Volume and mute are read back and may be ``confirmed``. A media key only
    reaches the operating system: it stays ``dispatched`` because no player
    state is observed. Nothing runs at startup or without an approval.
    """

    def __init__(self, capabilities, *, worker=run_media_worker, platform=sys.platform):
        self.capabilities, self._worker = capabilities, worker
        self.supported = platform == "win32"

    def _ready(self):
        return (
            self.supported and self.capabilities.status("media").state is CapabilityState.READY
        )

    def status(self):
        """Read-only volume/mute query; raises ValueError when unavailable."""
        if not self._ready():
            raise ValueError(UNSUPPORTED if not self.supported else "Volume e mídia indisponíveis.")
        try:
            return _state(self._worker({"action": "status"}))
        except MediaError:
            raise ValueError(
                "Não foi possível ler o volume do dispositivo de saída padrão."
            ) from None

    @staticmethod
    def _request(action, parameters):
        parameters = dict(parameters)
        level = parameters.get("level")
        if (
            action == "set_volume"
            and set(parameters) == {"level"}
            and isinstance(level, int)
            and not isinstance(level, bool)
            and 0 <= level <= 100
        ):
            return {"action": action, "level": level}
        if (
            action == "set_mute"
            and set(parameters) == {"muted"}
            and isinstance(parameters["muted"], bool)
        ):
            return {"action": action, "muted": parameters["muted"]}
        if action == "key" and set(parameters) == {"key"} and parameters["key"] in KEYS:
            return {"action": action, "key": parameters["key"]}
        raise ValueError("Ação de volume/mídia inválida.")

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "media":
                raise ValueError("Ação de volume/mídia inválida.")
            request = self._request(proposal.action, proposal.parameters)
        except ValueError as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), skipped)
        if not self._ready():
            return ExecutionReceipt(
                EffectState.FAILED,
                UNSUPPORTED if not self.supported else "Volume e mídia indisponíveis.",
                skipped,
            )
        try:
            result = self._worker(request)
            if request["action"] == "key":
                return ExecutionReceipt(
                    EffectState.DISPATCHED,
                    "Tecla de mídia enviada ao Windows. O efeito no aplicativo de mídia "
                    "não é verificado; confira antes de repetir.",
                    {"state_verified": False, "key": request["key"]},
                )
            state = _state(result)
        except MediaError as exc:
            if not exc.applied:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Controle de áudio padrão indisponível; nada foi alterado.",
                    skipped,
                )
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Comando de volume/mídia interrompido; o efeito pode ter ocorrido. "
                "Confira o sistema antes de repetir. Sem nova tentativa automática.",
            )
        label = f"Volume do sistema em {state['volume']}%, " + (
            "som silenciado." if state["muted"] else "som ativo."
        )
        # Endpoints may quantize the scalar; one point of difference is the same step.
        verified = (
            abs(state["volume"] - request["level"]) <= 1
            if request["action"] == "set_volume"
            else state["muted"] is request["muted"]
        )
        if not verified:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Comando enviado, mas a leitura posterior difere do pedido. " + label,
                {"state_verified": False, **state},
            )
        return ExecutionReceipt(EffectState.CONFIRMED, label, {"state_verified": True, **state})
