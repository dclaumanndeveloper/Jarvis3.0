"""One local inference, independently bounded even after core shutdown."""

import json
import os
import sys
from threading import Timer

from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient


def synthesize(request, mark_sent):
    config = LocalAISettings.validate(request["config"])
    if not config["enabled"]:
        raise ValueError("IA local desativada.")
    client = OllamaClient(config["url"], config["model"], timeout_s=60)
    metadata = OllamaClient(config["url"], config["model"], timeout_s=5)
    if metadata.text_identity() != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    mark_sent()
    if request.get("criteria") is not None:
        result = client.compare_research(request["criteria"], request["question"], request["sources"])
    else:
        result = client.synthesize_research(request["question"], request["sources"])
    if metadata.text_identity() != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    return result


def main():
    watchdog = Timer(90, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    sent = False

    def mark_sent():
        nonlocal sent
        sent = True

    try:
        raw = sys.stdin.buffer.read(160001)
        if len(raw) > 160000:
            raise ValueError("Entrada excede limite.")
        result = synthesize(json.loads(raw), mark_sent)
        output = {"result": result, "sent": sent}
    except Exception:
        output = {
            "error": (
                "Síntese não validada. Confira modelo local, esquema, referências e trechos; "
                "nenhum resultado parcial será exibido."
            ),
            "sent": sent,
        }
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
