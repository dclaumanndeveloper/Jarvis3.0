"""Isolated subprocess worker for bounded cloud text/JSON calls (Meetings & PlanAssistant)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from threading import Timer

from . import ai_protocol, ai_worker, edit_model


def execute_request(request, *, vault=None, cloud_http=None) -> dict:
    """Validate inputs, load project keyring API key only here, and execute one cloud request."""
    if not isinstance(request, dict):
        return {
            "error": "Pedido cloud inválido.",
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    try:
        profile = ai_protocol.profile(request.get("config"))
        if profile["provider"] not in ai_protocol.CLOUD:
            raise ValueError("Provedor não suportado.")
        service_name = ai_worker.service(request.get("workspace"), profile)
    except (ValueError, KeyError, TypeError, ai_worker.Refused):
        return {
            "error": "Perfil ou projeto cloud inválido.",
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    system = request.get("system")
    user = request.get("user")
    json_mode = request.get("json_mode")
    max_tokens = request.get("max_tokens")
    if (
        not isinstance(system, str)
        or not system.strip()
        or len(system) > 4000
        or "\0" in system
        or not isinstance(user, str)
        or not user.strip()
        or len(user) > 16000
        or "\0" in user
        or type(json_mode) is not bool
        or type(max_tokens) is not int
        or not 1 <= max_tokens <= 8192
    ):
        return {
            "error": "Entrada inválida para provedor cloud.",
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    try:
        store = vault if vault is not None else ai_worker.backend()
    except ai_worker.Refused as error:
        return {
            "error": str(error)[:300],
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    try:
        key = store.get_password(service_name, "api-key")
    except Exception:
        return {
            "error": "Não foi possível ler a chave no cofre do sistema; nada foi enviado.",
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    if not isinstance(key, str) or not ai_protocol.KEY.fullmatch(key):
        return {
            "error": (
                "Chave ausente ou inválida no cofre deste perfil. "
                "Cadastre-a em Sistema → Provedores de IA."
            ),
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    sent = False
    try:
        from .secret_scanner import mask_secrets

        masked_user, _ = mask_secrets(user, include_pii=True)
        sent = True
        text = (cloud_http or edit_model.cloud_complete)(
            profile,
            system,
            masked_user,
            key,
            max_tokens=max_tokens,
            timeout=165,
            json_mode=json_mode,
        )
        text, _ = mask_secrets(text, include_pii=False)
        if json_mode:
            try:
                parsed = json.loads(text)
            except (ValueError, RecursionError):
                raise edit_model.CloudEditUncertain(
                    "A resposta do provedor cloud não é JSON válido; sem repetição automática."
                ) from None
            if not isinstance(parsed, dict):
                raise edit_model.CloudEditUncertain(
                    "A resposta do provedor cloud não é um objeto JSON válido; "
                    "sem repetição automática."
                )
        return {"result": text, "sent": True}
    except edit_model.CloudEditRefused as error:
        return {
            "error": str(error)[:300],
            "sent": not bool(error.pre_send),
            "applied": False,
            "pre_send": bool(error.pre_send),
        }
    except edit_model.CloudEditUncertain as error:
        return {
            "error": str(error)[:300],
            "sent": True,
            "applied": True,
            "pre_send": False,
        }
    except Exception:
        return {
            "error": (
                "Chamada cloud interrompida ou inválida; o provedor pode ter recebido "
                "o pedido e cobrado a chamada. Sem repetição automática."
            ),
            "sent": sent,
            "applied": sent,
            "pre_send": not sent,
        }


def run_cloud_worker(request, *, timeout=180) -> dict:
    """Spawn a fresh worker subprocess with bounded stdin/stdout and hard timeout."""
    process = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.meeting_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    deadline, pending = time.monotonic() + timeout, json.dumps(request).encode()
    try:
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Tempo limite atingido na chamada cloud.")
            try:
                output, _ = process.communicate(input=pending, timeout=0.1)
                if process.returncode != 0 or len(output) > 200_000:
                    raise ValueError("Worker indisponível ou resposta excede limite.")
                parsed = json.loads(output)
                if not isinstance(parsed, dict):
                    raise ValueError("Resposta do worker inválida.")
                return parsed
            except subprocess.TimeoutExpired:
                pending = None
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()


def main() -> None:
    watchdog = Timer(180, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(160_001)
        if len(raw) > 160_000:
            raise ValueError("Entrada excede limite.")
        output = execute_request(json.loads(raw))
    except Exception:
        output = {
            "error": "Entrada inválida para o worker de IA.",
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
