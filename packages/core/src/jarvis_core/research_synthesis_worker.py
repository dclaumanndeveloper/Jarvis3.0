"""One synthesis or comparison inference (local or reviewed cloud), independently bounded."""

import json
import os
import sys
from threading import Timer

from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient


def _validate_research_inputs(request):
    sources = request.get("sources")
    question = request.get("question")
    criteria = request.get("criteria")
    if (
        not isinstance(question, str)
        or not question.strip()
        or len(question) > 1000
        or not isinstance(sources, list)
        or not (2 if criteria is not None else 1) <= len(sources) <= 3
        or any(
            not isinstance(item, dict)
            or not isinstance(item.get("text"), str)
            or not 1 <= len(item["text"]) <= 6000
            for item in sources
        )
        or (
            criteria is not None
            and (
                not isinstance(criteria, list)
                or not 1 <= len(criteria) <= 4
                or any(not isinstance(c, str) or not c.strip() for c in criteria)
            )
        )
    ):
        raise ValueError("Entrada de síntese inválida.")
    return question, sources, criteria


def _llama(request, mark_sent):
    """The same bounded request against a local llama.cpp profile; identity pinned before and after."""
    from . import edit_model
    from .research_comparison import SCHEMA as COMPARE_SCHEMA
    from .research_comparison import SYSTEM as COMPARE_SYSTEM
    from .research_synthesis import SCHEMA, SYSTEM

    config = request["config"]
    question, sources, criteria = _validate_research_inputs(request)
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


def _ollama_profile(request, mark_sent):
    """Bounded synthesis/comparison against an explicit loopback Ollama profile."""
    from .ai_protocol import profile as validate_profile

    profile = validate_profile(request.get("config"))
    if profile["provider"] != "ollama":
        raise ValueError("Perfil Ollama local inválido.")
    question, sources, criteria = _validate_research_inputs(request)
    client = OllamaClient(profile["url"], profile["model"], timeout_s=60)
    metadata = OllamaClient(profile["url"], profile["model"], timeout_s=5)
    if metadata.text_identity() != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    mark_sent()
    if criteria is not None:
        result = client.compare_research(criteria, question, sources)
    else:
        result = client.synthesize_research(question, sources)
    if metadata.text_identity() != request["identity"]:
        raise ValueError("Identidade do modelo mudou.")
    return result


def _cloud(request, mark_sent, *, vault=None, cloud_http=None):
    """Bounded synthesis/comparison via reviewed cloud provider using project keyring key."""
    from . import ai_worker, edit_model
    from .ai_protocol import CLOUD, KEY
    from .ai_protocol import profile as validate_profile
    from .research_comparison import SCHEMA as COMPARE_SCHEMA
    from .research_comparison import SYSTEM as COMPARE_SYSTEM
    from .research_comparison import validate_comparison
    from .research_synthesis import SCHEMA, SYSTEM, validate_response

    try:
        profile = validate_profile(request.get("config"))
        if profile["provider"] not in CLOUD:
            raise ValueError
        service_name = ai_worker.service(request.get("workspace"), profile)
    except (ValueError, KeyError, TypeError, ai_worker.Refused):
        raise edit_model.CloudEditRefused(
            "Perfil ou projeto cloud inválido.", pre_send=True
        ) from None
    try:
        question, sources, criteria = _validate_research_inputs(request)
    except ValueError as error:
        raise edit_model.CloudEditRefused(str(error), pre_send=True) from None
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
    # Read-only summary: secrets and personal data are masked before leaving the computer, and the
    # answer is validated against the same masked sources the provider actually saw.
    from .secret_scanner import mask_secrets

    question = mask_secrets(question, include_pii=True)[0]
    if criteria is not None:
        criteria = [mask_secrets(item, include_pii=True)[0] for item in criteria]
    sources = [
        {**item, "text": mask_secrets(item["text"], include_pii=True)[0]} for item in sources
    ]
    if criteria is not None:
        schema, system = COMPARE_SCHEMA, COMPARE_SYSTEM
        user = {"objective": question, "criteria": criteria, "sources": sources}
    else:
        schema, system = SCHEMA, SYSTEM
        user = {"question": question, "sources": sources}
    mark_sent()
    result = (cloud_http or edit_model.cloud_json)(
        profile,
        system + "\nEsquema JSON:\n" + json.dumps(schema),
        json.dumps(user, ensure_ascii=False),
        key,
        max_tokens=2048,
        timeout=75,
    )
    try:
        if criteria is not None:
            validate_comparison(result, sources, criteria)
        else:
            validate_response(result, sources)
    except Exception:
        raise edit_model.CloudEditUncertain(
            "A resposta do provedor cloud não passou na validação de citações/esquema; "
            "nenhum resultado parcial será exibido."
        ) from None
    return result


def synthesize(request, mark_sent, *, vault=None, cloud_http=None):
    engine = request.get("engine")
    if engine == "cloud":
        return _cloud(request, mark_sent, vault=vault, cloud_http=cloud_http)
    if engine == "llama_cpp":
        return _llama(request, mark_sent)
    if engine == "ollama_profile":
        return _ollama_profile(request, mark_sent)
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


def execute_request(request, *, vault=None, cloud_http=None) -> dict:
    from . import edit_model

    is_cloud = isinstance(request, dict) and request.get("engine") == "cloud"
    sent = False

    def mark_sent():
        nonlocal sent
        sent = True

    try:
        result = synthesize(request, mark_sent, vault=vault, cloud_http=cloud_http)
        return {"result": result, "sent": sent}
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
        if is_cloud:
            return {
                "error": (
                    "Síntese cloud interrompida ou inválida; o provedor pode ter recebido o "
                    "pedido e cobrado a chamada. Nenhum resultado parcial será exibido."
                ),
                "sent": sent,
                "applied": sent,
                "pre_send": not sent,
            }
        return {
            "error": (
                "Síntese não validada. Confira modelo local, esquema, referências e trechos; "
                "nenhum resultado parcial será exibido."
            ),
            "sent": sent,
        }


def main():
    watchdog = Timer(90, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        raw = sys.stdin.buffer.read(160001)
        if len(raw) > 160000:
            raise ValueError("Entrada excede limite.")
        output = execute_request(json.loads(raw))
    except Exception:
        output = {
            "error": (
                "Síntese não validada. Confira modelo local, esquema, referências e trechos; "
                "nenhum resultado parcial será exibido."
            ),
            "sent": False,
        }
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
