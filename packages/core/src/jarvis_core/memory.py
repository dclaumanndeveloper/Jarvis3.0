"""Índice local, versionado e pesquisável de contexto já pertencente ao Jarvis."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Iterable, Iterator

from .conversation import ConversationMessage
from .notes import LocalNoteExecutor
from .tasks import LocalTaskExecutor
from .project_notebook import ProjectNotebook


class MemoryError(RuntimeError):
    """O índice de memória local não pode ser usado com segurança."""


@dataclass(frozen=True, slots=True)
class MemoryEntry:
    id: str
    source: str
    title: str
    excerpt: str


class LocalMemoryIndex:
    """Snapshot local de notas, tarefas e conversas; não chama modelos nem rede."""

    _SCHEMA_VERSION = 3
    _MAX_ENTRIES = 1_000
    _MAX_EXCERPT = 1_000

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        if not self.path.is_absolute():
            raise MemoryError("O índice de memória deve usar um caminho absoluto.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self.path)
            connection.row_factory = sqlite3.Row
            yield connection
        except sqlite3.Error as exc:
            raise MemoryError("Não foi possível acessar o índice de memória local.") from exc
        finally:
            if connection is not None:
                connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection, connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > self._SCHEMA_VERSION:
                raise MemoryError("Índice de memória criado por uma versão mais nova do Jarvis.")
            if version == 0:
                connection.executescript(
                    """
                    CREATE TABLE memory_entries (
                        id TEXT PRIMARY KEY,
                        source TEXT NOT NULL CHECK(source IN ('note', 'task', 'conversation')),
                        title TEXT NOT NULL,
                        excerpt TEXT NOT NULL,
                        searchable TEXT NOT NULL
                    );
                    CREATE INDEX memory_entries_source_idx ON memory_entries(source);
                    CREATE TABLE memory_exclusions (id TEXT PRIMARY KEY);
                    CREATE TABLE memory_settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
                    INSERT INTO memory_settings(key, value) VALUES ('conversation_retention', 100);
                    PRAGMA user_version = 2;
                    """
                )
            elif version == 1:
                connection.executescript(
                    """
                    CREATE TABLE memory_exclusions (id TEXT PRIMARY KEY);
                    CREATE TABLE memory_settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
                    INSERT INTO memory_settings(key, value) VALUES ('conversation_retention', 100);
                    PRAGMA user_version = 2;
                    """
                )
            if version < 3:
                connection.executescript("""
                    ALTER TABLE memory_entries RENAME TO old_memory_entries;
                    CREATE TABLE memory_entries (
                        id TEXT PRIMARY KEY,
                        source TEXT NOT NULL CHECK(source IN ('note', 'task', 'conversation', 'project')),
                        title TEXT NOT NULL, excerpt TEXT NOT NULL, searchable TEXT NOT NULL
                    );
                    INSERT INTO memory_entries SELECT * FROM old_memory_entries;
                    DROP TABLE old_memory_entries;
                    CREATE INDEX memory_entries_source_idx ON memory_entries(source);
                    PRAGMA user_version = 3;
                """)

    def refresh(
        self,
        notes: LocalNoteExecutor,
        tasks: LocalTaskExecutor,
        messages: Iterable[ConversationMessage],
        notebook: ProjectNotebook | None = None,
    ) -> None:
        """Substitui o snapshot inteiro para refletir alterações e exclusões."""
        if self.snapshot_frozen():
            return
        entries: list[MemoryEntry] = []
        if notebook is not None:
            data = notebook.read()
            labels = {"objective": "Objetivo do projeto", "description": "Descrição do projeto", "stopping_point": "Onde parei no projeto", "next_step": "Próximo passo do projeto"}
            for key, label in labels.items():
                if data[key].strip():
                    entries.append(MemoryEntry(f"project:{key}", "project", label, data[key]))
            for index, decision in enumerate(data["decisions"]):
                entries.append(MemoryEntry(f"project:decision:{index}", "project", "Decisão do projeto", decision["text"]))
        for note in notes.list():
            content = notes.read(note["id"])
            if content:
                entries.append(MemoryEntry(f"note:{note['id']}", "note", "Nota local", content))
        for task in tasks.list():
            detail = f"{task['title']} · {task['status']}"
            if task["due_date"]:
                detail += f" · prazo: {task['due_date']}"
            detail += f" · estado: {task['phase']} · responsável: {task['assignee'] or 'não definido'}"
            if task["steps"]:
                detail += "\n" + "\n".join(f"{'Concluída' if step['done'] else 'Pendente'}: {step['title']}" for step in task["steps"])
            entries.append(MemoryEntry(f"task:{task['id']}", "task", task["title"], detail))
        retention = self.conversation_retention()
        retained_messages = () if retention == 0 else tuple(messages)[-retention:]
        for message in retained_messages:
            author = "Você" if message.role == "user" else "Jarvis"
            entries.append(MemoryEntry(f"conversation:{message.id}", "conversation", author, message.content))

        if len(entries) > self._MAX_ENTRIES:
            entries = entries[-self._MAX_ENTRIES:]
        with self._connection() as connection, connection:
            excluded = {row["id"] for row in connection.execute("SELECT id FROM memory_exclusions")}
            entries = [entry for entry in entries if entry.id not in excluded]
            connection.execute("DELETE FROM memory_entries")
            connection.executemany(
                "INSERT INTO memory_entries(id, source, title, excerpt, searchable) VALUES (?, ?, ?, ?, ?)",
                [
                    (entry.id, entry.source, entry.title, entry.excerpt[: self._MAX_EXCERPT], (entry.title + "\n" + entry.excerpt).casefold()[: self._MAX_EXCERPT])
                    for entry in entries
                ],
            )

    def snapshot_frozen(self) -> bool:
        with self._connection() as connection:
            row = connection.execute("SELECT value FROM memory_settings WHERE key = 'snapshot_frozen'").fetchone()
            return bool(row and row[0])

    def freeze_snapshot(self, frozen: bool) -> None:
        with self._connection() as connection, connection:
            connection.execute("INSERT OR REPLACE INTO memory_settings(key, value) VALUES ('snapshot_frozen', ?)", (int(frozen),))

    def search(self, query: str, *, limit: int = 20) -> tuple[MemoryEntry, ...]:
        normalized = query.casefold().strip()
        if not normalized or len(normalized) > 200 or not 1 <= limit <= 50:
            return ()
        words = tuple(word for word in normalized.split() if word)
        if not words:
            return ()
        where = " AND ".join("searchable LIKE ?" for _ in words)
        parameters = tuple(f"%{word}%" for word in words) + (limit,)
        with self._connection() as connection:
            rows = connection.execute(
                f"""SELECT id, source, title, excerpt FROM memory_entries
                WHERE {where}
                ORDER BY CASE source WHEN 'note' THEN 0 WHEN 'task' THEN 1 ELSE 2 END, id DESC
                LIMIT ?""",
                parameters,
            ).fetchall()
        return tuple(MemoryEntry(row["id"], row["source"], row["title"], row["excerpt"]) for row in rows)

    def list(self, *, limit: int = 100) -> tuple[MemoryEntry, ...]:
        if not 1 <= limit <= 100:
            raise MemoryError("Limite de memória inválido.")
        with self._connection() as connection:
            rows = connection.execute("SELECT id, source, title, excerpt FROM memory_entries ORDER BY source, id DESC LIMIT ?", (limit,)).fetchall()
        return tuple(MemoryEntry(row["id"], row["source"], row["title"], row["excerpt"]) for row in rows)

    def exclude(self, entry_id: str) -> bool:
        if not entry_id or len(entry_id) > 100:
            return False
        with self._connection() as connection, connection:
            if connection.execute("SELECT 1 FROM memory_entries WHERE id = ?", (entry_id,)).fetchone() is None:
                return False
            connection.execute("INSERT OR IGNORE INTO memory_exclusions(id) VALUES (?)", (entry_id,))
            connection.execute("DELETE FROM memory_entries WHERE id = ?", (entry_id,))
        return True

    def excluded(self) -> tuple[str, ...]:
        with self._connection() as connection:
            rows = connection.execute("SELECT id FROM memory_exclusions ORDER BY id").fetchall()
        return tuple(row["id"] for row in rows)

    def include(self, entry_id: str) -> bool:
        with self._connection() as connection, connection:
            return connection.execute("DELETE FROM memory_exclusions WHERE id = ?", (entry_id,)).rowcount == 1

    def conversation_retention(self) -> int:
        with self._connection() as connection:
            row = connection.execute("SELECT value FROM memory_settings WHERE key = 'conversation_retention'").fetchone()
        value = row["value"] if row is not None else 100
        return value if isinstance(value, int) and 0 <= value <= 100 else 100

    def set_conversation_retention(self, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
            raise MemoryError("Retenção de conversas inválida.")
        with self._connection() as connection, connection:
            connection.execute("UPDATE memory_settings SET value = ? WHERE key = 'conversation_retention'", (value,))

    def entries(self, entry_ids: list[str]) -> tuple[MemoryEntry, ...]:
        """Resolve IDs do snapshot atual, sem aceitar conteúdo enviado pela UI."""
        if not 1 <= len(entry_ids) <= 8 or len(set(entry_ids)) != len(entry_ids):
            return ()
        placeholders = ", ".join("?" for _ in entry_ids)
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT id, source, title, excerpt FROM memory_entries WHERE id IN ({placeholders})",
                tuple(entry_ids),
            ).fetchall()
        by_id = {row["id"]: MemoryEntry(row["id"], row["source"], row["title"], row["excerpt"]) for row in rows}
        return tuple(by_id[entry_id] for entry_id in entry_ids if entry_id in by_id)
