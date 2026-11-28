"""Local, opt-in face identification with explicit consent (Phase 10).

Biometric safeguards, by design:

* **Only local.** No model, network or cloud: the panel computes a model-free uniform-LBP descriptor
  from the central square of one camera frame and sends only that list of numbers to the core.
* **Consent first.** Enrolling a person is a reviewed, single-use write that requires the consent
  box for that person; up to five people, three samples each, averaged into one template.
* **No images.** No frame, crop or photo is stored or logged. The file keeps the label, the dates
  and the descriptor (944 numbers from 0 to 255).
* **On request.** Identification compares one descriptor sent by the panel, when the person asks,
  and keeps nothing: no result, no history, no audit of who was seen.
* **Easy to remove.** Deleting one person or everything is a reviewed write; the file lives in the
  profile's data folder, outside the project backup, and goes away with the profile.
* **A heuristic.** The match is a similarity score with a fixed, uncalibrated threshold. It is not
  proof of identity, must not unlock anything, and a photo of the person can match it.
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

FILE = "face-templates.json"
DESCRIPTOR_LENGTH = 944  # 4 × 4 cells × 59 uniform-LBP bins
MAX_PEOPLE = 5
SAMPLES = 3
MIN_CONSISTENCY = 0.80  # every pair of enrolment samples must be at least this similar
THRESHOLD = 0.92  # fixed and uncalibrated: shown with every answer
MAX_FILE = 64 * 1024
REVIEW_TTL = 300
MAX_IDENTIFY_PER_MINUTE = 20
CONSENT = (
    "Confirmo que a pessoa cadastrada sou eu ou que ela consentiu, agora, em ter um modelo "
    "numérico do rosto "
    "guardado só neste computador para ser reconhecida quando eu pedir. Sei que posso apagá-lo a "
    "qualquer momento."
)
STATEMENT = (
    "Identificação facial local e opcional. O Jarvis guarda só um modelo numérico do rosto (sem "
    "foto), neste "
    "computador, fora do backup do projeto, e compara só quando você pede. Não usa nuvem nem "
    "modelo de IA. É uma "
    "heurística: luz, ângulo e óculos mudam o resultado, uma foto da pessoa pode coincidir, e "
    "ela não prova "
    "identidade nem libera nenhuma ação."
)


class FaceError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_descriptor(value):
    if (
        not isinstance(value, list)
        or len(value) != DESCRIPTOR_LENGTH
        or any(
            not isinstance(item, int) or isinstance(item, bool) or not 0 <= item <= 255
            for item in value
        )
    ):
        raise FaceError(
            f"Descritor do rosto inválido: {DESCRIPTOR_LENGTH} números inteiros de 0 a 255."
        )
    if not any(value):
        raise FaceError("Descritor do rosto vazio.")
    return list(value)


def similarity(first, second):
    dot = sum(a * b for a, b in zip(first, second, strict=True))
    norm = math.sqrt(sum(a * a for a in first) * sum(b * b for b in second))
    return dot / norm if norm else 0.0


def _label(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.strip()) > 40
        or any(ord(ch) < 32 for ch in value)
    ):
        raise FaceError("Nome do cadastro: de 1 a 40 caracteres, sem quebras de linha.")
    return value.strip()


def validate_file(data):
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("people"), list)
    ):
        raise FaceError("Arquivo de modelos faciais inválido.")
    if len(data["people"]) > MAX_PEOPLE:
        raise FaceError("Arquivo de modelos faciais com cadastros demais.")
    people, seen = [], set()
    for item in data["people"]:
        if not isinstance(item, dict) or set(item) != {
            "id",
            "label",
            "created_at",
            "consent_at",
            "descriptor",
        }:
            raise FaceError("Cadastro facial inválido.")
        if not isinstance(item["id"], str) or len(item["id"]) != 16 or item["id"] in seen:
            raise FaceError("Identificador de cadastro facial inválido.")
        for key in ("created_at", "consent_at"):
            if not isinstance(item[key], str) or len(item[key]) > 40:
                raise FaceError("Data de cadastro facial inválida.")
            datetime.fromisoformat(item[key])
        seen.add(item["id"])
        people.append(
            {
                **item,
                "label": _label(item["label"]),
                "descriptor": validate_descriptor(item["descriptor"]),
            }
        )
    return {"version": 1, "people": people}


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class FaceIdentity:
    """Executor for ``face_identity``: reviewed enrol/delete/purge, read-only identify."""

    def __init__(self, data_dir, *, clock=time.monotonic):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.path = data_dir / FILE
        self._clock, self._pending, self._identify_times = clock, {}, []

    def _read(self):
        """(data, sha or None, problem)."""
        empty = {"version": 1, "people": []}
        if self.path.is_symlink():
            return (
                empty,
                None,
                "O arquivo de modelos faciais é um link simbólico; está sendo ignorado.",
            )
        if not self.path.exists():
            return empty, None, ""
        try:
            if self.path.stat().st_size > MAX_FILE:
                raise FaceError("O arquivo de modelos faciais passa de 64 KB.")
            raw = self.path.read_bytes()
            return (
                validate_file(json.loads(raw.decode("utf-8"))),
                hashlib.sha256(raw).hexdigest(),
                "",
            )
        except (OSError, ValueError, RecursionError) as error:
            return (
                empty,
                None,
                (
                    str(error)
                    if isinstance(error, FaceError)
                    else "O arquivo de modelos faciais está inválido."
                )
                + (" Nada será comparado; apague tudo ou corrija o arquivo."),
            )

    def status(self):
        data, _, problem = self._read()
        return {
            "people": [
                {"id": p["id"], "label": p["label"], "created_at": p["created_at"]}
                for p in data["people"]
            ],
            "problem": problem,
            "statement": STATEMENT,
            "consent": CONSENT,
            "limits": {
                "people": MAX_PEOPLE,
                "samples": SAMPLES,
                "descriptor": DESCRIPTOR_LENGTH,
                "label": 40,
            },
            "threshold": THRESHOLD,
            "consistency": MIN_CONSISTENCY,
            "how": (
                "Cada amostra é a região central de um quadro, reduzida a 64 × 64 em tons de "
                "cinza e descrita por "
                f"padrões binários locais uniformes em 4 × 4 regiões ({DESCRIPTOR_LENGTH} "
                "números). O cadastro é a média "
                f"de {SAMPLES} amostras parecidas entre si (similaridade mínima "
                f"{MIN_CONSISTENCY}). A comparação usa o "
                f'cosseno entre os descritores; acima de {THRESHOLD} o Jarvis diz "parece com". '
                "Esse limite é fixo e não "
                "foi calibrado com pessoas reais."
            ),
        }

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if not isinstance(payload, dict):
            raise FaceError("Pedido inválido.")
        self._expire()
        if len(self._pending) >= 3:
            raise FaceError("Descarte as revisões anteriores antes de preparar outra.")
        data, sha, problem = self._read()
        if action == "enroll":
            if problem:
                raise FaceError(problem)
            if payload.get("consent") is not True:
                raise FaceError("Marque o consentimento da pessoa cadastrada para continuar.")
            if len(data["people"]) >= MAX_PEOPLE:
                raise FaceError(f"Limite de {MAX_PEOPLE} cadastros; apague um antes.")
            label = _label(payload.get("label"))
            if any(p["label"].casefold() == label.casefold() for p in data["people"]):
                raise FaceError("Já existe um cadastro com esse nome.")
            samples = payload.get("descriptors")
            if not isinstance(samples, list) or len(samples) != SAMPLES:
                raise FaceError(f"Envie exatamente {SAMPLES} amostras do rosto.")
            samples = [validate_descriptor(item) for item in samples]
            worst = min(similarity(a, b) for i, a in enumerate(samples) for b in samples[i + 1 :])
            if worst < MIN_CONSISTENCY:
                raise FaceError(
                    "As amostras ficaram muito diferentes entre si. Capture de novo com o rosto "
                    "no guia e luz parecida."
                )
            template = [round(sum(column) / SAMPLES) for column in zip(*samples, strict=True)]
            request = {
                "kind": "enroll",
                "label": label,
                "descriptor": template,
                "base_sha": sha,
                "consent_hash": _digest(CONSENT),
            }
            preview = {
                "title": f"Cadastrar o rosto de «{label}»",
                "details": [
                    f"{SAMPLES} amostras, similaridade mínima entre elas {round(worst, 3)}.",
                    "Grava só o modelo numérico (sem foto).",
                ],
                "consent": CONSENT,
            }
        elif action == "delete":
            person = next((p for p in data["people"] if p["id"] == payload.get("person_id")), None)
            if problem or person is None:
                raise FaceError(problem or "Cadastro facial não encontrado.")
            request = {
                "kind": "delete",
                "person_id": person["id"],
                "label": person["label"],
                "base_sha": sha,
            }
            preview = {
                "title": f"Apagar o cadastro facial de «{person['label']}»",
                "details": ["O modelo numérico é apagado deste computador."],
            }
        elif action == "purge":
            if not self.path.exists() and not self.path.is_symlink():
                raise FaceError("Não há modelos faciais para apagar.")
            request = {"kind": "purge", "base_sha": sha}
            preview = {
                "title": "Apagar todos os modelos faciais",
                "details": ["Remove o arquivo inteiro, inclusive um arquivo inválido."],
            }
        else:
            raise FaceError("Ação inválida.")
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
        request = self._draft(parameters)["request"]
        if request["kind"] == "enroll":
            return (
                f"Identificação facial: cadastrar «{request['label']}» só neste computador "
                "(sem foto), com consentimento."
            )
        if request["kind"] == "delete":
            return f"Identificação facial: apagar o cadastro de «{request['label']}»."
        return "Identificação facial: apagar todos os modelos faciais."

    def discard(self):
        self._pending.clear()

    reset = close = discard

    def identify(self, descriptor):
        """Compare one descriptor with the enrolled people; nothing is kept."""
        descriptor = validate_descriptor(descriptor)
        now = self._clock()
        self._identify_times = [moment for moment in self._identify_times if now - moment < 60][
            -MAX_IDENTIFY_PER_MINUTE:
        ]
        if len(self._identify_times) >= MAX_IDENTIFY_PER_MINUTE:
            raise FaceError("Muitas comparações em pouco tempo; espere um minuto.")
        self._identify_times.append(now)
        data, _, problem = self._read()
        if problem:
            raise FaceError(problem)
        if not data["people"]:
            raise FaceError(
                "Nenhum rosto cadastrado; cadastre com consentimento antes de comparar."
            )
        scored = sorted(
            ((similarity(descriptor, p["descriptor"]), p["label"]) for p in data["people"]),
            reverse=True,
        )
        best, label = scored[0]
        matched = best >= THRESHOLD
        return {
            "match": label if matched else None,
            "similarity": round(best, 3),
            "threshold": THRESHOLD,
            "message": (
                f"Parece com «{label}» (similaridade {round(best, 3)}, limite {THRESHOLD})."
                if matched
                else f"Não parece com nenhum cadastro (maior similaridade {round(best, 3)}, "
                f"limite {THRESHOLD})."
            ),
            "note": (
                "Heurística local: não prova identidade, não libera ações e nada desta comparação "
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
            if proposal.capability != "face_identity" or proposal.action not in {
                "enroll",
                "delete",
                "purge",
            }:
                raise ValueError("Ação inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
            request = item["request"]
            if request["kind"] != proposal.action:
                raise ValueError("Ação inválida.")
            data, sha, problem = self._read()
            if sha != request["base_sha"] or (problem and request["kind"] != "purge"):
                raise ValueError("Os modelos faciais mudaram depois da revisão; nada foi alterado.")
            if request["kind"] == "enroll" and request["consent_hash"] != _digest(CONSENT):
                raise ValueError("O texto de consentimento mudou; revise de novo.")
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            if request["kind"] == "purge":
                self.path.unlink(missing_ok=True)
                if self.path.exists() or self.path.is_symlink():
                    raise OSError
                return ExecutionReceipt(
                    EffectState.CONFIRMED,
                    "Todos os modelos faciais foram apagados.",
                    {"state_verified": True},
                )
            if request["kind"] == "delete":
                people = [p for p in data["people"] if p["id"] != request["person_id"]]
            else:
                stamp = _now()
                people = [
                    *data["people"],
                    {
                        "id": secrets.token_hex(8),
                        "label": request["label"],
                        "created_at": stamp,
                        "consent_at": stamp,
                        "descriptor": request["descriptor"],
                    },
                ]
            wanted = {"version": 1, "people": people}
            if people:
                self._write(wanted)
            else:
                self.path.unlink(missing_ok=True)
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar a gravação dos modelos faciais. Confira a tela antes "
                "de repetir. Sem nova tentativa automática.",
                {},
            )
        after, _, problem = self._read()
        if not problem and after == wanted:
            done = (
                "Rosto cadastrado." if request["kind"] == "enroll" else "Cadastro facial apagado."
            )
            return ExecutionReceipt(EffectState.CONFIRMED, done, {"state_verified": True})
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "A gravação não confere na releitura. Confira a tela antes de repetir.",
            {},
        )
