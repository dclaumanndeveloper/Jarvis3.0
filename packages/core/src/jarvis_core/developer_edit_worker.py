"""One local edit proposal, independently bounded even after core shutdown."""

import json
import os
import sys
from threading import Timer

from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient


def propose(request):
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


def main():
    watchdog = Timer(95, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(200001)
        if len(raw) > 200000:
            raise ValueError("Entrada excede limite.")
        output = {"result": propose(json.loads(raw))}
    except Exception:
        output = {"error": "Proposta não gerada. Confira o modelo local e tente de novo; nada foi alterado."}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
