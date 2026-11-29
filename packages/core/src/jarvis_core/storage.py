"""Persistência SQLite local, atômica e sem tokens de aprovação."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Iterator, Protocol

from .conversation import ConversationMessage, ConversationRole
from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal, Turn, TurnStatus


class StorageError(RuntimeError):
    """O estado local não pode ser lido ou gravado com segurança."""


class RuntimeStore(Protocol):
    def append_message(self, message: ConversationMessage) -> None: ...
    def invalidate_approval(self, approval_id: str) -> None: ...
    def save_turn(self, turn: Turn) -> None: ...

    def get_turn(self, turn_id: str) -> Turn | None: ...

    def complete_turn(self, turn: Turn, receipt: ExecutionReceipt) -> None: ...

    def complete_conversation(self, turn: Turn, messages: tuple[ConversationMessage, ...]) -> None: ...

    def recent_messages(self, limit: int = 100) -> tuple[ConversationMessage, ...]: ...

    def record_approval(self, approval_id: str, turn_id: str, proposal: ActionProposal) -> None: ...

    def consume_approval(self, approval_id: str) -> None: ...

    def invalidate_pending_approvals(self) -> None: ...
    def recent_activity(self, limit: int = 100) -> tuple["AuditEntry", ...]: ...
    def activity_rows(self, since: str, limit: int = 5000) -> tuple["ActivityRow", ...]: ...
    def execution_history(self, since: str, limit: int = 500) -> tuple["HistoryRow", ...]: ...


class InMemoryRuntimeStore:
    """Store de testes e CLI efêmera que preserva o mesmo contrato SQLite."""

    def __init__(self) -> None:
        self.turns: dict[str, Turn] = {}
        self.receipts: dict[str, list[ExecutionReceipt]] = {}
        self.approvals: dict[str, str] = {}
        self.messages: list[ConversationMessage] = []
        self.activity: list[AuditEntry] = []
        self.approval_rows: dict[str, dict[str, str]] = {}
        self.receipt_rows: list[tuple[str, ExecutionReceipt, str]] = []

    def save_turn(self, turn: Turn) -> None:
        self.turns[turn.id] = turn

    def get_turn(self, turn_id: str) -> Turn | None:
        return self.turns.get(turn_id)

    def complete_turn(self, turn: Turn, receipt: ExecutionReceipt) -> None:
        self.turns[turn.id] = turn
        self.receipts.setdefault(turn.id, []).append(receipt)
        moment = datetime.now(timezone.utc).isoformat()
        self.receipt_rows.append((turn.id, receipt, moment))
        self.activity.append(AuditEntry("receipt", receipt.state, receipt.message, moment))

    def complete_conversation(self, turn: Turn, messages: tuple[ConversationMessage, ...]) -> None:
        self.turns[turn.id] = turn
        self.messages.extend(messages)

    def append_message(self, message: ConversationMessage) -> None:
        self.messages.append(message)

    def invalidate_approval(self, approval_id: str) -> None:
        if self.approvals.get(approval_id) == "issued": self.approvals[approval_id] = "invalidated"

    def recent_messages(self, limit: int = 100) -> tuple[ConversationMessage, ...]:
        if not 1 <= limit <= 100:
            raise StorageError("Limite de mensagens inválido.")
        return tuple(self.messages[-limit:])

    def get_message(self, message_id: str) -> ConversationMessage | None:
        return next((item for item in self.messages if item.id == message_id), None)

    def record_approval(self, approval_id: str, turn_id: str, proposal: ActionProposal) -> None:
        self.approvals[approval_id] = "issued"
        self.approval_rows[approval_id] = {
            "turn_id": turn_id, "capability": proposal.capability, "action": proposal.action,
            "at": datetime.now(timezone.utc).isoformat(),
        }

    def consume_approval(self, approval_id: str) -> None:
        self.approvals[approval_id] = "consumed"

    def invalidate_pending_approvals(self) -> None:
        for approval_id, state in self.approvals.items():
            if state == "issued":
                self.approvals[approval_id] = "invalidated"

    def recent_activity(self, limit: int = 100) -> tuple["AuditEntry", ...]:
        if not 1 <= limit <= 100: raise StorageError("Limite de auditoria inválido.")
        return tuple(self.activity[-limit:])

    def activity_rows(self, since: str, limit: int = 5000) -> tuple["ActivityRow", ...]:
        if not 1 <= limit <= 5000: raise StorageError("Limite de atividade inválido.")
        rows = []
        for approval_id, row in self.approval_rows.items():
            if row["at"] < since:
                continue
            receipts = self.receipts.get(row["turn_id"], [])
            rows.append(ActivityRow(row["capability"], row["action"], self.approvals.get(approval_id, "issued"), receipts[-1].state if receipts else None, row["at"]))
        return tuple(sorted(rows, key=lambda item: item.occurred_at)[:limit])

    def execution_history(self, since: str, limit: int = 500) -> tuple["HistoryRow", ...]:
        if not 1 <= limit <= 500: raise StorageError("Limite de histórico inválido.")
        approvals = {row["turn_id"]: (approval_id, row) for approval_id, row in self.approval_rows.items()}
        rows = []
        for turn_id, receipt, moment in self.receipt_rows:
            if moment < since:
                continue
            found = approvals.get(turn_id)
            turn = self.turns.get(turn_id)
            rows.append(HistoryRow(
                receipt.id, moment, str(receipt.state), receipt.message, dict(receipt.evidence),
                found[1]["capability"] if found else None, found[1]["action"] if found else None,
                self.approvals.get(found[0], "issued") if found else None,
                turn.text if turn is not None and found is None else "",
            ))
        return tuple(sorted(rows, key=lambda item: (item.occurred_at, item.receipt_id), reverse=True)[:limit])


@dataclass(frozen=True, slots=True)
class HistoryRow:
    """One execution attempt (a receipt) and, when it had one, the approval it came from.

    ``summary`` is only filled for effects recorded without an approval (scheduled or background
    effects), whose turn text is written by the program; an approved turn's text can hold what the
    person typed and is never copied here.
    """
    receipt_id: str
    occurred_at: str
    state: str
    message: str
    evidence: dict
    capability: str | None
    action: str | None
    approval_state: str | None
    summary: str


@dataclass(frozen=True, slots=True)
class ApprovalAudit:
    id: str
    turn_id: str
    proposal_id: str
    state: str

@dataclass(frozen=True, slots=True)
class ActivityRow:
    """One approval's outcome, with no message text: only labels, states and a time."""
    capability: str
    action: str
    approval_state: str
    outcome: str | None
    occurred_at: str

@dataclass(frozen=True, slots=True)
class AuditEntry:
    kind: str
    state: str
    message: str
    occurred_at: str


class SQLiteRuntimeStore:
    """Pequeno journal local; cada mutação abre sua transação e fecha a conexão."""

    _SCHEMA_VERSION = 2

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
                        CREATE TABLE messages (
                            id TEXT PRIMARY KEY,
                            turn_id TEXT NOT NULL REFERENCES turns(id),
                            role TEXT NOT NULL,
                            content TEXT NOT NULL,
                            kind TEXT NOT NULL,
                            created_at TEXT NOT NULL
                        );
                        PRAGMA user_version = 2;
                        """
                    )
                elif version == 1:
                    connection.executescript(
                        """
                        CREATE TABLE messages (
                            id TEXT PRIMARY KEY,
                            turn_id TEXT NOT NULL REFERENCES turns(id),
                            role TEXT NOT NULL,
                            content TEXT NOT NULL,
                            kind TEXT NOT NULL,
                            created_at TEXT NOT NULL
                        );
                        PRAGMA user_version = 2;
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

    def complete_conversation(self, turn: Turn, messages: tuple[ConversationMessage, ...]) -> None:
        if turn.status is not TurnStatus.RESPONDED or len(messages) != 2 or any(message.turn_id != turn.id for message in messages):
            raise StorageError("Conclusão de conversa inválida.")
        with self._connection() as connection, connection:
            connection.execute(
                """INSERT INTO turns(id, text, status, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status, updated_at=excluded.updated_at""",
                (turn.id, turn.text, turn.status, self._now()),
            )
            connection.executemany(
                "INSERT INTO messages(id, turn_id, role, content, kind, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [(message.id, message.turn_id, message.role, message.content, message.kind, self._now()) for message in messages],
            )

    def recent_messages(self, limit: int = 100) -> tuple[ConversationMessage, ...]:
        if not 1 <= limit <= 100:
            raise StorageError("Limite de mensagens inválido.")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, turn_id, role, content, kind FROM messages ORDER BY created_at, rowid LIMIT ?", (limit,)
            ).fetchall()
        try:
            return tuple(ConversationMessage(row["turn_id"], ConversationRole(row["role"]), row["content"], row["kind"], row["id"]) for row in rows)
        except ValueError as exc:
            raise StorageError("Mensagem persistida inválida.") from exc

    def get_message(self, message_id: str) -> ConversationMessage | None:
        if not isinstance(message_id, str) or not message_id:
            return None
        with self._connection() as connection:
            row = connection.execute(
                "SELECT id, turn_id, role, content, kind FROM messages WHERE id = ?",
                (message_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return ConversationMessage(
                row["turn_id"], ConversationRole(row["role"]), row["content"], row["kind"], row["id"]
            )
        except ValueError as exc:
            raise StorageError("Mensagem persistida inválida.") from exc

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

    def invalidate_approval(self, approval_id: str) -> None:
        with self._connection() as connection, connection:
            connection.execute("UPDATE approval_audit SET state='invalidated', updated_at=? WHERE id=? AND state='issued'", (self._now(), approval_id))

    def append_message(self, message: ConversationMessage) -> None:
        with self._connection() as connection, connection:
            connection.execute("INSERT INTO messages(id, turn_id, role, content, kind, created_at) VALUES (?, ?, ?, ?, ?, ?)", (message.id, message.turn_id, message.role, message.content, message.kind, self._now()))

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

    def activity_rows(self, since: str, limit: int = 5000) -> tuple[ActivityRow, ...]:
        if not 1 <= limit <= 5000: raise StorageError("Limite de atividade inválido.")
        with self._connection() as connection:
            rows = connection.execute("""
                SELECT a.capability, a.action, a.state AS approval_state, a.updated_at AS occurred_at,
                    (SELECT r.state FROM receipts r WHERE r.turn_id = a.turn_id ORDER BY r.created_at DESC, r.id DESC LIMIT 1) AS outcome
                FROM approval_audit a WHERE a.updated_at >= ? ORDER BY a.updated_at, a.id LIMIT ?
            """, (since, limit)).fetchall()
        return tuple(ActivityRow(row["capability"], row["action"], row["approval_state"], row["outcome"], row["occurred_at"]) for row in rows)

    def execution_history(self, since: str, limit: int = 500) -> tuple[HistoryRow, ...]:
        if not 1 <= limit <= 500: raise StorageError("Limite de histórico inválido.")
        with self._connection() as connection:
            rows = connection.execute("""
                SELECT r.id, r.state, r.message, r.evidence_json, r.created_at,
                    a.capability, a.action, a.state AS approval_state,
                    CASE WHEN a.id IS NULL THEN t.text ELSE '' END AS summary
                FROM receipts r
                JOIN turns t ON t.id = r.turn_id
                LEFT JOIN approval_audit a ON a.turn_id = r.turn_id
                WHERE r.created_at >= ? ORDER BY r.created_at DESC, r.id DESC LIMIT ?
            """, (since, limit)).fetchall()
        result = []
        for row in rows:
            try:
                evidence = json.loads(row["evidence_json"])
            except json.JSONDecodeError:
                evidence = {}
            result.append(HistoryRow(
                row["id"], row["created_at"], row["state"], row["message"], evidence if isinstance(evidence, dict) else {},
                row["capability"], row["action"], row["approval_state"], row["summary"] or "",
            ))
        return tuple(result)

    def recent_activity(self, limit: int = 100) -> tuple[AuditEntry, ...]:
        if not 1 <= limit <= 100: raise StorageError("Limite de auditoria inválido.")
        with self._connection() as connection:
            rows = connection.execute("""
                SELECT 'receipt' AS kind, state, message, created_at AS occurred_at FROM receipts
                UNION ALL
                SELECT 'approval' AS kind, state, capability || ':' || action AS message, updated_at AS occurred_at FROM approval_audit
                ORDER BY occurred_at DESC LIMIT ?
            """, (limit,)).fetchall()
        return tuple(AuditEntry(row["kind"], row["state"], row["message"], row["occurred_at"]) for row in rows)
