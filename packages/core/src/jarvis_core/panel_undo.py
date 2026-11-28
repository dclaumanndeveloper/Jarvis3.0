"""Undo for confirmed actions of the Agenda, Rotinas, Memória and Reuniões panels (phase 15).

Each panel confirmation joins the same RAM undo list as the Conversa commands. Undoing is never
done here: ``desfazer`` in Conversa turns the newest entry into a new reviewed proposal, which is
confirmed on the card like any other. Only actions with a faithful inverse are recorded; any other
confirmed change in these panels clears the list, so an older entry is never offered across a
change the Jarvis does not know how to reverse.
"""

from __future__ import annotations

from copy import deepcopy

from .receipts import EffectState, ExecutionReceipt

# (capability, action) pairs of the new panels that have an inverse.
PANEL_UNDOABLE = frozenset(
    {
        ("agenda", "apply"),
        ("routines", "create"),
        ("routines", "delete"),
        ("meetings", "save"),
        ("meetings", "relabel"),
    }
)
# Panels whose other confirmed changes clear the list.
PANEL_CLEARING = frozenset({"agenda", "routines", "meetings"})
_AGENDA_RESTORABLE = {"cancel", "reschedule", "postpone", "next"}


def _fingerprint(value):
    from .conversation_commands import fingerprint

    return fingerprint(value)


class MemoryInclusion:
    """Executor of the reviewed undo of a panel exclusion: put one entry back in the index."""

    def __init__(self, memory):
        self.memory = memory

    def __call__(self, proposal):
        entry_id = proposal.parameters.get("entry_id")
        if proposal.capability != "memory_exclusions" or proposal.action != "include":
            return ExecutionReceipt(
                EffectState.FAILED, "Proposta inválida.", {"execution_skipped": True}
            )
        if not isinstance(entry_id, str) or entry_id not in self.memory.excluded():
            return ExecutionReceipt(
                EffectState.FAILED,
                "O item já voltou ao índice ou não existe mais; nada foi alterado.",
                {"execution_skipped": True},
            )
        if not self.memory.include(entry_id):
            return ExecutionReceipt(
                EffectState.FAILED, "Item não encontrado.", {"execution_skipped": True}
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Item será incluído de novo na próxima atualização do índice.",
            {"state_verified": True},
        )


class PanelUndoMixin:
    """Mixed into ``ConversationCommands``; needs ``_seal``, ``_record_undo`` and ``agenda``."""

    def _panel_init(self, panel_routines=None, memory=None, meetings=None):
        self.panel_routines = panel_routines
        self.memory_index = memory
        self.meetings = meetings
        self.memory_inclusion = MemoryInclusion(memory) if memory is not None else None

    # --- what the panel action is about to change, read just before it runs (RAM only) ---

    def panel_snapshot(self, proposal):
        capability, parameters = proposal.capability, proposal.parameters
        try:
            if capability == "agenda" and self.agenda is not None:
                return self.agenda.undo_snapshot(parameters)
            if capability == "routines" and self.panel_routines is not None:
                if proposal.action == "delete":
                    return self.panel_routines.get(parameters.get("routine_id"))
            if capability == "meetings" and self.meetings is not None:
                if proposal.action == "relabel":
                    item = self.meetings.get(parameters.get("meeting_id"))
                    return {"speaker_labels": dict(item.get("speaker_labels") or {})}
        except (ValueError, OSError, TypeError, KeyError):
            return None
        return None

    def record_panel_change(self, proposal, receipt, snapshot=None):
        """Agenda, Rotinas and Reuniões confirmations join the undo list, or clear it."""
        if proposal.capability not in PANEL_CLEARING or not isinstance(receipt, ExecutionReceipt):
            return
        if (proposal.capability, proposal.action) not in PANEL_UNDOABLE:
            if receipt.evidence.get("execution_skipped") is not True:
                self._undo_clear()
            return
        value = {
            "capability": proposal.capability,
            "action": proposal.action,
            "parameters": dict(proposal.parameters),
            "display": {},
            "panel": {"snapshot": deepcopy(snapshot)},
        }
        previous, self._undo = self._undo, None
        self._record_undo(value, receipt, proposal.id, previous, origin="panel")

    def record_memory_exclusion(self, entry_id):
        """A confirmed exclusion in the Memória panel: undoing puts the entry back in the index."""
        if self.memory_index is None or not isinstance(entry_id, str):
            return
        value = {
            "capability": "memory_exclusions",
            "action": "exclude",
            "parameters": {"entry_id": entry_id},
            "display": {},
            "panel": {"snapshot": None},
        }
        receipt = ExecutionReceipt(
            EffectState.CONFIRMED, "Item excluído.", {"state_verified": True}
        )
        previous, self._undo = self._undo, None
        self._record_undo(value, receipt, None, previous, origin="panel")

    # --- inverse of one confirmed panel action ---

    def _panel_inverse(self, value, receipt, proposal_id):
        capability, action = value["capability"], value["action"]
        snapshot = value["panel"]["snapshot"]
        evidence = receipt.evidence
        if capability == "agenda":
            return self._agenda_inverse(snapshot, proposal_id)
        if capability == "routines" and action == "create":
            routine = self.panel_routines.get(evidence.get("routine_id"))
            if routine is None:
                return None
            return {
                "kind": "panel_routine",
                "id": routine["id"],
                "expected": _fingerprint(routine),
                "label": "excluir a rotina que você acabou de criar",
            }
        if capability == "routines" and action == "delete":
            if not isinstance(snapshot, dict):
                return None
            return {
                "kind": "panel_routine_restore",
                "fields": {"title": snapshot["title"], "frequency": snapshot["frequency"]},
                "label": "recriar a rotina que você acabou de excluir (com um novo identificador)",
            }
        if capability == "memory_exclusions":
            entry_id = value["parameters"]["entry_id"]
            if entry_id not in self.memory_index.excluded():
                return None
            return {
                "kind": "memory_include",
                "id": entry_id,
                "label": "devolver ao índice de memória o item que você acabou de excluir",
            }
        if capability == "meetings":
            meeting_id = evidence.get("meeting_id")
            item = self.meetings.get(meeting_id)
            if action == "save":
                return {
                    "kind": "meeting_remove",
                    "id": meeting_id,
                    "expected": _fingerprint(item),
                    "label": "excluir a reunião que você acabou de salvar",
                }
            if action == "relabel" and isinstance(snapshot, dict):
                return {
                    "kind": "meeting_relabel",
                    "id": meeting_id,
                    "labels": snapshot["speaker_labels"],
                    "expected": _fingerprint(item),
                    "label": "voltar aos rótulos de locutores anteriores da reunião",
                }
        return None

    def _agenda_inverse(self, snapshot, proposal_id):
        if not isinstance(snapshot, dict):
            return None
        action = snapshot.get("action")
        if action == "create":
            return {
                "kind": "agenda",
                "id": proposal_id,
                "label": "cancelar o compromisso que você acabou de criar",
            }
        before = snapshot.get("before")
        if action not in _AGENDA_RESTORABLE or not isinstance(before, dict):
            return None
        if before.get("status") not in {"scheduled", "cancelled"}:
            return None
        current = self.agenda.read()["items"].get(snapshot.get("id"))
        if current is None:
            return None
        if before["status"] == "cancelled":
            label = "cancelar de novo o compromisso que você acabou de reagendar"
        elif action == "cancel":
            label = "reativar o compromisso que você acabou de cancelar, na data anterior"
        else:
            label = "voltar o compromisso para a data anterior"
        return {
            "kind": "agenda_restore",
            "id": current["id"],
            "spec": deepcopy(before["spec"]),
            "cancel": before["status"] == "cancelled",
            "expected": _fingerprint(current),
            "label": label,
        }

    # --- the reviewed undo proposal ---

    def _panel_undo_review(self, entry, label, marker, zone):
        kind = entry["kind"]
        if kind == "agenda_restore":
            agenda = self._require("agenda")
            current = agenda.read()["items"].get(entry["id"])
            if current is None or _fingerprint(current) != entry["expected"]:
                raise ValueError("O compromisso mudou desde a alteração; nada foi desfeito.")
            parameters = {"id": current["id"], "revision": current["revision"]}
            if entry["cancel"]:
                review = agenda.prepare("cancel", parameters)
            else:
                review = agenda.prepare("reschedule", {**parameters, "spec": entry["spec"]})
            return self._seal(
                "agenda",
                "apply",
                {"draft_id": review["draft_id"], "draft_hash": review["draft_hash"]},
                {
                    "operation": review["action"],
                    "item": review["item"],
                    "due_iso": review["due_iso"],
                    "time_zone": review["item"]["spec"]["zone"],
                    "undo": label,
                },
                extra=marker,
            )
        if kind == "panel_routine":
            service = self._require("routines")
            routine = service.get(entry["id"])
            if routine is None or _fingerprint(routine) != entry["expected"]:
                raise ValueError("A rotina mudou ou já foi removida; nada foi desfeito.")
            return self._seal(
                "routines",
                "delete",
                {"routine_id": routine["id"]},
                {**routine, "undo": label},
                extra=marker,
            )
        if kind == "panel_routine_restore":
            self._require("routines")
            fields = dict(entry["fields"])
            return self._seal("routines", "create", fields, {**fields, "undo": label}, extra=marker)
        if kind == "memory_include":
            self._require("memory_exclusions")
            return self._seal(
                "memory_exclusions",
                "include",
                {"entry_id": entry["id"]},
                {"entry_id": entry["id"], "undo": label},
                extra=marker,
            )
        if kind in {"meeting_remove", "meeting_relabel"}:
            service = self._require("meetings")
            try:
                item = service.get(entry["id"])
            except (OSError, ValueError):
                item = None
            if item is None or _fingerprint(item) != entry["expected"]:
                raise ValueError("A reunião mudou ou já foi removida; nada foi desfeito.")
            if kind == "meeting_remove":
                return self._seal(
                    "meetings",
                    "remove",
                    {"meeting_id": item["id"], "meeting_digest": entry["expected"]},
                    {"title": item["title"], "undo": label},
                    extra=marker,
                )
            digest = service.transcript_digest(item["transcript"], item.get("speaker_labels") or {})
            return self._seal(
                "meetings",
                "relabel",
                {
                    "action": "relabel",
                    "meeting_id": item["id"],
                    "speaker_labels": dict(entry["labels"]),
                    "transcript_digest": digest,
                },
                {"title": item["title"], "speaker_labels": dict(entry["labels"]), "undo": label},
                extra=marker,
            )
        return None
