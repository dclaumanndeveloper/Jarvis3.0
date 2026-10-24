"""Núcleo portátil do Jarvis 3.0."""

from .capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from .backups import BackupError, LocalBackupService
from .conversation import ConversationMessage, ConversationRole, DeterministicResponder, LocalAIResponder
from .ollama import OllamaClient, OllamaError
from .memory import LocalMemoryIndex, MemoryEntry, MemoryError
from .projects import Project, ProjectCatalog, ProjectError
from .approvals import ApprovalError, ApprovalStore, AuthorizedAction
from .receipts import EffectState, ExecutionReceipt
from .runtime import ApprovalRequest, ConversationResult, CoreRuntime, RuntimeError
from .local_api import LocalApiError, LocalApiServer
from .notes import LocalNoteExecutor
from .settings import Settings, SettingsError
from .storage import ApprovalAudit, InMemoryRuntimeStore, SQLiteRuntimeStore, StorageError
from .tasks import LocalTaskExecutor
from .routines import LocalRoutineExecutor
from .turns import ActionProposal, Turn, TurnStatus

__all__ = [
    "CapabilityRegistry",
    "CapabilityState",
    "CapabilityStatus",
    "BackupError",
    "LocalBackupService",
    "ConversationMessage",
    "ConversationResult",
    "ConversationRole",
    "DeterministicResponder",
    "LocalAIResponder",
    "ApprovalError",
    "ApprovalStore",
    "ActionProposal",
    "ApprovalAudit",
    "ApprovalRequest",
    "AuthorizedAction",
    "EffectState",
    "ExecutionReceipt",
    "InMemoryRuntimeStore",
    "LocalApiError",
    "LocalApiServer",
    "LocalNoteExecutor",
    "LocalTaskExecutor",
    "OllamaClient",
    "OllamaError",
    "LocalMemoryIndex",
    "MemoryEntry",
    "MemoryError",
    "Project",
    "ProjectCatalog",
    "ProjectError",
    "LocalRoutineExecutor",
    "CoreRuntime",
    "RuntimeError",
    "Settings",
    "SettingsError",
    "SQLiteRuntimeStore",
    "StorageError",
    "Turn",
    "TurnStatus",
]
