"""Voz do dono: verificação local, opcional e por consentimento (só guarda e compara).

Salvaguardas biométricas, por desenho (as mesmas do rosto em ``face_identity``):

* **Só local.** Nenhuma nuvem. Este módulo guarda e compara vetores numéricos de voz. Calcular o
  vetor a partir do áudio é outro passo, que usa um modelo local e só entra depois de o usuário
  autorizar o download.
* **Consentimento primeiro.** Cadastrar é uma escrita revisada, de uso único, que exige a caixa
  de consentimento e três amostras parecidas entre si. Há um único dono.
* **Sem áudio.** Nenhuma gravação é guardada: o arquivo tem só as datas, o nome do modelo e o
  vetor médio.
* **Só quando o usuário pede.** Verificar compara um vetor e não guarda nada: sem resultado, sem
  histórico.
* **Fácil de apagar.** Apagar é uma escrita revisada; o arquivo fica na pasta de dados do perfil,
  fora do backup do projeto, e some junto com o perfil.
* **Heurística.** O resultado é uma similaridade com limite fixo e não calibrado. Não prova
  identidade, não libera nenhuma ação e nenhuma outra parte do Jarvis o usa. Uma gravação da voz
  pode coincidir.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt

FILE = "owner-voice.json"
MODEL_ID = "wespeaker-resnet34-lm"
DIMENSION = 256
SAMPLES = 3
MIN_CONSISTENCY = 0.60  # cada par de amostras do cadastro precisa ser ao menos tão parecido
THRESHOLD = 0.50  # fixo e não calibrado: aparece em toda resposta
MAX_FILE = 16 * 1024
REVIEW_TTL = 300
MAX_VERIFY_PER_MINUTE = 20
CONSENT = (
    "Confirmo que a voz cadastrada é a minha e que consinto, agora, em ter um modelo numérico "
    "dela guardado só neste computador, para o Jarvis verificar se a voz é a minha quando eu "
    "pedir. Sei que posso apagá-lo a qualquer momento."
)
STATEMENT = (
    "Verificação opcional da voz do dono. O Jarvis guarda só um modelo numérico da sua voz (sem "
    "gravação), neste computador, fora do backup do projeto, e compara só quando você pede. Não "
    "usa nuvem. É uma heurística: ruído, resfriado e microfone mudam o resultado, uma gravação da "
    "sua voz pode passar, e ela não prova identidade nem libera nenhuma ação."
)


class OwnerVoiceError(ValueError):
    """Mensagem segura para mostrar ao usuário."""


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_embedding(value):
    """Vetor de voz válido (``DIMENSION`` números finitos, não todos zero) ou OwnerVoiceError."""
    if (
        not isinstance(value, list)
        or len(value) != DIMENSION
        or any(
            isinstance(item, bool)
            or not isinstance(item, (int, float))
            or not math.isfinite(item)
            or abs(item) > 1000
            for item in value
        )
    ):
        raise OwnerVoiceError(f"Vetor de voz inválido: {DIMENSION} números finitos.")
    if not any(value):
        raise OwnerVoiceError("Vetor de voz vazio.")
    return [float(item) for item in value]


def similarity(first, second):
    dot = sum(a * b for a, b in zip(first, second, strict=True))
    norm = math.sqrt(sum(a * a for a in first) * sum(b * b for b in second))
    return dot / norm if norm else 0.0


def _unit(vector):
    norm = math.sqrt(sum(item * item for item in vector))
    return [round(item / norm, 6) for item in vector]


def validate_file(data):
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "model", "owner"}
        or data["version"] != 1
        or type(data["version"]) is not int
    ):
        raise OwnerVoiceError("Arquivo da voz do dono inválido.")
    if data["model"] != MODEL_ID:
        raise OwnerVoiceError(
            "O cadastro foi feito com outro modelo de voz; apague e cadastre de novo."
        )
    owner = data["owner"]
    if not isinstance(owner, dict) or set(owner) != {"id", "created_at", "consent_at", "embedding"}:
        raise OwnerVoiceError("Cadastro da voz do dono inválido.")
    if not isinstance(owner["id"], str) or len(owner["id"]) != 16:
        raise OwnerVoiceError("Identificador do cadastro de voz inválido.")
    for key in ("created_at", "consent_at"):
        if not isinstance(owner[key], str) or len(owner[key]) > 40:
            raise OwnerVoiceError("Data do cadastro de voz inválida.")
        datetime.fromisoformat(owner[key])
    return {
        "version": 1,
        "model": MODEL_ID,
        "owner": {**owner, "embedding": validate_embedding(owner["embedding"])},
    }


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class OwnerVoice:
    """Executor de ``owner_voice``: cadastro e remoção revisados; verificação só de leitura."""

    def __init__(self, data_dir, *, clock=time.monotonic):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.path = data_dir / FILE
        self._clock, self._pending, self._verify_times = clock, {}, []

    def _read(self):
        """(dados ou None, sha ou None, problema)."""
        if self.path.is_symlink():
            return None, None, "O arquivo da voz do dono é um link simbólico; está sendo ignorado."
        if not self.path.exists():
            return None, None, ""
        try:
            if self.path.stat().st_size > MAX_FILE:
                raise OwnerVoiceError("O arquivo da voz do dono passa de 16 KB.")
            raw = self.path.read_bytes()
            return (
                validate_file(json.loads(raw.decode("utf-8"))),
                hashlib.sha256(raw).hexdigest(),
                "",
            )
        except (OSError, ValueError, RecursionError) as error:
            reason = (
                str(error)
                if isinstance(error, OwnerVoiceError)
                else "O arquivo da voz do dono está inválido."
            )
            return None, None, reason + " Nada será comparado; apague o cadastro."

    def status(self):
        data, _, problem = self._read()
        return {
            "enrolled": data is not None,
            "created_at": data["owner"]["created_at"] if data else None,
            "problem": problem,
            "statement": STATEMENT,
            "consent": CONSENT,
            "model": MODEL_ID,
            "limits": {"samples": SAMPLES, "dimension": DIMENSION},
            "threshold": THRESHOLD,
            "consistency": MIN_CONSISTENCY,
            "how": (
                f"O cadastro é a média de {SAMPLES} amostras da sua voz, parecidas entre si "
                f"(similaridade mínima {MIN_CONSISTENCY}). A verificação usa o cosseno entre o "
                f'vetor da amostra e o cadastro; acima de {THRESHOLD} o Jarvis diz "parece a '
                'sua voz". Esse limite é fixo e não foi calibrado com a sua voz.'
            ),
        }

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if not isinstance(payload, dict):
            raise OwnerVoiceError("Pedido inválido.")
        self._expire()
        if len(self._pending) >= 3:
            raise OwnerVoiceError("Descarte as revisões anteriores antes de preparar outra.")
        data, sha, problem = self._read()
        if action == "enroll":
            if problem:
                raise OwnerVoiceError(problem)
            if data is not None:
                raise OwnerVoiceError(
                    "Já existe um cadastro de voz; apague-o antes de cadastrar outro."
                )
            if payload.get("consent") is not True:
                raise OwnerVoiceError("Marque o consentimento para cadastrar a sua voz.")
            samples = payload.get("embeddings")
            if not isinstance(samples, list) or len(samples) != SAMPLES:
                raise OwnerVoiceError(f"Envie exatamente {SAMPLES} amostras da voz.")
            samples = [validate_embedding(item) for item in samples]
            worst = min(similarity(a, b) for i, a in enumerate(samples) for b in samples[i + 1 :])
            if worst < MIN_CONSISTENCY:
                raise OwnerVoiceError(
                    "As amostras ficaram muito diferentes entre si. Grave de novo, no mesmo lugar, "
                    "com a mesma distância do microfone."
                )
            template = _unit([sum(column) / SAMPLES for column in zip(*samples, strict=True)])
            request = {
                "kind": "enroll",
                "embedding": template,
                "base_sha": sha,
                "consent_hash": _digest(CONSENT),
            }
            preview = {
                "title": "Cadastrar a sua voz",
                "details": [
                    f"{SAMPLES} amostras, similaridade mínima entre elas {round(worst, 3)}.",
                    "Grava só o modelo numérico (sem gravação de áudio).",
                ],
                "consent": CONSENT,
            }
        elif action == "delete":
            if data is None and not problem:
                raise OwnerVoiceError("Não há voz cadastrada para apagar.")
            request = {"kind": "delete", "base_sha": sha}
            preview = {
                "title": "Apagar o cadastro da sua voz",
                "details": [
                    "O modelo numérico é apagado deste computador, inclusive se estiver inválido."
                ],
            }
        else:
            raise OwnerVoiceError("Ação inválida.")
        request_id = secrets.token_hex(16)
        signature = _digest({"id": request_id, "request": request})
        self._pending[request_id] = {
            "request": request,
            "hash": signature,
            "expires": self._clock() + REVIEW_TTL,
        }
        preview["target"] = str(self.path)
        preview["effect"] = (
            "Fica só neste computador, na pasta de dados do perfil, fora do backup do projeto. "
            "Nada é enviado."
        )
        return {
            "request_id": request_id,
            "payload_hash": signature,
            "expires_in": REVIEW_TTL,
            "preview": preview,
        }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != _digest({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        return self._draft(parameters)["request"]["kind"]

    def summary(self, parameters):
        if self._draft(parameters)["request"]["kind"] == "enroll":
            return (
                "Voz do dono: cadastrar o modelo numérico da sua voz só neste computador, "
                "com consentimento."
            )
        return "Voz do dono: apagar o cadastro da sua voz."

    def discard(self):
        self._pending.clear()

    reset = close = discard

    def verify(self, embedding):
        """Compara um vetor com o cadastro; nada é guardado."""
        embedding = validate_embedding(embedding)
        now = self._clock()
        self._verify_times = [moment for moment in self._verify_times if now - moment < 60]
        if len(self._verify_times) >= MAX_VERIFY_PER_MINUTE:
            raise OwnerVoiceError("Muitas verificações em pouco tempo; espere um minuto.")
        self._verify_times.append(now)
        data, _, problem = self._read()
        if problem:
            raise OwnerVoiceError(problem)
        if data is None:
            raise OwnerVoiceError(
                "Nenhuma voz cadastrada; cadastre com consentimento antes de verificar."
            )
        score = round(similarity(embedding, data["owner"]["embedding"]), 3)
        matched = score >= THRESHOLD
        return {
            "match": matched,
            "similarity": score,
            "threshold": THRESHOLD,
            "message": (
                f"Parece a sua voz (similaridade {score}, limite {THRESHOLD})."
                if matched
                else f"Não parece a sua voz (similaridade {score}, limite {THRESHOLD})."
            ),
            "note": (
                "Heurística local: não prova identidade, não libera ações e nada desta verificação "
                "é guardado."
            ),
        }

    def _write(self, data):
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
        temporary = self.path.with_name(FILE + ".tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, self.path)

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "owner_voice" or proposal.action not in {"enroll", "delete"}:
                raise ValueError("Ação inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
            request = item["request"]
            if request["kind"] != proposal.action:
                raise ValueError("Ação inválida.")
            data, sha, problem = self._read()
            if sha != request["base_sha"] or (problem and request["kind"] != "delete"):
                raise ValueError("O cadastro de voz mudou depois da revisão; nada foi alterado.")
            if request["kind"] == "enroll" and request["consent_hash"] != _digest(CONSENT):
                raise ValueError("O texto de consentimento mudou; revise de novo.")
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        wanted = None
        try:
            if request["kind"] == "delete":
                self.path.unlink(missing_ok=True)
                if self.path.exists() or self.path.is_symlink():
                    raise OSError
                return ExecutionReceipt(
                    EffectState.CONFIRMED,
                    "Cadastro da voz apagado.",
                    {"state_verified": True},
                )
            stamp = _now()
            wanted = {
                "version": 1,
                "model": MODEL_ID,
                "owner": {
                    "id": secrets.token_hex(8),
                    "created_at": stamp,
                    "consent_at": stamp,
                    "embedding": request["embedding"],
                },
            }
            self._write(wanted)
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar a gravação do cadastro de voz. Confira a tela antes de "
                "repetir. Sem nova tentativa automática.",
                {},
            )
        after, _, problem = self._read()
        if not problem and after == wanted:
            return ExecutionReceipt(
                EffectState.CONFIRMED, "Voz cadastrada.", {"state_verified": True}
            )
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "A gravação não confere na releitura. Confira a tela antes de repetir.",
            {},
        )
