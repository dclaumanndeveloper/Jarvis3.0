"""Synthetic Jarvis 2.0 data, written in the 2.0 formats: no real person, only invented records."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

NOW = 1_900_000_000.0  # 2030-03-17, a fixed "now" for the tests
DAY = 86_400


def _write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
    path.write_bytes(data)


def legacy_folder(root, tag="0"):
    """A 2.0 data folder (%APPDATA%\\Jarvis2.0) with every kind of file the importer sees."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    _write(
        root,
        "memory_db/facts.json",
        {
            "docs": [
                {
                    "type": "fact",
                    "category": "preferências",
                    "document": f"Prefere café sem açúcar {tag}",
                },  # noqa: E501
                {
                    "type": "fact",
                    "category": "trabalho",
                    "document": f"Trabalha com bancos de dados {tag}",
                },  # noqa: E501
                {
                    "type": "fact",
                    "category": "preferências",
                    "document": f"prefere café sem açúcar {tag}",
                },  # noqa: E501
                {"type": "interaction", "document": "não é um fato"},
            ]
        },
    )
    _write(root, "memory_db/facts_embeddings.npy", b"\x93NUMPY")
    _write(root, "memory_db/conversations.json", {"docs": [{"document": "User asked: 'oi'"}]})
    _write(root, "memory_db/facts.pkl", b"\x80\x04 nunca aberto")
    _write(
        root,
        "projects.json",
        {
            "version": 1,
            "active_id": None,
            "projects": {
                "a" * 32: {
                    "id": "a" * 32,
                    "name": f"Reforma {tag}",
                    "goal": "Trocar o piso da sala",
                    "checkpoint": "Orçamentos recebidos",
                    "next_step": "Escolher fornecedor",
                    "decisions": ["Piso vinílico"],
                    "references": ["Catálogo da loja"],
                    "task_ids": [],
                }
            },
        },
    )
    _write(
        root,
        "meetings.json",
        {
            "version": 1,
            "meetings": {
                "b" * 32: {
                    "id": "b" * 32,
                    "state": "published",
                    "title": f"Planejamento {tag}",
                    "project_id": None,
                    "revision": 2,
                    "created_at": "2030-03-01T10:00:00+00:00",
                    "updated_at": "2030-03-01T11:00:00+00:00",
                    "transcript": "texto longo da transcrição que não é importado",
                    "summary": "Definido o cronograma do trimestre.",
                    "decisions": ["Revisão quinzenal"],
                    "tasks": ["Enviar cronograma"],
                    "segments": [],
                }
            },
        },
    )
    future = NOW + 3 * DAY
    items = {
        "agenda-1": {
            "id": "agenda-1",
            "spec": {
                "message": f"Dentista {tag}",
                "zone": "America/Sao_Paulo",
                "at": future,
                "weekdays": [],
                "time": "09:00",
            },  # noqa: E501
            "due": future,
            "status": "scheduled",
            "revision": 1,
            "updated": NOW,
            "history": [],
        },
        "agenda-2": {
            "id": "agenda-2",
            "spec": {
                "message": f"Academia {tag}",
                "zone": "America/Sao_Paulo",
                "at": NOW - 9 * DAY,
                "weekdays": [0, 2, 4],
                "time": "07:30",
            },  # noqa: E501
            "due": NOW - 9 * DAY,
            "status": "scheduled",
            "revision": 1,
            "updated": NOW,
            "history": [],
        },
        "agenda-3": {
            "id": "agenda-3",
            "spec": {
                "message": "Passou",
                "zone": "UTC",
                "at": NOW - DAY,
                "weekdays": [],
                "time": "10:00",
            },  # noqa: E501
            "due": NOW - DAY,
            "status": "scheduled",
            "revision": 1,
            "updated": NOW,
            "history": [],
        },
        "agenda-4": {
            "id": "agenda-4",
            "spec": {
                "message": "x" * 250,
                "zone": "UTC",
                "at": future,
                "weekdays": [],
                "time": "10:00",
            },  # noqa: E501
            "due": future,
            "status": "scheduled",
            "revision": 1,
            "updated": NOW,
            "history": [],
        },
        "agenda-5": {
            "id": "agenda-5",
            "spec": {
                "message": "Cancelado",
                "zone": "UTC",
                "at": future,
                "weekdays": [],
                "time": "10:00",
            },  # noqa: E501
            "due": future,
            "status": "cancelled",
            "revision": 2,
            "updated": NOW,
            "history": [],
        },
    }
    _write(root, "agenda.json", {"version": 1, "items": items})
    _write(
        root,
        "workouts.json",
        {
            "schema_version": 1,
            "source": "Jarvis 2.0",
            "sessions": [
                {
                    "started_at": f"2030-03-0{1 + int(tag) % 8}T07:00:00-03:00",
                    "activity": "corrida",
                    "duration_minutes": 30,
                    "distance_km": 5.0,
                },  # noqa: E501
                {
                    "started_at": "2030-02-20T18:00:00-03:00",
                    "activity": "bicicleta",
                    "duration_minutes": 45,
                },  # noqa: E501
            ],
        },
    )
    _write(root, "screen_time/screen_time_2030-03-10.json", {"Contrato.docx - Word": 600})
    _write(root, "tasks.json", {"version": 3, "executions": {}})
    _write(root, "learning_data/emotional_state.json", {"mood": "x"})
    _write(root, "jarvis_voice_profiles.db", b"SQLite format 3\x00")
    return root


def backup_bytes(folder):
    """A 2.0 backup ZIP of ``folder``, built like jarvis/services/storage/data_backup.py."""
    folder = Path(folder)
    names = sorted(
        path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()
    )
    manifest = {
        "schema_version": 1,
        "created_at": "2030-03-16T12:00:00+00:00",
        "files": [
            {
                "path": name,
                "bytes": (folder / name).stat().st_size,
                "sha256": hashlib.sha256((folder / name).read_bytes()).hexdigest(),
            }
            for name in names
        ],
        "excludes": ["credentials", "models", "logs", "plugins", "face_profile.bin"],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.write(folder / name, name)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    return buffer.getvalue()


def legacy_backup(folder, destination):
    destination = Path(destination)
    destination.write_bytes(backup_bytes(folder))
    return destination


def legacy_profile(folder, destination):
    """A 2.0 profile export: ``profile.json`` plus the backup as ``data.zip``."""
    destination = Path(destination)
    with zipfile.ZipFile(destination, "w") as archive:
        archive.writestr("data.zip", backup_bytes(folder))
        archive.writestr("profile.json", json.dumps({"version": 1, "name": "Perfil sintético"}))
    return destination


def tree_digest(root):
    """Hash and modification time of every file, to prove the source was never written."""
    root = Path(root)
    return {
        path.relative_to(root).as_posix(): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
