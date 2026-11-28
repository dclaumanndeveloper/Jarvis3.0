"""One local edit proposal, independently bounded even after core shutdown."""

import json
import os
import sys
from threading import Timer

from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient


def propose(request, *, vault=None, cloud_http=None):
    if request.get("engine") == "cloud":
        from . import ai_worker, edit_model
        from .ai_protocol import CLOUD, KEY
        from .ai_protocol import profile as validate_profile

        try:
            profile = validate_profile(request["config"])
            if profile["provider"] not in CLOUD:
                raise ValueError
            service_name = ai_worker.service(request.get("workspace"), profile)
        except (ValueError, KeyError, TypeError, ai_worker.Refused):
            raise edit_model.CloudEditRefused(
                "Perfil ou projeto cloud inválido.", pre_send=True
            ) from None
        raw_files = request.get("files")
        if not isinstance(raw_files, list) or not 1 <= len(raw_files) <= 5:
            raise edit_model.CloudEditRefused(
                "Arquivos inválidos para envio cloud.", pre_send=True
            )
        files = []
        for item in raw_files:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("path"), str)
                or not isinstance(item.get("text"), str)
            ):
                raise edit_model.CloudEditRefused(
                    "Arquivos inválidos para envio cloud.", pre_send=True
                )
            files.append({"path": item["path"], "content": item["text"]})
        try:
            store = vault if vault is not None else ai_worker.backend()
        except ai_worker.Refused as error:
            raise edit_model.CloudEditRefused(str(error), pre_send=True) from None
        try:
            key = store.get_password(service_name, "api-key")
        except Exception:
            raise edit_model.CloudEditRefused(
                "Não foi possível ler a chave no cofre do sistema; nada foi enviado.",
                pre_send=True,
            ) from None
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise edit_model.CloudEditRefused(
                "Chave ausente ou inválida no cofre deste perfil. Cadastre-a em Sistema → Provedores de IA.",
                pre_send=True,
            )
        return (cloud_http or edit_model.cloud_edit)(profile, request["instruction"], files, key)
    if request.get("engine") == "llama_cpp":
        from . import edit_model

        profile = request["config"]
        if edit_model.llama_identity(profile) != request["identity"]:
            raise ValueError("Identidade do modelo mudou.")
        files = [{"path": item["path"], "content": item["text"]} for item in request["files"]]
        result = edit_model.llama_edit(profile, request["instruction"], files)
        if edit_model.llama_identity(profile) != request["identity"]:
            raise ValueError("Identidade do modelo mudou.")
        return result
    config = LocalAISettings.validate(request["config"])
    if not config["enabled"]:
        raise ValueError("IA local desativada.")
    client = OllamaClient(config["url"], config["model"], timeout_s=85)
    metadata = OllamaClient(config["url"], config["model"], timeout_s=5)
    if metadata.text_identity() != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    files = [{"path": item["path"], "content": item["text"]} for item in request["files"]]
    result = client.edit_files(request["instruction"], files)
    if metadata.text_identity() != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    return result


def execute_request(request, *, vault=None, cloud_http=None) -> dict:
    from . import edit_model

    is_cloud = isinstance(request, dict) and request.get("engine") == "cloud"
    try:
        return {"result": propose(request, vault=vault, cloud_http=cloud_http)}
    except edit_model.CloudEditRefused as error:
        return {"error": str(error)[:300], "applied": False, "pre_send": bool(error.pre_send)}
    except edit_model.CloudEditUncertain as error:
        return {"error": str(error)[:300], "applied": True, "pre_send": False}
    except Exception:
        if is_cloud:
            return {
                "error": (
                    "O envio ao provedor cloud foi interrompido; o provedor pode ter recebido o "
                    "código e cobrado a chamada. Nada foi escrito e não há repetição automática."
                ),
                "applied": True,
                "pre_send": False,
            }
        return {"error": "Proposta não gerada. Confira o modelo local e tente de novo; nada foi alterado."}


def main():
    watchdog = Timer(95, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(200001)
        if len(raw) > 200000:
            raise ValueError("Entrada excede limite.")
        output = execute_request(json.loads(raw))
    except Exception:
        output = {"error": "Proposta não gerada. Confira o modelo local e tente de novo; nada foi alterado."}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
