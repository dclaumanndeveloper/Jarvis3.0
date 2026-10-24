"""Persistência SQLite local, atômica e sem tokens de aprovação."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Iterator, Protocol

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal, Turn, TurnStatus


class StorageError(RuntimeError):
    """O estado local não pode ser lido ou gravado com segurança."""


class RuntimeStore(Protocol):
    def save_turn(self, turn: Turn) -> None: ...

    def get_turn(self, turn_id: str) -> Turn | None: ...

    def complete_turn(self, turn: Turn, receipt: ExecutionReceipt) -> None: ...

    def record_approval(self, approval_id: str, turn_id: str, proposal: ActionProposal) -> None: ...

    def consume_approval(self, approval_id: str) -> None: ...

    def invalidate_pending_approvals(self) -> None: ...


class InMemoryRuntimeStore:
    """Store de testes e CLI efêmera que preserva o mesmo contrato SQLite."""

    def __init__(self) -> None:
        self.turns: dict[str, Turn] = {}
        self.receipts: dict[str, list[ExecutionReceipt]] = {}
        self.approvals: dict[str, str] = {}

    def save_turn(self, turn: Turn) -> None:
        self.turns[turn.id] = turn

    def get_turn(self, turn_id: str) -> Turn | None:
        return self.turns.get(turn_id)

    def complete_turn(self, turn: Turn, receipt: ExecutionReceipt) -> None:
        self.turns[turn.id] = turn
        self.receipts.setdefault(turn.id, []).append(receipt)

    def record_approval(self, approval_id: str, turn_id: str, proposal: ActionProposal) -> None:
        self.approvals[approval_id] = "issued"

    def consume_approval(self, approval_id: str) -> None:
        self.approvals[approval_id] = "consumed"

    def invalidate_pending_approvals(self) -> None:
        for approval_id, state in self.approvals.items():
            if state == "issued":
                self.approvals[approval_id] = "invalidated"


@dataclass(frozen=True, slots=True)
class ApprovalAudit:
    id: str
    turn_id: str
    proposal_id: str
    state: str


class SQLiteRuntimeStore:
    """Pequeno journal local; cada mutação abre sua transação e fecha a conexão."""

    _SCHEMA_VERSION = 1

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        if not self.path.is_absolute():
            raise StorageError("O banco SQLite deve usar um caminho absoluto.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self.path)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            return connection
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise StorageError("Não foi possível abrir o banco local.") from exc

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Fecha o handle sempre; necessário para liberar arquivos no Windows."""
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        try:
            with self._connection() as connection, connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = FULL")
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise StorageError("Banco local corrompido; restaure um backup antes de continuar.")
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version > self._SCHEMA_VERSION:
                    raise StorageError("Banco criado por uma versão mais nova do Jarvis.")
                if version == 0:
                    connection.executescript(
                        """
                        CREATE TABLE turns (
                            id TEXT PRIMARY KEY,
                            text TEXT NOT NULL,
                            status TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        );
                        CREATE TABLE receipts (
                            id TEXT PRIMARY KEY,
                            turn_id TEXT NOT NULL REFERENCES turns(id),
                            state TEXT NOT NULL,
                            message TEXT NOT NULL,
                            evidence_json TEXT NOT NULL,
                            created_at TEXT NOT NULL
                        );
                        CREATE TABLE approval_audit (
                            id TEXT PRIMARY KEY,
                            turn_id TEXT NOT NULL REFERENCES turns(id),
                            proposal_id TEXT NOT NULL,
                            capability TEXT NOT NULL,
                            action TEXT NOT NULL,
                            state TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        );
                        PRAGMA user_version = 1;
                        """
                    )
        except sqlite3.Error as exc:
            raise StorageError("Falha ao inicializar o banco local.") from exc

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _evidence(receipt: ExecutionReceipt) -> str:
        try:
            return json.dumps(dict(receipt.evidence), ensure_ascii=False, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise StorageError("Evidência do recibo não pode ser persistida com segurança.") from exc

    def save_turn(self, turn: Turn) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                """INSERT INTO turns(id, text, status, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status, updated_at=excluded.updated_at""",
                (turn.id, turn.text, turn.status, self._now()),
            )

    def get_turn(self, turn_id: str) -> Turn | None:
        with self._connection() as connection:
            row = connection.execute("SELECT id, text, status FROM turns WHERE id = ?", (turn_id,)).fetchone()
        if row is None:
            return None
        try:
            return Turn(row["text"], TurnStatus(row["status"]), row["id"])
        except ValueError as exc:
            raise StorageError("Turno persistido possui estado inválido.") from exc

    def complete_turn(self, turn: Turn, receipt: ExecutionReceipt) -> None:
        evidence = self._evidence(receipt)
        with self._connection() as connection, connection:
            connection.execute(
                """INSERT INTO turns(id, text, status, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status, updated_at=excluded.updated_at""",
                (turn.id, turn.text, turn.status, self._now()),
            )
            connection.execute(
                "INSERT INTO receipts(id, turn_id, state, message, evidence_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (receipt.id, turn.id, receipt.state, receipt.message, evidence, self._now()),
            )

    def record_approval(self, approval_id: str, turn_id: str, proposal: ActionProposal) -> None:
        with self._connection() as connection, connection:
            connection.execute(
                """INSERT INTO approval_audit(id, turn_id, proposal_id, capability, action, state, updated_at)
                VALUES (?, ?, ?, ?, ?, 'issued', ?)""",
                (approval_id, turn_id, proposal.id, proposal.capability, proposal.action, self._now()),
            )

    def consume_approval(self, approval_id: str) -> None:
        with self._connection() as connection, connection:
            cursor = connection.execute(
                "UPDATE approval_audit SET state='consumed', updated_at=? WHERE id=? AND state='issued'",
                (self._now(), approval_id),
            )
            if cursor.rowcount != 1:
                raise StorageError("Auditoria de aprovação não pôde ser consumida.")

    def invalidate_pending_approvals(self) -> None:
        with self._connection() as connection, connection:
            connection.execute("UPDATE approval_audit SET state='invalidated', updated_at=? WHERE state='issued'", (self._now(),))

    def receipts_for_turn(self, turn_id: str) -> tuple[ExecutionReceipt, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, state, message, evidence_json FROM receipts WHERE turn_id = ? ORDER BY created_at, id", (turn_id,)
            ).fetchall()
        try:
            return tuple(
                ExecutionReceipt(EffectState(row["state"]), row["message"], json.loads(row["evidence_json"]), row["id"])
                for row in rows
            )
        except (ValueError, json.JSONDecodeError) as exc:
            raise StorageError("Recibo persistido inválido.") from exc

    def approval_audit(self, approval_id: str) -> ApprovalAudit | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT id, turn_id, proposal_id, state FROM approval_audit WHERE id = ?", (approval_id,)
            ).fetchone()
        return None if row is None else ApprovalAudit(row["id"], row["turn_id"], row["proposal_id"], row["state"])
