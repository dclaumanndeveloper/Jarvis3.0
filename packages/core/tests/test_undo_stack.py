"""Undo keeps up to five reversible actions, newest first, never skipping an irreversible one."""

from unittest.mock import patch

from jarvis_core.capabilities import CapabilityState, CapabilityStatus
from jarvis_core.receipts import EffectState
from test_undo import ZONE, UndoCase

NOTHING = "Não há ação recente"


class StackTests(UndoCase):
    def test_several_actions_are_undone_newest_first_one_reviewed_step_at_a_time(self):
        for text in ("anote primeira", "anote segunda", "anote terceira"):
            self.run_command(text)
        self.assertEqual(len(self.notes.list()), 3)
        for expected in ("terceira", "segunda", "primeira"):
            outcome = self.undo()
            self.assertEqual(outcome["routing"], "proposal")
            self.assertIn(expected, outcome["review"]["data"]["content"])
            self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.notes.list(), ())
        self.assertIn(NOTHING, self.undo()["message"])
        self.assertIsNone(self.commands._undo)
        self.assertEqual(self.commands._undo_below, [])

    def test_at_most_five_actions_are_kept_and_the_oldest_is_dropped(self):
        for index in range(7):
            self.run_command(f"anote item{index}")
        self.assertEqual(len(self.commands._undo_below), 4)
        undone = []
        while True:
            outcome = self.undo()
            if outcome["routing"] != "proposal":
                break
            undone.append(outcome["review"]["data"]["content"])
            self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(len(undone), 5)
        self.assertEqual(len(self.notes.list()), 2, "the two oldest fell off the list")
        self.assertEqual(len(self.notes.list()), 2, "the two oldest stay: they fell off the list")

    def test_an_irreversible_action_clears_the_whole_stack_and_is_never_skipped_over(self):
        self.run_command("anote antes")
        self.run_command("anote depois")
        self.endpoint.failure = True
        outcome = self.commands.prepare("silencie o som", ZONE)
        self.assertEqual(self.apply(outcome).state, EffectState.UNCERTAIN)
        self.assertIn(NOTHING, self.undo()["message"])
        self.assertEqual(self.commands._undo_below, [])
        self.assertEqual(len(self.notes.list()), 2)

    def test_entries_from_before_an_irreversible_action_never_resurface(self):
        self.run_command("anote antes")
        self.run_command("anote meio")
        self.endpoint.failure = True
        self.assertEqual(
            self.apply(self.commands.prepare("silencie o som", ZONE)).state, EffectState.UNCERTAIN
        )
        self.endpoint.failure = False
        self.run_command("anote depois")  # no undo() call in between: nothing may linger below
        self.assertEqual(self.commands._undo_below, [])
        self.assertEqual(self.apply(self.undo()).state, EffectState.CONFIRMED)
        self.assertIn(NOTHING, self.undo()["message"])
        self.assertEqual(len(self.notes.list()), 2, "the two older notes were never offered again")

    def test_a_command_that_fails_without_effect_keeps_every_entry(self):
        self.run_command("anote um")
        self.run_command("anote dois")
        outcome = self.commands.prepare("silencie o som", ZONE)
        self.registry.publish(CapabilityStatus("media", CapabilityState.DISABLED))
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(len(self.commands._undo_below), 1)
        self.assertIn("dois", self.undo()["review"]["data"]["content"])

    def test_each_entry_has_its_own_fifteen_minutes(self):
        self.run_command("anote velha")
        old = self.commands._undo["expires"]
        with patch("jarvis_core.conversation_commands.time.monotonic", return_value=old - 600):
            self.run_command("anote nova")
        new = self.commands._undo["expires"]
        self.assertGreater(new, old)
        with patch("jarvis_core.conversation_commands.time.monotonic", return_value=old + 1):
            outcome = self.undo()
            self.assertEqual(outcome["routing"], "proposal")
            self.assertIn("nova", outcome["review"]["data"]["content"])
            self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
            self.assertIn(NOTHING, self.undo()["message"], "the older one expired meanwhile")
        self.assertEqual(self.commands._undo_below, [])

    def test_an_expired_newest_entry_means_nothing_is_left_to_undo(self):
        self.run_command("anote a")
        self.run_command("anote b")
        with patch(
            "jarvis_core.conversation_commands.time.monotonic",
            return_value=self.commands._undo["expires"] + 1,
        ):
            self.assertIn(NOTHING, self.undo()["message"])
        self.assertIsNone(self.commands._undo)
        self.assertEqual(self.commands._undo_below, [])

    def test_a_project_switch_or_discard_all_clears_the_whole_stack(self):
        for text in ("anote x", "anote y", "anote z"):
            self.run_command(text)
        self.commands.discard_all()
        self.assertIsNone(self.commands._undo)
        self.assertEqual(self.commands._undo_below, [])
        self.assertIn(NOTHING, self.undo()["message"])

    def test_confirming_an_older_review_removes_that_entry_and_keeps_the_newer_one(self):
        self.run_command("anote antiga")
        stale = self.undo()
        self.run_command("anote recente")
        self.assertEqual(self.apply(stale).state, EffectState.CONFIRMED)
        remaining = self.notes.list()
        self.assertEqual(len(remaining), 1)
        self.assertIn("recente", self.notes.read(remaining[0]["id"]))
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "proposal")
        self.assertIn("recente", outcome["review"]["data"]["content"])
        self.assertEqual(self.commands._undo_below, [])

    def test_an_undo_with_an_uncertain_result_clears_the_stack_rather_than_guessing(self):
        self.run_command("anote base")
        self.run_command("silencie o som")
        outcome = self.undo()
        self.assertEqual(outcome["review"]["capability"], "media")
        self.endpoint.failure = True
        self.assertEqual(self.apply(outcome).state, EffectState.UNCERTAIN)
        self.assertIn(NOTHING, self.undo()["message"])
        self.assertEqual(self.commands._undo_below, [])
        self.assertEqual(len(self.notes.list()), 1, "the older note is not offered after a doubt")

    def test_an_undo_is_never_itself_undoable(self):
        self.run_command("anote só uma")
        self.assertEqual(self.apply(self.undo()).state, EffectState.CONFIRMED)
        self.assertIn(NOTHING, self.undo()["message"])
        self.assertEqual(self.notes.list(), ())


class ListingTests(UndoCase):
    def ask(self, text="o que posso desfazer"):
        return self.commands.prepare(text, ZONE)

    def test_the_listing_is_a_read_only_query_newest_first_with_the_time_left(self):
        self.run_command("anote primeira")
        self.run_command("crie uma tarefa para estudar Rust")
        outcome = self.ask()
        self.assertEqual(outcome["routing"], "query")
        message = outcome["message"]
        self.assertTrue(message.startswith("Consulta local, sem alterações:"))
        first, second = message.index("1. Excluir a tarefa"), message.index("2. Excluir a nota")
        self.assertLess(first, second)
        self.assertIn("min restantes", message)
        self.assertEqual(self.commands._pending, {}, "a listing creates no review")
        self.assertEqual(len(self.notes.list()), 1)
        self.assertEqual(len(self.tasks.list()), 1)

    def test_it_says_so_when_there_is_nothing_and_never_lists_expired_entries(self):
        self.assertIn(NOTHING, self.ask()["message"])
        self.run_command("anote efêmera")
        with patch(
            "jarvis_core.conversation_commands.time.monotonic",
            return_value=self.commands._undo["expires"] + 1,
        ):
            self.assertIn(NOTHING, self.ask()["message"])

    def test_recognition_is_exact_and_not_schedulable_in_a_plan(self):
        for text in (
            "o que posso desfazer",
            "O que dá para desfazer?",
            "Jarvis, o que da para desfazer",
            "lista de desfazer",
            "histórico de desfazer",
            "historico de desfazer.",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
        for text in (
            "o que posso desfazer no git?",
            "como desfazer",
            "lista de desfazer tudo",
            "o que posso fazer",
        ):
            self.assertFalse(self.commands.recognizes(text), text)
        outcome = self.commands.prepare("agende todo dia às 08:00 o que posso desfazer", ZONE)
        self.assertNotEqual(outcome["routing"], "proposal", "a listing is not a plannable command")
        self.assertEqual(self.commands._pending, {})
