from unittest.mock import patch

from jarvis_core import desktop_worker
from jarvis_core.desktop import DesktopError
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_desktop import DesktopCase


class TrashShell:
    """Synthetic worker with a fake Recycle Bin."""

    def __init__(self, items=3, size=2048):
        self.items, self.size, self.calls = items, size, []
        self.failure, self.leftover, self.broken = None, 0, False

    def __call__(self, value):
        self.calls.append(dict(value))
        if self.failure is not None:
            raise DesktopError(self.failure)
        if self.broken:
            return {"ok": True}
        if value["action"] == "trash_status":
            return {"ok": True, "items": self.items, "bytes": self.size}
        if value["action"] == "empty_trash":
            if (self.items, self.size) != (value["items"], value["bytes"]):
                raise DesktopError(False)
            before = {"items": self.items, "bytes": self.size}
            self.items = self.leftover
            return {"ok": True, "before": before, "after": {"items": self.leftover, "bytes": 0}}
        return {"ok": True}


class TrashCase(DesktopCase):
    def setUp(self):
        super().setUp()
        self.shell = TrashShell()
        self.desktop._worker = self.shell

    def empty(self, items=3, size=2048):
        return self.desktop(proposal("desktop", "empty_trash", {"items": items, "bytes": size}))


class TrashReceiptTests(TrashCase):
    def test_confirmed_only_when_the_bin_is_really_empty(self):
        receipt = self.empty()
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIs(receipt.evidence["state_verified"], True)
        self.assertEqual(receipt.evidence["items"], 3)
        self.shell.items, self.shell.leftover = 2, 1
        receipt = self.empty(2, 2048)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertEqual(receipt.evidence["remaining"], 1)

    def test_changed_contents_apply_nothing_and_unreadable_results_are_uncertain(self):
        receipt = self.empty(5, 2048)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual((self.shell.items, self.shell.size), (3, 2048))
        self.shell.broken = True
        self.assertEqual(self.empty().state, EffectState.UNCERTAIN)

    def test_interruption_is_uncertain_and_exact_parameters_are_required(self):
        self.shell.failure = True
        self.assertEqual(self.empty().state, EffectState.UNCERTAIN)
        self.shell.failure = None
        self.shell.calls.clear()
        for parameters in (
            {},
            {"items": 3},
            {"items": 0, "bytes": 0},
            {"items": -1, "bytes": 5},
            {"items": "3", "bytes": 5},
            {"items": True, "bytes": 5},
            {"items": 3, "bytes": 5, "all_drives": True},
        ):
            receipt = self.desktop(proposal("desktop", "empty_trash", parameters))
            self.assertEqual(receipt.state, EffectState.FAILED, parameters)
        self.assertEqual(self.shell.calls, [])

    def test_status_is_read_only_and_validated(self):
        self.assertEqual(self.desktop.trash(), (3, 2048))
        self.assertEqual(self.shell.calls, [{"action": "trash_status"}])
        self.shell.broken = True
        with self.assertRaises(ValueError):
            self.desktop.trash()
        self.shell.broken, self.shell.failure = False, False
        with self.assertRaises(ValueError):
            self.desktop.trash()


class TrashConversationTests(TrashCase):
    def test_review_shows_the_count_and_nothing_is_emptied_before_confirmation(self):
        for text in ("esvaziar a lixeira", "Jarvis, esvazie a lixeira.", "limpar lixeira"):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
        data = outcome["review"]["data"]
        self.assertEqual(outcome["review"]["action"], "empty_trash")
        self.assertEqual(data["items"], 3)
        self.assertEqual(data["size"], "2.0 KB")
        self.assertIn("não pode ser desfeito", data["effect"])
        self.assertEqual(self.shell.items, 3)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.shell.items, 0)
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(self.commands.prepare("desfazer")["routing"], "query")

    def test_contents_changing_between_review_and_confirmation_deletes_nothing(self):
        outcome = self.commands.prepare("esvaziar a lixeira")
        self.shell.items = 4  # something else was trashed in the meantime
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.shell.items, 4)

    def test_empty_bin_unreadable_bin_and_look_alikes_only_answer(self):
        self.shell.items = 0
        outcome = self.commands.prepare("esvaziar a lixeira")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("já está vazia", outcome["message"])
        self.shell.broken = True
        self.assertEqual(self.commands.prepare("esvaziar a lixeira")["routing"], "clarification")
        for text in ("como esvaziar a lixeira?", "esvaziar a lixeira de e-mails", "lixeira"):
            self.assertFalse(self.commands.recognizes(text), text)
        self.assertEqual(self.commands.prepare("não esvazie a lixeira")["routing"], "query")
        self.assertEqual(self.commands._pending, {})


class TrashWorkerTests(DesktopCase):
    def setUp(self):
        super().setUp()
        desktop_worker._STATE["applied"] = False

    def test_empties_only_the_contents_the_review_showed(self):
        state, calls = {"items": 2, "bytes": 10}, []

        def query():
            return dict(state)

        def empty():
            calls.append("empty")
            state.update(items=0, bytes=0)

        result = desktop_worker.empty_trash({"items": 2, "bytes": 10}, query=query, empty=empty)
        self.assertEqual(
            result,
            {"ok": True, "before": {"items": 2, "bytes": 10}, "after": {"items": 0, "bytes": 0}},
        )
        self.assertEqual(calls, ["empty"])
        self.assertIs(desktop_worker._STATE["applied"], True)

    def test_a_changed_bin_is_refused_before_anything_is_emptied(self):
        with self.assertRaises(ValueError):
            desktop_worker.empty_trash(
                {"items": 2, "bytes": 10},
                query=lambda: {"items": 3, "bytes": 12},
                empty=lambda: self.fail("must not empty"),
            )
        self.assertIs(desktop_worker._STATE["applied"], False)

    def test_operate_accepts_only_exact_trash_requests(self):
        seen = []
        with patch.object(desktop_worker.sys, "platform", "win32"), patch.object(
            desktop_worker, "empty_trash", side_effect=lambda expected: seen.append(expected) or {"ok": True}
        ), patch.object(desktop_worker, "_query_trash", return_value={"items": 1, "bytes": 2}):
            self.assertEqual(
                desktop_worker.operate({"action": "trash_status"}), {"ok": True, "items": 1, "bytes": 2}
            )
            self.assertEqual(
                desktop_worker.operate({"action": "empty_trash", "items": 1, "bytes": 2}), {"ok": True}
            )
            for value in (
                {"action": "empty_trash"},
                {"action": "empty_trash", "items": 0, "bytes": 0},
                {"action": "empty_trash", "items": "1", "bytes": 2},
                {"action": "empty_trash", "items": 1, "bytes": 2, "drive": "C"},
                {"action": "trash_status", "extra": 1},
            ):
                with self.assertRaises(ValueError, msg=value):
                    desktop_worker.operate(value)
        self.assertEqual(seen, [{"items": 1, "bytes": 2}])
