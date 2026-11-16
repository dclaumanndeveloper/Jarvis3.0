"""Prepare cloud history for an older Jarvis reader. Stop desktop/core first.

Read-only unless --apply is passed. Only message kind is rewritten; IDs,
provider/model labels and the full original text are preserved. Each changed
SQLite database gets a private, consistent backup before its transaction.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path


def count(database: Path) -> int:
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(messages)")}
        if "kind" not in columns:
            return 0
        return connection.execute("SELECT count(*) FROM messages WHERE kind='cloud_ai'").fetchone()[
            0
        ]


def downgrade(root: Path, *, apply: bool = False) -> dict:
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ValueError("Use o diretório absoluto de dados, sem links simbólicos.")
    projects = root / "projects"
    if projects.is_symlink():
        raise ValueError("Projetos não podem ser um link simbólico.")
    databases = [root / "runtime.sqlite3"] if (root / "runtime.sqlite3").is_file() else []
    databases += sorted(projects.glob("*/runtime.sqlite3"))
    if any(database.is_symlink() or database.parent.is_symlink() for database in databases):
        raise ValueError("Banco/projeto não pode ser um link simbólico.")
    counts = [(database, count(database)) for database in databases]
    result = {"cloud_messages": sum(n for _, n in counts), "applied": False, "backup": None}
    if not apply or not result["cloud_messages"]:
        return result
    parent = root / "maintenance-backups"
    if parent.is_symlink():
        raise ValueError("Destino de segurança não pode ser um link simbólico.")
    parent.mkdir(mode=0o700, exist_ok=True)
    backup = parent / ("ai-history-" + secrets.token_hex(12))
    backup.mkdir(mode=0o700)
    descriptor = os.open(backup / "manifest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(
            {
                f"history-{i}.sqlite3": str(path.relative_to(root))
                for i, (path, amount) in enumerate(counts)
                if amount
            },
            stream,
        )
    for index, (database, amount) in enumerate(counts):
        if not amount:
            continue
        target = backup / f"history-{index}.sqlite3"
        with closing(
            sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=1)
        ) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(descriptor)
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source:
                    with closing(sqlite3.connect(target)) as destination:
                        source.backup(destination)
                connection.execute("UPDATE messages SET kind='deterministic' WHERE kind='cloud_ai'")
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
    result.update(applied=True, backup=str(backup))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    arguments = parser.parse_args()
    try:
        print(json.dumps(downgrade(arguments.data_dir, apply=arguments.apply)))
        return 0
    except (OSError, ValueError, sqlite3.Error):
        print(
            "Falha na preparação do histórico; não reverta o código. Preserve os backups criados."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
