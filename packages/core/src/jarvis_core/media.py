"""Reviewed system volume, media sessions and keys through one bounded Windows worker."""

import json
import re
import subprocess
import sys

from .capabilities import CapabilityState
from .receipts import EffectState, ExecutionReceipt

KEYS = ("play_pause", "next", "previous")
COMMANDS = ("play", "pause", "next", "previous")
STATES = {"Playing", "Paused", "Stopped", "Closed", "Opened", "Changing"}
UNSUPPORTED = "Volume e mídia disponíveis somente no Windows nesta entrega."



VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_VIDEO_LINK = re.compile(
    r"https://(?:(?:www\.|m\.)?youtube\.com/(?:watch\?(?:[^\s#]*&)?v=|shorts/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])"
)


def youtube_video_id(text):
    """Phase 16.5: the one video id of a YouTube link typed by the user, or None."""
    found = {match[1] for match in _VIDEO_LINK.finditer(text or "")}
    return found.pop() if len(found) == 1 else None

class MediaError(ValueError):
    """Worker failed; ``applied`` tells whether an effect may have happened."""

    def __init__(self, applied, reason=None):
        super().__init__("Controle de volume/mídia indisponível.")
        self.applied, self.reason = applied, reason


def run_media_worker(value):
    """Run one operation with a short deadline; never retried here.

    Session operations start Windows PowerShell and may observe the player for
    up to 1.5 seconds, so they get fifteen seconds instead of five.
    """
    writes = value.get("action") not in {"status", "sessions"}
    deadline = 15 if value.get("action") in {"sessions", "session"} else 5
    child = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.media_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        output, _ = child.communicate(input=json.dumps(value).encode(), timeout=deadline)
        if len(output) > 65536:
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
        reason = result.get("reason") if isinstance(result, dict) else None
        raise MediaError(
            applied if isinstance(applied, bool) else writes,
            reason if isinstance(reason, str) else None,
        )
    return result


def _line(value, limit):
    return (
        isinstance(value, str)
        and 1 <= len(value) <= limit
        and value == value.strip()
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


def _sessions(result):
    items, current = result.get("sessions"), result.get("current_app_id")
    if not isinstance(items, list) or len(items) > 32 or not isinstance(current, str):
        raise MediaError(False)
    cleaned = []
    for item in items:
        if (
            not isinstance(item, dict)
            or not _line(item.get("app_id"), 512)
            or not isinstance(item.get("title"), str)
            or len(item["title"]) > 160
            or item.get("state") not in STATES | {None}
        ):
            raise MediaError(False)
        cleaned.append({key: item[key] for key in ("app_id", "title", "state")})
    return {"sessions": cleaned, "current_app_id": current[:512]}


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

    Volume and mute are read back and may be ``confirmed``. A media-session
    command is ``confirmed`` only when the bridge observes the new state in the
    reviewed session. A media key or an opened search only reaches the
    operating system and stays ``dispatched``. Nothing runs at startup or
    without an approval.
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

    def sessions(self):
        """Read-only Windows media-session listing; raises ValueError when unavailable."""
        if not self._ready():
            raise ValueError(UNSUPPORTED if not self.supported else "Volume e mídia indisponíveis.")
        try:
            return _sessions(self._worker({"action": "sessions"}))
        except MediaError:
            raise ValueError("Sessões de mídia do Windows indisponíveis.") from None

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
        if (
            action == "session"
            and set(parameters) == {"command", "app_id"}
            and parameters["command"] in COMMANDS
            and _line(parameters["app_id"], 512)
        ):
            return {"action": action, **parameters}
        if (
            action == "open_video"
            and set(parameters) == {"video_id"}
            and isinstance(parameters["video_id"], str)
            and VIDEO_ID.fullmatch(parameters["video_id"])
        ):
            return {"action": action, "video_id": parameters["video_id"]}
        if action == "open_search" and set(parameters) == {"query"}:
            if _line(parameters["query"], 200):
                return {"action": action, "query": parameters["query"]}
        raise ValueError("Ação de volume/mídia inválida.")

    @staticmethod
    def _session_receipt(request, result):
        evidence = {"app_id": request["app_id"], "command": request["command"]}
        accepted, observed = result.get("accepted"), result.get("observed")
        state = result.get("state")
        if type(accepted) is not bool or type(observed) is not bool or state not in STATES | {None}:
            raise MediaError(True)
        if not accepted:
            return ExecutionReceipt(
                EffectState.FAILED,
                "A sessão de mídia recusou o comando.",
                {"state_verified": False, **evidence},
            )
        if not observed:
            return ExecutionReceipt(
                EffectState.DISPATCHED,
                "Comando aceito pela sessão de mídia; o efeito não foi observado. "
                "Confira o player antes de repetir.",
                {"state_verified": False, **evidence},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Efeito observado na sessão de mídia"
            + (f" (estado {state})." if state else "."),
            {"state_verified": True, "observed_state": state, **evidence},
        )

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
            if request["action"] == "open_video":
                return ExecutionReceipt(
                    EffectState.DISPATCHED,
                    "Vídeo do YouTube entregue ao navegador padrão. A abertura e a reprodução não "
                    "são verificadas.",
                    {"state_verified": False, "video_id": request["video_id"]},
                )
            if request["action"] == "open_search":
                return ExecutionReceipt(
                    EffectState.DISPATCHED,
                    "Busca do YouTube entregue ao navegador padrão. A abertura da página e a "
                    "reprodução não são verificadas.",
                    {"state_verified": False},
                )
            if request["action"] == "session":
                return self._session_receipt(request, result)
            state = _state(result)
        except MediaError as exc:
            if not exc.applied:
                message = {
                    "missing": "A sessão de mídia revisada não está mais ativa; nada foi enviado.",
                    "ambiguous": "Sessão de mídia ambígua; nada foi enviado. Liste as sessões.",
                    "unsupported": "A sessão de mídia não oferece esse controle; nada foi enviado.",
                }.get(exc.reason, "Controle de áudio/mídia indisponível; nada foi alterado.")
                return ExecutionReceipt(EffectState.FAILED, message, skipped)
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
