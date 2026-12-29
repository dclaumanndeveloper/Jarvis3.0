"""One bounded vault or inference operation. No tools, retries or fallback."""

import hashlib
import json
import os
import sys
from pathlib import Path
from threading import Timer
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .ai_protocol import CLOUD, KEY, SYSTEM, endpoint, profile, text

_STATE = {"applied": False}


class Refused(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OSError("Redirecionamento recusado.")


def service(workspace, value):
    if not isinstance(workspace, str) or not Path(workspace).is_absolute():
        raise Refused("Projeto inválido.")
    return (
        "Jarvis3.AI."
        + hashlib.sha256(str(Path(workspace).resolve()).encode()).hexdigest()
        + "."
        + value["provider"]
        + "."
        + value["id"]
    )


def backend():
    from .calendar_auth import CalendarVault

    try:
        return CalendarVault.backend()
    except Exception:
        raise Refused(
            "Cofre do sistema indisponível. Instale o extra ai e habilite o cofre; "
            "não há arquivo de chaves."
        ) from None


def infer(value, prompt, key="", *, opener=None, history=None, max_tokens=1024, timeout=15):
    from .secret_scanner import mask_secrets

    value, prompt = profile(value), text(prompt)
    prompt, _ = mask_secrets(prompt, include_pii=(value["provider"] in CLOUD))
    messages = [{"role": "system", "content": SYSTEM}]
    if isinstance(history, list):
        for item in history[:12]:
            if (
                isinstance(item, dict)
                and item.get("role") in {"user", "assistant"}
                and isinstance(item.get("content"), str)
                and item["content"].strip()
            ):
                messages.append({"role": item["role"], "content": item["content"][:4000]})
    messages.append({"role": "user", "content": prompt})
    payload = {"model": value["model"], "messages": messages, "stream": False}
    token_limit = max_tokens if type(max_tokens) is int and 1 <= max_tokens <= 2048 else 1024
    if value["provider"] == "ollama":
        # Refuse Ollama remote aliases using the server's own metadata before sending text.
        from .ollama import OllamaClient

        OllamaClient(value["url"], value["model"], timeout_s=5).text_identity()
        payload["options"] = {"num_predict": token_limit}
        payload["keep_alive"] = 0
    else:
        payload["max_completion_tokens" if value["provider"] == "openai" else "max_tokens"] = token_limit
        if value["provider"] == "openai":
            payload["store"] = False
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if value["provider"] in CLOUD:
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise Refused("Chave ausente ou inválida no cofre deste perfil.")
        headers["Authorization"] = "Bearer " + key
    request = Request(
        endpoint(value), data=json.dumps(payload).encode(), headers=headers, method="POST"
    )
    _STATE["applied"] = True
    try:
        with (opener or build_opener(ProxyHandler({}), NoRedirect())).open(
            request, timeout=timeout if type(timeout) in {int, float} and 1 <= timeout <= 60 else 15
        ) as response:
            raw = response.read(65537)
    except HTTPError as error:
        with error:
            if error.code in {400, 401, 403, 404, 422}:
                _STATE["applied"] = False
                raise Refused(
                    "Provedor recusou o pedido. Confira chave, modelo e compatibilidade; "
                    "sem fallback."
                ) from None
        raise OSError("Provedor") from None
    data = json.loads(raw) if len(raw) <= 65536 else None
    if value["provider"] == "ollama":
        message = data.get("message") if isinstance(data, dict) else None
        finished = (
            isinstance(data, dict)
            and data.get("done") is True
            and data.get("done_reason") == "stop"
        )
    else:
        choices = data.get("choices") if isinstance(data, dict) else None
        choice = (
            choices[0]
            if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict)
            else {}
        )
        message, finished = choice.get("message"), choice.get("finish_reason") == "stop"
    content = message.get("content") if isinstance(message, dict) else None
    if (
        not finished
        or not isinstance(content, str)
        or not content.strip()
        or len(content) > 9500
        or message.get("tool_calls")
        or message.get("function_call")
        or message.get("refusal")
        or message.get("role") != "assistant"
    ):
        raise OSError("Resposta incompleta, com ferramentas ou incompatível.")
    cleaned = content.strip().replace(key, "[chave removida]") if key else content.strip()
    masked, _ = mask_secrets(cleaned, include_pii=False)
    return masked


def operate(request, *, vault=None, http=infer):
    _STATE["applied"] = False
    if not isinstance(request, dict) or request.get("action") not in {"save", "forget", "generate"}:
        raise Refused("Operação inválida.")
    action = request["action"]
    expected = {"workspace", "profile", "action"} | (
        {"key"} if action == "save" else {"text"} if action == "generate" else set()
    )
    optional = {"history", "max_tokens", "timeout", "text_limit"}
    if action == "generate":
        if not expected <= set(request) or set(request) - expected - optional:
            raise Refused("Pedido inválido.")
    elif set(request) != expected:
        raise Refused("Pedido inválido.")
    value = profile(request["profile"])
    name = service(request["workspace"], value)
    cloud = value["provider"] in CLOUD
    if action == "generate":
        limit = request.get("text_limit", 4000)
        prompt = text(request["text"], limit=limit if limit in {4000, 8000} else 4000)
        key = (vault or backend()).get_password(name, "api-key") if cloud else ""
        if cloud and (not isinstance(key, str) or not KEY.fullmatch(key)):
            raise Refused(
                "Chave ausente no cofre deste perfil. Cadastre-a em Sistema → Provedores de IA."
            )
        extra = {}
        if isinstance(request.get("history"), list):
            extra["history"] = request["history"]
        if "max_tokens" in request:
            extra["max_tokens"] = request["max_tokens"]
        if "timeout" in request:
            extra["timeout"] = request["timeout"]
        return {"ok": True, "text": http(value, prompt, key, **extra)}
    if not cloud:
        raise Refused("Este provedor local não usa chave.")
    vault = vault or backend()
    if action == "save":
        key = request["key"] or vault.get_password(name, "api-key")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise Refused("Informe uma chave válida para cadastrar este perfil cloud.")
        _STATE["applied"] = True
        vault.set_password(name, "api-key", key)
        if vault.get_password(name, "api-key") != key:
            raise OSError("Cofre")
    else:
        if vault.get_password(name, "api-key") is not None:
            _STATE["applied"] = True
            vault.delete_password(name, "api-key")
        if vault.get_password(name, "api-key") is not None:
            raise OSError("Cofre")
    return {"ok": True}


def main():
    Timer(70, lambda: os._exit(124)).start()
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise Refused("Pedido excessivo.")
        result = operate(json.loads(raw))
    except Refused as error:
        result = {"ok": False, "applied": False, "message": str(error)}
    except Exception:
        result = {
            "ok": False,
            "applied": _STATE["applied"],
            "message": "Operação de IA interrompida; não repita automaticamente.",
        }
    sys.stdout.write(json.dumps(result))
    sys.stdout.flush()
    os._exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
