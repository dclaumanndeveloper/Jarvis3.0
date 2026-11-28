"""A knowledge graph built from your own notes, one reviewed fact at a time (phase 15.9).

Reading suggests candidates; nothing is stored until you confirm each one:

- Candidates come from a small, fixed set of Portuguese sentence patterns over your local notes
  ("Ana trabalha na Acme", "Carlos é irmão da Ana", "moro em Curitiba"). No model, no network.
  Each candidate carries the literal sentence it came from and the SHA-256 of its note.
- Confirming one fact re-reads the note: if it changed, if the sentence is gone or if the
  patterns no longer give the same fact, nothing is written. Only the patterns' fixed
  relations are accepted, so a fact can never say something the note did not.
- Confirmed facts live in ``knowledge-graph.json`` in the project (with the backup, like notes).
  Removing a fact needs no confirmation: it only deletes something you added.

Patterns miss facts written in other ways and can misread a sentence: that is why every fact
is shown with its sentence and waits for you.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt

FILE = "knowledge-graph.json"
MAX_FACTS = 500
MAX_CANDIDATES = 50
MAX_NOTES = 200
MAX_QUOTE = 240
YOU = "Você"

UPPER = "A-ZÀ-ÖØ-Þ"
NAME_WORD = rf"[{UPPER}][^\W\d_]*(?:['-][^\W\d_]+)*"
LINK = r"(?:da|de|do|das|dos|van|von)"
ENTITY = rf"{NAME_WORD}(?:\s+(?:{LINK}\s+)?{NAME_WORD}){{0,3}}"
# Capitalized words that open a sentence and are not names.
LEADING = frozenset(
    "hoje ontem amanhã agora depois também então mas porém aqui lá quando segundo "
    "nota obs lembrar lembrete importante a o as os um uma eu ele ela meu minha".split()
)
KIN = (
    "irmão irmã pai mãe filho filha marido esposa esposo namorado namorada noivo noiva primo prima "
    "tio tia avô avó sobrinho sobrinha cunhado cunhada sogro sogra amigo amiga colega chefe sócio "
    "sócia gerente cliente vizinho vizinha"
).split()
KIN_RE = "|".join(sorted(KIN, key=len, reverse=True))
PREP = r"(?:na|no|em|para\s+a|para\s+o|para)"
PLACE = r"(?:na|no|em)"
OF = r"(?:de|da|do)"

# (pattern, relation) — the relation is fixed text; groups are subject/object or kin.
PATTERNS = (
    (re.compile(rf"(?P<s>{ENTITY})\s+trabalha\s+{PREP}\s+(?P<o>{ENTITY})"), "trabalha em"),
    (re.compile(rf"(?P<s>{ENTITY})\s+mora\s+{PLACE}\s+(?P<o>{ENTITY})"), "mora em"),
    (re.compile(rf"(?P<s>{ENTITY})\s+estuda\s+{PLACE}\s+(?P<o>{ENTITY})"), "estuda em"),
    (re.compile(rf"(?P<s>{ENTITY})\s+faz\s+parte\s+{OF}\s+(?P<o>{ENTITY})"), "faz parte de"),
    (
        re.compile(
            rf"(?P<s>{ENTITY})\s+é\s+(?:o\s+|a\s+)?(?P<k>{KIN_RE})\s+{OF}\s+(?P<o>{ENTITY})"
        ),
        "kin",
    ),
    (re.compile(rf"(?:^[Tt]rabalho|\b[Ee]u\s+trabalho)\s+{PREP}\s+(?P<o>{ENTITY})"), "trabalha em"),
    (re.compile(rf"(?:^[Mm]oro|\b[Ee]u\s+moro)\s+{PLACE}\s+(?P<o>{ENTITY})"), "mora em"),
    (re.compile(rf"(?:^[Ee]studo|\b[Ee]u\s+estudo)\s+{PLACE}\s+(?P<o>{ENTITY})"), "estuda em"),
    (
        re.compile(
            rf"\b(?:[Mm]eu|[Mm]inha)\s+(?P<k>{KIN_RE})\s+(?:é\s+(?:o\s+|a\s+)?|se\s+chama\s+)?(?P<s>{ENTITY})"
        ),
        "kin_mine",
    ),
)
RELATIONS = frozenset(
    {"trabalha em", "mora em", "estuda em", "faz parte de"} | {f"{kin} de" for kin in KIN}
)
SENTENCE = re.compile(r"[^.!?\n;]+")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _entity(value):
    words = value.split()
    while words and words[0].casefold() in LEADING:
        words.pop(0)
    name = " ".join(words)
    if not name or not name[0].isupper() or len(name) > 80 or name.casefold() == "eu":
        return None
    return name


def fact_id(subject, relation, obj):
    key = "\x1f".join((subject.casefold(), relation, obj.casefold()))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def extract_note(note_id, text):
    """Candidates of one note, in reading order, each with its literal sentence."""
    found, seen = [], set()
    note_digest = digest(text)
    for match in SENTENCE.finditer(text):
        sentence = " ".join(match.group(0).split())
        if not sentence or len(sentence) > MAX_QUOTE:
            continue
        for pattern, relation in PATTERNS:
            for hit in pattern.finditer(sentence):
                groups = hit.groupdict()
                obj = _entity(groups["o"]) if groups.get("o") else None
                subject = _entity(groups["s"]) if groups.get("s") else YOU
                name = relation
                if relation == "kin":
                    name = f"{groups['k'].casefold()} de"
                elif relation == "kin_mine":
                    name, obj = f"{groups['k'].casefold()} de", YOU
                if subject is None or obj is None or subject.casefold() == obj.casefold():
                    continue
                identifier = fact_id(subject, name, obj)
                if identifier in seen:
                    continue
                seen.add(identifier)
                found.append(
                    {
                        "id": identifier,
                        "subject": subject,
                        "relation": name,
                        "object": obj,
                        "note_id": note_id,
                        "quote": sentence,
                        "note_digest": note_digest,
                    }
                )
    return found


class KnowledgeGraph:
    """Executor and store of the confirmed facts (capability ``knowledge``)."""

    def __init__(self, workspace, notes):
        self.path = Path(workspace) / FILE
        self.notes = notes

    # --- store ---

    def read(self):
        if self.path.is_symlink():
            raise ValueError("Grafo de conhecimento inválido; original preservado.")
        if not self.path.exists():
            return []
        raw = self.path.read_bytes()
        if len(raw) > 512 * 1024:
            raise ValueError("Grafo de conhecimento excede 512 KiB; original preservado.")
        data = json.loads(raw)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "facts"}
            or data["version"] != 1
            or not isinstance(data["facts"], list)
            or len(data["facts"]) > MAX_FACTS
        ):
            raise ValueError("Formato do grafo de conhecimento inválido; original preservado.")
        keys = {"id", "subject", "relation", "object", "note_id", "quote", "added_at"}
        facts, ids = [], set()
        for item in data["facts"]:
            if (
                not isinstance(item, dict)
                or set(item) != keys
                or not all(isinstance(item[key], str) for key in keys)
                or item["relation"] not in RELATIONS
                or item["id"] != fact_id(item["subject"], item["relation"], item["object"])
                or item["id"] in ids
                or len(item["quote"]) > MAX_QUOTE
            ):
                raise ValueError("Fato inválido no grafo de conhecimento; original preservado.")
            ids.add(item["id"])
            facts.append(dict(item))
        return facts

    def _write(self, facts):
        text = json.dumps({"version": 1, "facts": facts}, ensure_ascii=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".knowledge-graph.")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        if self.read() != facts:
            raise OSError("Grafo de conhecimento não confirmado.")

    # --- reading ---

    def candidates(self):
        """Suggested facts from the notes, minus the ones already confirmed. Stores nothing."""
        known = {item["id"] for item in self.read()}
        result, notes = [], self.notes.list()[:MAX_NOTES]
        for item in notes:
            text = self.notes.read(item["id"])
            if text is None:
                continue
            for candidate in extract_note(item["id"], text):
                if candidate["id"] not in known and all(
                    candidate["id"] != other["id"] for other in result
                ):
                    result.append(candidate)
                if len(result) >= MAX_CANDIDATES:
                    return {"candidates": result, "truncated": True, "notes": len(notes)}
        return {"candidates": result, "truncated": False, "notes": len(notes)}

    def view(self):
        facts = self.read()
        entities = {}
        for item in facts:
            for name in (item["subject"], item["object"]):
                entry = entities.setdefault(name.casefold(), {"name": name, "facts": 0})
                entry["facts"] += 1
        ordered = sorted(
            entities.values(), key=lambda entry: (-entry["facts"], entry["name"].casefold())
        )
        return {"facts": facts, "entities": ordered, "limit": MAX_FACTS}

    # --- review ---

    def check(self, candidate):
        """The fact exactly as the note still gives it; raises ValueError otherwise."""
        if not isinstance(candidate, Mapping):
            raise ValueError("Fato inválido.")
        values = {
            key: candidate.get(key)
            for key in ("subject", "relation", "object", "note_id", "quote", "note_digest")
        }
        if not all(isinstance(value, str) for value in values.values()):
            raise ValueError("Fato inválido.")
        if values["relation"] not in RELATIONS:
            raise ValueError("Relação fora da lista fixa.")
        text = self.notes.read(values["note_id"])
        if text is None:
            raise ValueError("A nota de origem não existe mais.")
        if digest(text) != values["note_digest"]:
            raise ValueError(
                "A nota de origem mudou depois da sugestão; gere as sugestões de novo."
            )
        wanted = fact_id(values["subject"], values["relation"], values["object"])
        match = next(
            (item for item in extract_note(values["note_id"], text) if item["id"] == wanted), None
        )
        if (
            match is None
            or match["quote"] != values["quote"]
            or match["subject"] != values["subject"]
            or match["object"] != values["object"]
        ):
            raise ValueError("A nota não dá mais esse fato.")
        facts = self.read()
        if any(item["id"] == wanted for item in facts):
            raise ValueError("Esse fato já está no grafo.")
        if len(facts) >= MAX_FACTS:
            raise ValueError(f"Limite de {MAX_FACTS} fatos; remova algum antes.")
        return match

    def summary(self, candidate):
        return (
            f"Guardar no grafo de conhecimento: {candidate['subject']} — {candidate['relation']} — "
            f'{candidate["object"]}. Origem: a frase "{candidate["quote"]}" de uma nota sua. '
            "Fica só neste projeto e no backup; nada sai do computador."
        )

    def __call__(self, proposal):
        if proposal.capability != "knowledge" or proposal.action != "add":
            return ExecutionReceipt(
                EffectState.FAILED, "Proposta de grafo inválida.", {"execution_skipped": True}
            )
        try:
            match = self.check(proposal.parameters)
            facts = self.read()
            fact = {
                key: match[key]
                for key in ("id", "subject", "relation", "object", "note_id", "quote")
            }
            fact["added_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._write([*facts, fact])
        except (ValueError, OSError, json.JSONDecodeError) as error:
            message = (
                str(error) if isinstance(error, ValueError) else "Não foi possível gravar o fato."
            )
            return ExecutionReceipt(EffectState.FAILED, message[:300], {"execution_skipped": True})
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Fato guardado no grafo de conhecimento.",
            {"state_verified": True, "fact_id": fact["id"]},
        )

    def remove(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{16}", identifier):
            raise ValueError("Fato inválido.")
        facts = self.read()
        kept = [item for item in facts if item["id"] != identifier]
        if len(kept) == len(facts):
            raise ValueError("Fato não encontrado.")
        self._write(kept)
        return {"message": "Fato removido do grafo de conhecimento."}
