"""One local inference, independently bounded even after core shutdown."""

import json
import os
import sys
from threading import Timer

from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient


def _llama(request, mark_sent):
    """The same bounded request against a local llama.cpp profile; identity pinned before and after."""
    from . import edit_model
    from .research_comparison import SCHEMA as COMPARE_SCHEMA
    from .research_comparison import SYSTEM as COMPARE_SYSTEM
    from .research_synthesis import SCHEMA, SYSTEM

    config = request["config"]
    sources = request["sources"]
    question = request["question"]
    criteria = request.get("criteria")
    if (
        not isinstance(question, str)
        or not question.strip()
        or len(question) > 1000
        or not isinstance(sources, list)
        or not (2 if criteria is not None else 1) <= len(sources) <= 3
        or any(
            not isinstance(item.get("text"), str) or not 1 <= len(item["text"]) <= 6000
            for item in sources
        )
        or (criteria is not None and (not isinstance(criteria, list) or not 1 <= len(criteria) <= 4))
    ):
        raise ValueError("Entrada de síntese inválida.")
    if edit_model.identity_info(edit_model.llama_identity(config)) != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    if criteria is not None:
        schema, system = COMPARE_SCHEMA, COMPARE_SYSTEM
        user = {"objective": question, "criteria": criteria, "sources": sources}
    else:
        schema, system = SCHEMA, SYSTEM
        user = {"question": question, "sources": sources}
    mark_sent()
    result = edit_model.llama_json(
        config,
        system + "\nEsquema JSON:\n" + json.dumps(schema),
        json.dumps(user, ensure_ascii=False),
        schema,
        max_tokens=2048,
        timeout=75,
    )
    if edit_model.identity_info(edit_model.llama_identity(config)) != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    if criteria is None:
        from .research_synthesis import validate_response

        validate_response(result, sources)  # also run by the core; fail early without a result
    return result


def synthesize(request, mark_sent):
    if request.get("engine") == "llama_cpp":
        return _llama(request, mark_sent)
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
