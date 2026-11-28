"""Reviewed import of Jarvis 2.0 data (Phase 13a): the source is only read, never changed.

Three sources are accepted, all chosen by the person by absolute path:

* the 2.0 data folder (``%APPDATA%\\Jarvis2.0`` on Windows);
* a 2.0 backup ZIP (``manifest.json`` with ``schema_version`` 1 and a SHA-256 per file);
* a 2.0 profile export ZIP (``profile.json`` plus the backup as ``data.zip``).

Only five 2.0 formats are read, each with a size limit and its own validation: memory facts,
projects, meetings, the local agenda and workouts. Facts, projects and meetings become notes,
agenda items become agenda items of the open project, and workouts are merged into its history.
Everything else that the source holds is listed with the reason it is not imported (conversation
history, vectors, pickles that are never opened, SQLite databases, cognition state, window titles
from the 2.0 screen time, voice profiles...).

The preview shows the counts and a fingerprint of the exact bytes read. A single-use confirmation
reads the source again, refuses if any byte changed, then writes. A ledger of what was imported
(``legacy-import.json``, only hashes) makes a repeated import add nothing twice.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .agenda import next_occurrence, validate_spec
from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal
from .workout_formats import parse_workouts

REVIEW_TTL = 300
LEDGER = "legacy-import.json"
MAX_LEDGER = 2 * 1024 * 1024
MAX_KEYS = 20_000
MAX_NOTES = 300
NOTE_LIMIT = 9_000
MAX_MANIFEST = 1_000_000
MAX_PROFILE_JSON = 64 * 1024
MAX_DATA_ZIP = 2_000_000_000
# The five formats that are read, with the most bytes read from each.
READ = {
    "memory_db/facts.json": 20 * 1024 * 1024,
    "projects.json": 4 * 1024 * 1024,
    "meetings.json": 32 * 1024 * 1024,
    "agenda.json": 4 * 1024 * 1024,
    "workouts.json": 2 * 1024 * 1024,
}
# Names of the 2.0 allowlist (jarvis/services/storage/data_backup.py), used only to list what
# the source has. Nothing here is opened.
_TOP = {
    "calendar_cache.json",
    "agenda.json",
    "health.sqlite3",
    "workouts.json",
    "workflows.json",
    "tasks.json",
    "projects.json",
    "project_reminders.json",
    "meetings.json",
    "inbox.json",
    "event_routines.json",
    "jarvis_data.db",
    "jarvis_voice_profiles.db",
}
_LEARNING = {
    "learned_patterns.json",
    "learning_checkpoint.json",
    "user_preferences.json",
    "learning_sessions.json",
    "interaction_history.jsonl",
    "interaction_history.offset",
    "self_model.json",
    "emotional_state.json",
    "identity.json",
    "goals.json",
    "existential.json",
    "deep_self.json",
    "global_workspace.json",
}
_MEMORY = {
    "conversations.json",
    "facts.json",
    "docs_rag.json",
    "conversations_embeddings.npy",
    "facts_embeddings.npy",
    "docs_embeddings.npy",
    "conversations.snapshot.npz",
    "facts.snapshot.npz",
    "docs_rag.snapshot.npz",
    "conversations.pkl",
    "facts.pkl",
    "docs_rag.pkl",
}
_INDEX_FILES = {
    "embedding-profile.json",
    "conversations.snapshot.npz",
    "facts.snapshot.npz",
    "docs_rag.snapshot.npz",
    "conversations.json",
    "facts.json",
    "docs_rag.json",
    "conversations_embeddings.npy",
    "facts_embeddings.npy",
    "docs_embeddings.npy",
}
_OTHER = {
    "metacognition_data/quality_history.json",
    "agent_telemetry/agent_runs.json",
    "scheduling/scheduling_jobs.json",
}
_SCREEN = re.compile(r"screen_time_\d{4}-\d{2}-\d{2}\.json")

# (label, reason) for each group of 2.0 files that is deliberately not imported.
NOT_IMPORTED = {
    "conversations": (
        "Histórico de conversas",
        "não é recriado: o 3.0 guarda as conversas por projeto e não reescreve diálogos antigos.",
    ),
    "documents": (
        "Documentos indexados da memória",
        "importe os arquivos originais pela Memória semântica, que recalcula o índice.",
    ),
    "vectors": (
        "Vetores e índices de embeddings",
        "dependem do modelo usado no 2.0; o 3.0 recalcula os seus.",
    ),
    "pickles": (
        "Memória em formato pickle",
        "nunca é aberta, porque ler um pickle pode executar código.",
    ),
    "plans": (
        "Planos, fluxos, agendamentos e rotinas por evento",
        "no 2.0 rodavam sozinhos; no 3.0 cada passo é revisado. Recrie como rotina de comandos.",
    ),
    "inbox": (
        "Caixa de avisos e ajustes de lembretes de projeto",
        "são avisos já entregues e preferências do 2.0, sem dados para migrar.",
    ),
    "screen_time": (
        "Tempo de tela",
        "o 2.0 gravava o título da janela; o 3.0 guarda só o nome do aplicativo.",
    ),
    "databases": (
        "Bancos SQLite (saúde e dados gerais)",
        "não são abertos pelo importador; reimporte os arquivos originais de saúde e treinos.",
    ),
    "voice": ("Perfis de voz", "são biometria e não são migrados."),
    "cognition": (
        "Estado de cognição, aprendizado e telemetria",
        "o 3.0 calcula indicadores sob consulta e não guarda esse estado.",
    ),
    "calendar_cache": (
        "Cache de calendários externos",
        "conecte o calendário de novo no 3.0; nada da conta é copiado.",
    ),
}


class LegacyError(ValueError):
    pass


def allowed(name):
    """Port of the 2.0 allowlist: a relative POSIX name the 2.0 backup could hold."""
    if not isinstance(name, str) or not name or len(name) > 300:
        return False
    parts = PurePosixPath(name).parts
    if "\\" in name or name.startswith("/") or any(part in {".", ".."} for part in parts):
        return False
    if name != PurePosixPath(name).as_posix():
        return False
    if name in _TOP or name in _OTHER:
        return True
    if len(parts) == 4 and parts[:2] == ("memory_db", "embedding_indexes"):
        return bool(re.fullmatch(r"[a-f0-9]{32}", parts[2])) and parts[3] in _INDEX_FILES
    return len(parts) == 2 and (
        (parts[0] == "memory_db" and parts[1] in _MEMORY)
        or (parts[0] == "learning_data" and parts[1] in _LEARNING)
        or (parts[0] == "screen_time" and _SCREEN.fullmatch(parts[1]) is not None)
    )


def _group(name):
    """Which ``NOT_IMPORTED`` group a 2.0 file falls in, or None when it is read."""
    if name in READ:
        return None
    parts = PurePosixPath(name).parts
    if parts[0] == "memory_db":
        if len(parts) == 4 or name.endswith((".npy", ".npz")):
            return "vectors"
        if name.endswith(".pkl"):
            return "pickles"
        return "documents" if parts[1].startswith("docs") else "conversations"
    if parts[0] == "screen_time":
        return "screen_time"
    if parts[0] in {"learning_data", "metacognition_data", "agent_telemetry"}:
        return "cognition"
    if name in {"tasks.json", "workflows.json", "event_routines.json"} or parts[0] == "scheduling":
        return "plans"
    if name in {"inbox.json", "project_reminders.json"}:
        return "inbox"
    if name == "jarvis_voice_profiles.db":
        return "voice"
    if name in {"health.sqlite3", "jarvis_data.db"}:
        return "databases"
    return "calendar_cache"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


# --- reading the source -------------------------------------------------------------------------


def _inside(root, name):
    """Path of ``name`` under ``root`` without following a link anywhere on the way."""
    path = root
    for part in PurePosixPath(name).parts:
        path = path / part
        if path.is_symlink():
            raise LegacyError("A origem contém um link simbólico; nada foi lido.")
    return path


def _folder(root):
    present, data = [], {}
    candidates = sorted(_TOP | _OTHER)
    candidates += [f"memory_db/{name}" for name in sorted(_MEMORY)]
    candidates += [f"learning_data/{name}" for name in sorted(_LEARNING)]
    for name in candidates:
        if _inside(root, name).is_file():
            present.append(name)
    screen = _inside(root, "screen_time")
    if screen.is_dir():
        for item in sorted(screen.iterdir())[:4000]:
            if _SCREEN.fullmatch(item.name) and item.is_file() and not item.is_symlink():
                present.append(f"screen_time/{item.name}")
    indexes = _inside(root, "memory_db/embedding_indexes")
    if indexes.is_dir() and any(indexes.iterdir()):
        present.append("memory_db/embedding_indexes")
    for name, limit in READ.items():
        if name in present:
            path = _inside(root, name)
            if path.stat().st_size > limit:
                raise LegacyError(f"{name} passa do limite de {limit // (1024 * 1024)} MiB.")
            with path.open("rb") as stream:  # read only; the source is never written
                raw = stream.read(limit + 1)
            if len(raw) > limit:
                raise LegacyError(f"{name} passa do limite de {limit // (1024 * 1024)} MiB.")
            data[name] = raw
    return present, data, None


def _backup(archive):
    """Read a 2.0 backup ZIP: manifest checked, and each file read verified against its hash."""
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise LegacyError("O ZIP repete um arquivo; nada foi lido.")
    if "manifest.json" not in names:
        raise LegacyError("O ZIP não é um backup do Jarvis 2.0 (falta o manifest.json).")
    info = archive.getinfo("manifest.json")
    if info.file_size > MAX_MANIFEST:
        raise LegacyError("Manifesto do backup grande demais.")
    try:
        manifest = json.loads(archive.read("manifest.json"))
    except (ValueError, RecursionError) as error:
        raise LegacyError("Manifesto do backup ilegível.") from error
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != 1
        or not isinstance(files, list)
        or len(files) > 10_000
    ):
        raise LegacyError("Backup do Jarvis 2.0 em versão desconhecida.")
    entries = {}
    for entry in files:
        if (
            not isinstance(entry, dict)
            or not allowed(entry.get("path"))
            or type(entry.get("bytes")) is not int
            or not isinstance(entry.get("sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) is None
        ):
            raise LegacyError("O manifesto do backup lista um arquivo inválido.")
        entries[entry["path"]] = entry
    if len(entries) != len(files) or set(names) != set(entries) | {"manifest.json"}:
        raise LegacyError("O conteúdo do ZIP difere do manifesto; nada foi lido.")
    data = {}
    for name, limit in READ.items():
        entry = entries.get(name)
        if entry is None:
            continue
        member = archive.getinfo(name)
        if member.file_size != entry["bytes"] or member.file_size > limit:
            raise LegacyError(f"{name} tem tamanho diferente do manifesto ou acima do limite.")
        with archive.open(member) as stream:
            raw = stream.read(limit + 1)
        if len(raw) != entry["bytes"] or _sha(raw) != entry["sha256"]:
            raise LegacyError(f"{name} não confere com o SHA-256 do manifesto; nada foi lido.")
        data[name] = raw
    created = manifest.get("created_at")
    created = created[:40] if isinstance(created, str) else None
    present = sorted(entries)
    if any(name.startswith("memory_db/embedding_indexes/") for name in present):
        present = [n for n in present if not n.startswith("memory_db/embedding_indexes/")]
        present.append("memory_db/embedding_indexes")
    return present, data, created


def read_source(path):
    """(kind, present names, {name: bytes} for the five formats read, created_at or None)."""
    if not isinstance(path, str) or not 1 <= len(path) <= 4000 or path.startswith(("\\\\", "//")):
        raise LegacyError("Informe o caminho absoluto, local, da pasta ou do ZIP do Jarvis 2.0.")
    source = Path(path)
    if not source.is_absolute():
        raise LegacyError("Informe o caminho absoluto, local, da pasta ou do ZIP do Jarvis 2.0.")
    for part in (source, *source.parents):
        if part.is_symlink():
            raise LegacyError("A origem contém um link simbólico; nada foi lido.")
    if source.is_dir():
        return ("pasta", *_folder(source))
    if not source.is_file() or source.suffix.lower() != ".zip":
        raise LegacyError("Escolha a pasta de dados do Jarvis 2.0 ou um ZIP exportado por ele.")
    try:
        with zipfile.ZipFile(source) as archive:
            names = set(archive.namelist())
            if names == {"profile.json", "data.zip"}:
                if archive.getinfo("profile.json").file_size > MAX_PROFILE_JSON:
                    raise LegacyError("profile.json grande demais.")
                if archive.getinfo("data.zip").file_size > MAX_DATA_ZIP:
                    raise LegacyError("Backup interno do perfil grande demais.")
                with archive.open("data.zip") as inner, zipfile.ZipFile(inner) as backup:
                    return ("perfil", *_backup(backup))
            return ("backup", *_backup(archive))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError) as error:
        raise LegacyError("ZIP ilegível ou corrompido.") from error


# --- understanding the five formats -------------------------------------------------------------


def _json(data, name):
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError, RecursionError) as error:
        raise LegacyError(f"{name} do Jarvis 2.0 está ilegível.") from error
    if not isinstance(value, dict):
        raise LegacyError(f"{name} do Jarvis 2.0 tem formato desconhecido.")
    return value


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    value = "".join(ch for ch in value if ch in "\n\t" or ord(ch) >= 32).strip()
    return value[:limit]


def _facts(raw):
    docs = _json(raw, "facts.json").get("docs")
    if not isinstance(docs, list) or len(docs) > 50_000:
        raise LegacyError("facts.json do Jarvis 2.0 tem formato desconhecido.")
    facts, seen = [], set()
    for doc in docs:
        if not isinstance(doc, dict) or doc.get("type", "fact") != "fact":
            continue
        text = _text(doc.get("document"), 2000)
        if not text or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        facts.append((_text(doc.get("category"), 80) or "geral", text))
    return facts


def _projects(raw):
    data = _json(raw, "projects.json")
    projects = data.get("projects")
    if data.get("version") != 1 or not isinstance(projects, dict) or len(projects) > 100:
        raise LegacyError("projects.json do Jarvis 2.0 em versão desconhecida.")
    notes = []
    for record in projects.values():
        if not isinstance(record, dict) or not _text(record.get("name"), 80):
            raise LegacyError("projects.json do Jarvis 2.0 tem um projeto inválido.")
        lines = [f"Projeto do Jarvis 2.0: {_text(record['name'], 80)}"]
        labels = (
            ("goal", "Objetivo"),
            ("checkpoint", "Onde parou"),
            ("next_step", "Próximo passo"),
        )
        for key, label in labels:
            value = _text(record.get(key), 4000)
            if value:
                lines.append(f"{label}: {value}")
        for key, label in (("decisions", "Decisões"), ("references", "Referências")):
            values = record.get(key)
            items = [_text(v, 1000) for v in values[:30]] if isinstance(values, list) else []
            if any(items):
                lines.append(f"{label}:")
                lines += [f"- {item}" for item in items if item]
        notes.append("\n".join(lines)[:NOTE_LIMIT])
    return notes


def _meetings(raw):
    data = _json(raw, "meetings.json")
    meetings = data.get("meetings")
    if data.get("version") != 1 or not isinstance(meetings, dict) or len(meetings) > 50:
        raise LegacyError("meetings.json do Jarvis 2.0 em versão desconhecida.")
    notes = []
    for record in meetings.values():
        if not isinstance(record, dict) or not _text(record.get("title"), 80):
            raise LegacyError("meetings.json do Jarvis 2.0 tem uma reunião inválida.")
        lines = [f"Reunião do Jarvis 2.0: {_text(record['title'], 80)}"]
        created = _text(record.get("created_at"), 40)
        if created:
            lines.append(f"Data: {created}")
        summary = _text(record.get("summary"), 4000)
        if summary:
            lines.append(f"Ata: {summary}")
        for key, label in (("decisions", "Decisões"), ("tasks", "Tarefas citadas")):
            values = record.get(key)
            items = [_text(v, 1000) for v in values[:30]] if isinstance(values, list) else []
            if any(items):
                lines.append(f"{label}:")
                lines += [f"- {item}" for item in items if item]
        if len(lines) > 2 or summary:
            notes.append("\n".join(lines)[:NOTE_LIMIT])
    return notes


def _agenda(raw, now):
    """(items ready for the 3.0 agenda, {reason: count} of the ones left out)."""
    data = _json(raw, "agenda.json")
    items = data.get("items")
    if data.get("version") != 1 or not isinstance(items, dict) or len(items) > 100:
        raise LegacyError("agenda.json do Jarvis 2.0 em versão desconhecida.")
    ready, skipped = [], {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for item in items.values():
        if not isinstance(item, dict) or item.get("status") != "scheduled":
            skip("concluídos, cancelados ou perdidos no 2.0")
            continue
        spec, due = item.get("spec"), item.get("due")
        try:
            if (
                not isinstance(spec, dict)
                or type(due) not in (int, float)
                or not math.isfinite(due)
            ):
                raise ValueError
            message, zone, days = spec.get("message"), spec.get("zone"), spec.get("weekdays")
            if not isinstance(message, str) or len(message.strip()) > 200:
                skip("mensagem acima de 200 caracteres")
                continue
            if not isinstance(days, list) or any(
                type(day) is not int or day not in range(7) for day in days
            ):
                raise ValueError
            when = datetime.fromtimestamp(due, ZoneInfo(zone))
            draft = {
                "message": message,
                "local": when.replace(tzinfo=None).isoformat(timespec="seconds"),
                "zone": zone,
                "fold": when.fold,
                "weekdays": sorted(set(days)),
            }
            if draft["weekdays"]:
                # A recurring 2.0 item keeps its wall-clock time; the next occurrence is recomputed.
                clock = datetime.strptime(spec.get("time"), "%H:%M").time()
                draft["local"] = datetime.combine(when.date(), clock).isoformat(timespec="seconds")
                draft["fold"] = 0
                due = next_occurrence(draft, max(now, due - 86_400))
                when = datetime.fromtimestamp(due, ZoneInfo(zone))
                draft["local"] = when.replace(tzinfo=None).isoformat(timespec="seconds")
                draft["fold"] = when.fold
            elif due <= now:
                skip("data única já passou")
                continue
            clean, stamp = validate_spec(draft)
        except (ValueError, TypeError, OverflowError, OSError, ZoneInfoNotFoundError):
            skip("data, fuso ou dias inválidos")
            continue
        ready.append({"spec": clean, "due": stamp})
    return ready, skipped


def _chunks(facts):
    """Facts, already in order, as (note text, how many facts it holds) of at most NOTE_LIMIT."""
    notes, lines = [], []
    title = "Fatos importados do Jarvis 2.0"
    for category, text in facts:
        line = f"- [{category}] {' '.join(text.split())}"
        if lines and len("\n".join([title, *lines, line])) > NOTE_LIMIT:
            notes.append(("\n".join([title, *lines]), len(lines)))
            lines = []
        lines.append(line)
    if lines:
        notes.append(("\n".join([title, *lines]), len(lines)))
    return notes


def _key(kind, value):
    return _sha(json.dumps([kind, value], sort_keys=True, ensure_ascii=False).encode())


def build_plan(data, *, now, known=frozenset()):
    """What would be written, with every item already in the ledger left out."""
    already = {"facts": 0, "projects": 0, "meetings": 0, "agenda": 0}
    facts = _facts(data["memory_db/facts.json"]) if "memory_db/facts.json" in data else []
    new_facts = []
    for category, text in facts:
        key = _key("fact", text.casefold())
        if key in known:
            already["facts"] += 1
        else:
            new_facts.append((category, text, key))
    new_facts.sort(key=lambda fact: fact[0].casefold())
    notes, position = [], 0
    for text, count in _chunks([(category, text) for category, text, _ in new_facts]):
        keys = [key for _, _, key in new_facts[position : position + count]]
        notes.append({"kind": "facts", "content": text, "keys": keys})
        position += count
    for kind, reader in (("projects", _projects), ("meetings", _meetings)):
        name = f"{kind}.json"
        for text in reader(data[name]) if name in data else []:
            key = _key(kind, text)
            if key in known:
                already[kind] += 1
            else:
                notes.append({"kind": kind, "content": text, "keys": [key]})
    agenda, skipped = _agenda(data["agenda.json"], now) if "agenda.json" in data else ([], {})
    events = []
    for item in agenda:
        key = _key("agenda", item["spec"])
        if key in known:
            already["agenda"] += 1
        else:
            events.append({**item, "key": key})
    workouts = []
    if "workouts.json" in data:
        workouts = parse_workouts(_json(data["workouts.json"], "workouts.json"))
    if len(notes) > MAX_NOTES:
        raise LegacyError(f"A importação criaria mais de {MAX_NOTES} notas; divida a origem.")
    return {
        "notes": notes,
        "agenda": events,
        "workouts": workouts,
        "facts": len(new_facts),
        "already": already,
        "skipped": skipped,
    }


class LegacyImport:
    """Executor for ``legacy_import``: one reviewed, single-use import into the open project."""

    def __init__(self, workspace, *, notes, agenda, workouts, clock=time.monotonic, now=time.time):
        workspace = Path(workspace)
        if not workspace.is_absolute():
            raise ValueError("Projeto deve ser absoluto.")
        self.ledger = workspace / LEDGER
        self._notes, self._agenda, self._workouts = notes, agenda, workouts
        self._clock, self._now = clock, now
        self._pending = {}

    # --- ledger -------------------------------------------------------------------------------

    def _read_ledger(self):
        if self.ledger.is_symlink():
            raise LegacyError("Registro de importação inválido.")
        if not self.ledger.exists():
            return {"version": 1, "keys": [], "runs": []}
        if self.ledger.stat().st_size > MAX_LEDGER:
            raise LegacyError("Registro de importação grande demais.")
        try:
            data = json.loads(self.ledger.read_text(encoding="utf-8"))
        except (ValueError, RecursionError) as error:
            raise LegacyError("Registro de importação ilegível; nada foi importado.") from error
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "keys", "runs"}
            or data["version"] != 1
            or not isinstance(data["keys"], list)
            or not isinstance(data["runs"], list)
            or any(
                not isinstance(k, str) or re.fullmatch(r"[0-9a-f]{64}", k) is None
                for k in data["keys"]
            )
        ):
            raise LegacyError("Registro de importação ilegível; nada foi importado.")
        return data

    def _write_ledger(self, data):
        if len(data["keys"]) > MAX_KEYS:
            raise LegacyError("O registro de importação está cheio.")
        data["runs"] = data["runs"][-50:]
        temporary = self.ledger.with_name(LEDGER + ".tmp")
        if temporary.is_symlink() or self.ledger.is_symlink():
            raise LegacyError("Registro de importação inválido.")
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        temporary.replace(self.ledger)

    # --- review -------------------------------------------------------------------------------

    def status(self):
        try:
            runs = self._read_ledger()["runs"][-5:]
            problem = ""
        except LegacyError as error:
            runs, problem = [], str(error)
        return {
            "runs": runs,
            "problem": problem,
            "reads": ["fatos da memória", "projetos", "reuniões", "agenda local", "treinos"],
            "not_imported": [
                {"what": label, "reason": reason} for label, reason in NOT_IMPORTED.values()
            ],
            "how": (
                "Informe a pasta de dados do Jarvis 2.0 (no Windows, %APPDATA%\\Jarvis2.0), um "
                "backup ZIP ou um perfil exportado por ele. A origem só é lida; nada nela muda."
            ),
        }

    def _inspect(self, path):
        kind, present, data, created = read_source(path)
        fingerprint = _sha(
            json.dumps(
                {"kind": kind, "files": {name: _sha(raw) for name, raw in sorted(data.items())}},
                sort_keys=True,
            ).encode()
        )
        known = frozenset(self._read_ledger()["keys"])
        plan = build_plan(data, now=self._now(), known=known)
        groups = {}
        for name in present:
            group = _group(name)
            if group is not None:
                groups[group] = groups.get(group, 0) + 1
        return kind, created, fingerprint, plan, groups

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if action != "import" or not isinstance(payload, dict):
            raise LegacyError("Ação inválida.")
        self._expire()
        if len(self._pending) >= 2:
            raise LegacyError("Descarte as revisões anteriores antes de preparar outra.")
        path = payload.get("path")
        kind, created, fingerprint, plan, groups = self._inspect(path)
        counts = {
            "facts": plan["facts"],
            "projects": sum(1 for note in plan["notes"] if note["kind"] == "projects"),
            "meetings": sum(1 for note in plan["notes"] if note["kind"] == "meetings"),
            "agenda": len(plan["agenda"]),
            "workouts": len(plan["workouts"]),
            "notes": len(plan["notes"]),
        }
        if not any(counts.values()) and not any(plan["already"].values()):
            raise LegacyError(
                "Nada para importar: a origem não tem fatos, projetos, reuniões, agenda nem "
                "treinos do Jarvis 2.0."
            )
        request_id = secrets.token_hex(16)
        preview = {
            "path": path,
            "kind": kind,
            "created_at": created,
            "fingerprint": fingerprint,
            "counts": counts,
            "already": plan["already"],
            "skipped": [
                {"what": "Compromissos da agenda", "count": n, "reason": reason}
                for reason, n in sorted(plan["skipped"].items())
            ],
            "not_imported": [
                {"what": NOT_IMPORTED[g][0], "files": n, "reason": NOT_IMPORTED[g][1]}
                for g, n in sorted(groups.items())
            ],
            "effect": (
                "Cria as notas listadas, acrescenta os compromissos à agenda deste projeto (só "
                "lembretes locais) e junta os treinos ao histórico sem substituir nenhum. A "
                "origem é lida de novo e, se algum byte mudou, nada é gravado. O que já foi "
                "importado antes não entra duas vezes."
            ),
        }
        signature = _sha(json.dumps({"id": request_id, **preview}, sort_keys=True).encode())
        self._pending[request_id] = {
            "path": path,
            "fingerprint": fingerprint,
            "hash": signature,
            "expires": self._clock() + REVIEW_TTL,
        }
        return {
            "request_id": request_id,
            "payload_hash": signature,
            "expires_in": REVIEW_TTL,
            "preview": preview,
        }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if not item or item["hash"] != parameters.get("payload_hash"):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        self._draft(parameters)
        return "import"

    def summary(self, parameters):
        self._draft(parameters)
        return "Importação do Jarvis 2.0: gravar no projeto aberto o que a revisão mostrou."

    def discard(self):
        self._pending.clear()

    reset = close = discard

    # --- writing ------------------------------------------------------------------------------

    def _write_agenda(self, events):
        agenda = self._agenda
        with agenda._lock:
            data = agenda.read()
            fresh = []
            for event in events:
                if any(
                    old["status"] == "scheduled" and old["spec"] == event["spec"]
                    for old in data["items"].values()
                ):
                    continue
                fresh.append(event)
            if len(data["items"]) + len(fresh) > 100:
                raise LegacyError(
                    "A agenda passaria de 100 compromissos; remova registros terminais antes."
                )
            for event in fresh:
                identifier = secrets.token_hex(16)
                data["items"][identifier] = {
                    "id": identifier,
                    "spec": event["spec"],
                    "due": event["due"],
                    "revision": 1,
                    "history": [],
                    "status": "scheduled",
                }
            if fresh:
                agenda._write(data)
        return len(fresh)

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "legacy_import" or proposal.action != "import":
                raise ValueError("Ação inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
            kind, _, fingerprint, plan, _ = self._inspect(item["path"])
            if fingerprint != item["fingerprint"]:
                raise ValueError("A origem mudou depois da revisão; nada foi importado.")
            ledger = self._read_ledger()
            # Workouts first: a merge either fits whole or writes nothing.
            workouts = {"added": 0, "duplicates": 0}
            if plan["workouts"]:
                workouts, payload = self._workouts.merge(plan["workouts"])
        except (ValueError, OSError, KeyError, TypeError) as error:
            message = (
                str(error)[:300]
                if isinstance(error, ValueError)
                else "Não foi possível ler a origem do Jarvis 2.0."
            )
            return ExecutionReceipt(EffectState.FAILED, message, skipped)
        done = {"notes": 0, "agenda": 0, "workouts": 0}
        try:
            if workouts["added"]:
                self._workouts.write(payload)
                done["workouts"] = workouts["added"]
            for note in plan["notes"]:
                create = ActionProposal(
                    "notes", "create", {"content": note["content"]}, "Nota importada do Jarvis 2.0"
                )
                receipt = self._notes(create)
                if receipt.state is not EffectState.CONFIRMED:
                    raise LegacyError("Uma nota não pôde ser gravada.")
                done["notes"] += 1
                ledger["keys"] = [*ledger["keys"], *note["keys"]]
                self._write_ledger(ledger)
            if plan["agenda"]:
                done["agenda"] = self._write_agenda(plan["agenda"])
                ledger["keys"] = [*ledger["keys"], *(event["key"] for event in plan["agenda"])]
            ledger["runs"].append(
                {
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "kind": kind,
                    "fingerprint": fingerprint,
                    **done,
                }
            )
            self._write_ledger(ledger)
        except (ValueError, OSError, KeyError, TypeError) as error:
            message = str(error)[:200] if isinstance(error, ValueError) else "Falha ao gravar."
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                f"Importação interrompida: {message} Já gravado: {done['notes']} nota(s), "
                f"{done['agenda']} compromisso(s), {done['workouts']} treino(s). Repetir não "
                "duplica as notas já registradas.",
                {**done, "fingerprint": fingerprint},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Importado do Jarvis 2.0: {done['notes']} nota(s), {done['agenda']} compromisso(s) e "
            f"{done['workouts']} treino(s) novo(s) ({workouts['duplicates']} já existiam). A "
            "origem não foi alterada.",
            {"state_verified": True, **done, "fingerprint": fingerprint},
        )
