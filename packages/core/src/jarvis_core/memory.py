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

    _SCHEMA_VERSION = 1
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
                    PRAGMA user_version = 1;
                    """
                )

    def refresh(
        self,
        notes: LocalNoteExecutor,
        tasks: LocalTaskExecutor,
        messages: Iterable[ConversationMessage],
    ) -> None:
        """Substitui o snapshot inteiro para refletir alterações e exclusões."""
        entries: list[MemoryEntry] = []
        for note in notes.list():
            content = notes.read(note["id"])
            if content:
                entries.append(MemoryEntry(f"note:{note['id']}", "note", "Nota local", content))
        for task in tasks.list():
            detail = f"{task['title']} · {task['status']}"
            if task["due_date"]:
                detail += f" · prazo: {task['due_date']}"
            entries.append(MemoryEntry(f"task:{task['id']}", "task", task["title"], detail))
        for message in tuple(messages)[-self._MAX_ENTRIES:]:
            author = "Você" if message.role == "user" else "Jarvis"
            entries.append(MemoryEntry(f"conversation:{message.id}", "conversation", author, message.content))

        if len(entries) > self._MAX_ENTRIES:
            entries = entries[-self._MAX_ENTRIES:]
        with self._connection() as connection, connection:
            connection.execute("DELETE FROM memory_entries")
            connection.executemany(
                "INSERT INTO memory_entries(id, source, title, excerpt, searchable) VALUES (?, ?, ?, ?, ?)",
                [
                    (entry.id, entry.source, entry.title, entry.excerpt[: self._MAX_EXCERPT], (entry.title + "\n" + entry.excerpt).casefold()[: self._MAX_EXCERPT])
                    for entry in entries
                ],
            )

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
