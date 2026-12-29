"""Phase 8: command routines (written or recorded), step-by-step runs and suggest-only rules."""

import json
import os
from unittest.mock import patch

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityState, CapabilityStatus
from jarvis_core.command_routines import FILE_NAME, CommandRoutines, fingerprint
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.turns import ActionProposal
from test_undo import ZONE, UndoCase

CLOCK = "jarvis_core.command_routines.time.monotonic"
TWO_STEPS = ["minhas tarefas", "minhas notas"]


class RoutineCase(UndoCase):
    def setUp(self):
        super().setUp()
        self.registry.publish(CapabilityStatus("command_routines", CapabilityState.READY))
        self.book = CommandRoutines(self.root)
        self.commands._routine_init(self.book, None)

    def ask(self, text):
        return self.commands.prepare(text, ZONE)

    def say(self, text):
        return self.ask(text)["message"]

    def save(self, text):
        outcome = self.ask(text)
        self.assertEqual(outcome["routing"], "proposal", outcome)
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        return receipt

    @staticmethod
    def kind(outcome):
        return outcome["review"]["capability"], outcome["review"]["action"]


class StorageTests(RoutineCase):
    def call(self, action, **parameters):
        return self.book(ActionProposal("command_routines", action, parameters, "Rotina."))

    def test_executor_saves_validates_and_deletes_only_an_unchanged_definition(self):
        self.assertEqual(
            self.call("save_routine", name="manhã", steps=TWO_STEPS).state, EffectState.CONFIRMED
        )
        routine = self.book.find_routine("MANHÃ")
        self.assertEqual(routine["steps"], TWO_STEPS)
        for name, steps in (
            ("manhã", TWO_STEPS),  # duplicate name
            ("x", ["minhas tarefas"]),
            ("x", ["minhas tarefas"] * 9),
            ("nome: com dois pontos", TWO_STEPS),
            ("", TWO_STEPS),
            ("y", ["minhas tarefas", "faça um café"]),  # not a recognised command
            ("z", ["minhas tarefas", "desfazer"]),
            ("w", ["minhas tarefas", "x" * 151]),
        ):
            with self.subTest(name=name, steps=steps):
                result = self.call("save_routine", name=name, steps=steps)
                self.assertEqual(result.state, EffectState.FAILED)
                self.assertTrue(result.evidence["execution_skipped"])
        stale = self.call("delete_routine", routine_id=routine["id"], expected="0" * 64)
        self.assertEqual(stale.state, EffectState.FAILED)
        deleted = self.call(
            "delete_routine", routine_id=routine["id"], expected=fingerprint(routine)
        )
        self.assertEqual(deleted.state, EffectState.CONFIRMED)
        self.assertEqual(self.book.routines(), [])

    def test_limits_on_routines_and_rules(self):
        for index in range(20):
            receipt = self.call("save_routine", name=f"r{index}", steps=TWO_STEPS)
            self.assertEqual(receipt.state, EffectState.CONFIRMED)
        extra = self.call("save_routine", name="extra", steps=TWO_STEPS)
        self.assertEqual(extra.state, EffectState.FAILED)
        rule = {"event": "reminder", "keyword": "", "command": "minhas tarefas"}
        self.assertEqual(self.call("save_rule", **rule).state, EffectState.CONFIRMED)
        self.assertEqual(self.call("save_rule", **rule).state, EffectState.FAILED, "duplicate")
        unknown = self.call("save_rule", **{**rule, "event": "email"})
        self.assertEqual(unknown.state, EffectState.FAILED)

    def test_invalid_file_fails_closed_without_hiding_the_inbox(self):
        broken = {"version": 2, "routines": [], "rules": []}
        (self.root / FILE_NAME).write_text(json.dumps(broken), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.book.routines()
        due = [{"id": "a", "kind": "task", "title": "x", "body": ""}]
        self.assertEqual(self.book.rule_suggestions(due), [])
        self.assertEqual(self.ask("minhas rotinas de comandos")["routing"], "clarification")
        hub = ProductivityHub(self.root, self.tasks, rules=self.book.rule_suggestions)
        self.assertEqual(hub.snapshot()["items"], [])

    def test_symlinked_file_is_refused(self):
        target = self.root / "outside.json"
        target.write_text(json.dumps({"version": 1, "routines": [], "rules": []}), "utf-8")
        try:
            os.symlink(target, self.root / FILE_NAME)
        except OSError:
            self.skipTest("links simbólicos indisponíveis")
        with self.assertRaises(ValueError):
            self.book.read()

    def test_backup_carries_the_routines_file(self):
        self.call("save_routine", name="manhã", steps=TWO_STEPS)
        backups = LocalBackupService(self.root)
        archive = backups.create(self.root / "backups" / "copia.zip")
        self.assertIn(FILE_NAME, backups.preview(archive)["files"])
        (self.root / FILE_NAME).unlink()
        backups.restore(archive)
        self.assertEqual(self.book.find_routine("manhã")["steps"], TWO_STEPS)


class WrittenRoutineTests(RoutineCase):
    def test_writing_a_routine_is_a_reviewed_proposal(self):
        outcome = self.ask("crie a rotina manhã: minhas tarefas; anote revisar o dia")
        self.assertEqual(outcome["routing"], "proposal")
        self.assertEqual(self.kind(outcome), ("command_routines", "save_routine"))
        steps = outcome["review"]["data"]["steps"]
        self.assertEqual(steps, ["minhas tarefas", "anote revisar o dia"])
        self.assertFalse((self.root / FILE_NAME).exists(), "a review saves nothing")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        listing = self.say("minhas rotinas de comandos")
        self.assertIn("manhã: minhas tarefas; anote revisar o dia", listing)
        self.assertEqual(self.notes.list(), (), "saving a routine runs none of its steps")

    def test_invalid_steps_are_refused_before_any_review(self):
        for text in (
            "crie a rotina a: minhas tarefas",
            "crie a rotina b: minhas tarefas; desfazer",
            "crie a rotina c: minhas tarefas; agende todo dia às 08:00 minhas notas",
            "crie a rotina d: minhas tarefas; rodar rotina manhã",
            "crie a rotina e: minhas tarefas; faça um café",
            "crie a rotina f: minhas tarefas; sim",
            "crie a rotina g: minhas tarefas; quando chegar lembrete sugira minhas notas",
            "crie a rotina h: " + "; ".join(["minhas notas"] * 9),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.ask(text)["routing"], "clarification")
        self.assertEqual(self.commands._pending, {})

    def test_saved_routine_can_be_undone_only_while_unchanged(self):
        self.save("crie a rotina manhã: minhas tarefas; minhas notas")
        outcome = self.undo()
        self.assertEqual(self.kind(outcome), ("command_routines", "delete_routine"))
        self.assertEqual(self.book.routines()[0]["name"], "manhã", "the review deletes nothing")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.book.routines(), [])

    def test_deleting_a_routine_is_reviewed(self):
        self.save("crie a rotina manhã: minhas tarefas; minhas notas")
        outcome = self.ask("exclua a rotina manhã")
        self.assertEqual(outcome["review"]["action"], "delete_routine")
        self.assertEqual(len(self.book.routines()), 1)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.book.routines(), [])
        self.assertEqual(self.ask("exclua a rotina manhã")["routing"], "clarification")


class RunTests(RoutineCase):
    def setUp(self):
        super().setUp()
        self.save(
            "crie a rotina manhã: minhas tarefas; anote revisar o dia; "
            "crie uma tarefa para planejar"
        )

    def test_approving_the_visible_plan_marks_the_run(self):
        self.ask("rodar rotina manhã")
        approved = self.ask("aprovar plano da rotina")
        self.assertEqual(approved["routing"], "approved_plan")
        self.assertTrue(self.commands.current_run()["approved"])
        self.commands.stop_run()

    def test_running_shows_the_plan_and_prepares_one_step_only_when_asked(self):
        plan = self.ask("rodar rotina manhã")
        self.assertEqual(plan["routing"], "query")
        self.assertIn("1. minhas tarefas", plan["message"])
        self.assertIn("3. crie uma tarefa para planejar", plan["message"])
        self.assertEqual(self.commands._pending, {})
        first = self.ask("próximo passo")
        self.assertEqual(first["routing"], "query")
        self.assertIn("Passo 1 de 3", first["message"])
        second = self.ask("próximo passo")
        self.assertEqual(second["routing"], "proposal")
        self.assertIn("Passo 2 de 3", second["message"])
        self.assertEqual(self.kind(second), ("notes", "create"))
        self.assertEqual(self.notes.list(), (), "a prepared step runs nothing")
        self.assertEqual(self.apply(second).state, EffectState.CONFIRMED)
        self.assertIn("Era o último passo", self.say("próximo passo"))
        self.assertEqual(self.tasks.list(), ())
        self.assertIn("Nenhuma rotina em andamento", self.say("próximo passo"))

    def test_discarding_a_step_does_not_run_it_and_stop_ends_the_run(self):
        self.ask("rodar rotina manhã")
        self.ask("próximo passo")
        self.ask("próximo passo")  # prepared, never confirmed
        self.assertIn("interrompida", self.say("parar rotina"))
        self.assertIn("Nenhuma rotina", self.say("próximo passo"))
        self.assertEqual(self.notes.list(), ())

    def test_a_step_that_cannot_be_prepared_is_reported_and_the_run_waits(self):
        self.save("crie a rotina limpeza: conclua tarefa inexistente; minhas notas")
        self.ask("rodar rotina limpeza")
        failed = self.ask("próximo passo")
        self.assertEqual(failed["routing"], "query")
        self.assertIn("não preparado", failed["message"])
        self.assertIn("Passo 2 de 2", self.say("próximo passo"))

    def test_runs_expire_and_reset_with_the_project(self):
        self.ask("rodar rotina manhã")
        with patch(CLOCK, return_value=self.commands._run["expires"] + 1):
            self.assertIn("Nenhuma rotina", self.say("próximo passo"))
        self.ask("rodar rotina manhã")
        self.commands.discard_all()
        self.assertIsNone(self.commands._run)
        self.assertEqual(self.ask("rodar rotina inexistente")["routing"], "clarification")

    def test_a_scheduled_plan_may_name_a_routine_but_not_a_step(self):
        outcome = self.ask("agende todo dia às 08:00 rodar rotina manhã")
        self.assertEqual(outcome["routing"], "proposal", outcome)
        self.assertEqual(outcome["review"]["capability"], "agenda")
        for text in (
            "agende todo dia às 08:00 próximo passo",
            "agende todo dia às 08:00 gravar rotina nova",
            "agende todo dia às 08:00 minhas regras",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.ask(text)["routing"], "clarification")


class RecordingTests(RoutineCase):
    def test_recording_keeps_the_commands_sent_and_saving_is_reviewed(self):
        self.assertEqual(self.ask("gravar rotina noite")["routing"], "query")
        self.assertIn("passo 1", self.say("minhas notas"))
        created = self.ask("anote fechar o dia")
        self.assertIn("passo 2", created["message"])
        self.assertEqual(created["routing"], "proposal", "the command still goes through review")
        refused = self.say("agende todo dia às 08:00 minhas notas")
        self.assertIn("não entra na gravação", refused)
        self.ask("faça um café")  # not a command: never recorded
        self.ask("desfazer")
        outcome = self.ask("parar gravação")
        self.assertEqual(outcome["review"]["data"]["steps"], ["minhas notas", "anote fechar o dia"])
        self.assertFalse((self.root / FILE_NAME).exists())
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        saved = self.book.find_routine("noite")["steps"]
        self.assertEqual(saved, ["minhas notas", "anote fechar o dia"])
        self.assertIsNone(self.commands._recording)

    def test_short_cancelled_or_expired_recordings_save_nothing(self):
        self.ask("gravar rotina curta")
        self.ask("minhas notas")
        self.assertIn("menos de 2", self.say("parar gravação"))
        self.ask("gravar rotina descartada")
        self.ask("minhas notas")
        self.assertIn("descartada", self.say("cancelar gravação"))
        self.ask("gravar rotina velha")
        with patch(CLOCK, return_value=self.commands._recording["expires"] + 1):
            self.assertIn("expirou", self.say("minhas notas"))
        self.assertIn("Nenhuma gravação", self.say("parar gravação"))
        self.assertFalse((self.root / FILE_NAME).exists())

    def test_recording_stops_at_eight_steps_and_refuses_a_taken_name(self):
        self.ask("gravar rotina longa")
        for _ in range(8):
            self.ask("minhas notas")
        self.assertIn("já tem 8", self.say("minhas tarefas"))
        self.assertEqual(len(self.ask("parar gravação")["review"]["data"]["steps"]), 8)
        self.save("crie a rotina existente: minhas notas; minhas tarefas")
        self.assertEqual(self.ask("gravar rotina existente")["routing"], "clarification")


class RuleTests(RoutineCase):
    def hub(self, **kwargs):
        return ProductivityHub(self.root, self.tasks, rules=self.book.rule_suggestions, **kwargs)

    def inbox(self, title, body=""):
        proposal = ActionProposal("productivity", "inbox_add", {"title": title, "body": body}, "I.")
        self.assertEqual(self.hub()(proposal).state, EffectState.CONFIRMED)

    def suggestions(self, hub=None):
        items = (hub or self.hub()).snapshot()["items"]
        return [item for item in items if item["kind"] == "rule_suggestion"]

    def resolve(self, identifier):
        proposal = ActionProposal("productivity", "inbox_resolve", {"item_id": identifier}, "R.")
        self.assertEqual(self.hub()(proposal).state, EffectState.CONFIRMED)

    def test_a_rule_only_adds_a_text_suggestion_next_to_a_matching_item(self):
        outcome = self.ask('quando chegar lembrete com "água" sugira minhas tarefas')
        self.assertEqual(outcome["review"]["action"], "save_rule")
        self.assertEqual(outcome["review"]["data"]["event"], "lembrete")
        self.assertEqual(self.book.rules(), [], "a review creates no rule")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.inbox("Lembrete: beber água", "beber água")
        self.inbox("Lembrete: alongar", "alongar")
        self.inbox("Comprar água", "item manual que não é lembrete")
        suggestions = self.suggestions()
        self.assertEqual(len(suggestions), 1)
        self.assertIn("minhas tarefas", suggestions[0]["body"])
        self.assertIn("Nada foi executado", suggestions[0]["body"])
        self.assertEqual(self.notes.list(), ())
        self.assertEqual(self.tasks.list(), ())

    def test_suggestions_can_be_resolved_and_disappear_with_their_source(self):
        self.save("quando houver prazo de tarefa sugira minhas tarefas")
        fields = {"title": "entregar", "due_date": "2000-01-01"}
        task = self.tasks(ActionProposal("tasks", "create", fields, "Tarefa."))
        self.assertEqual(task.state, EffectState.CONFIRMED)
        self.resolve(self.suggestions()[0]["id"])
        self.assertFalse(self.suggestions()[0]["visible"])
        source = next(item for item in self.hub().snapshot()["items"] if item["kind"] == "task")
        self.resolve(source["id"])
        self.assertEqual(self.suggestions(), [])

    def test_rule_grammar_listing_deletion_and_undo(self):
        receipt = self.save("quando aparecer alerta de página sugira minhas notas")
        listing = self.say("minhas regras")
        self.assertIn("alerta de página", listing)
        self.assertIn(receipt.evidence["rule_id"][:8], listing)
        undo = self.undo()
        self.assertEqual(undo["review"]["action"], "delete_rule")
        self.assertEqual(self.apply(undo).state, EffectState.CONFIRMED)
        receipt = self.save("quando vencer tarefa vencida sugira minhas tarefas")
        delete = self.ask("exclua regra " + receipt.evidence["rule_id"][:8])
        self.assertEqual(delete["review"]["action"], "delete_rule")
        self.assertEqual(self.apply(delete).state, EffectState.CONFIRMED)
        self.assertEqual(self.book.rules(), [])
        for text in (
            "quando chegar lembrete sugira desfazer",
            "quando chegar lembrete sugira faça um café",
            "quando chegar email sugira minhas tarefas",
            'quando chegar lembrete com "' + "x" * 61 + '" sugira minhas tarefas',
            "exclua regra abc",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(self.ask(text)["routing"], "proposal")

    def test_page_alerts_are_matched_by_kind(self):
        self.save("quando chegar alerta de página sugira minhas notas")
        alert = {
            "id": "p1",
            "kind": "page_monitor",
            "title": "Mudança de página: preços",
            "body": "Texto difere.",
        }
        self.assertEqual(len(self.suggestions(self.hub(page_alerts=lambda: [alert]))), 1)


class RecognitionTests(RoutineCase):
    def test_new_phrases_are_recognised_and_documented(self):
        for text in (
            "crie a rotina manhã: minhas tarefas; minhas notas",
            "gravar rotina noite",
            "parar gravação",
            "rodar rotina manhã",
            "próximo passo",
            "parar rotina",
            "minhas rotinas de comandos",
            'quando chegar lembrete com "água" sugira minhas tarefas',
            "minhas regras",
            "histórico de execução",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.commands.recognizes(text))
        self.assertFalse(self.commands.recognizes("como criar uma rotina de exercícios?"))
        self.assertIn("Rotinas de comandos", self.say("ajuda comandos"))

    def test_history_command_needs_the_history_source(self):
        self.assertEqual(self.ask("histórico de execução")["routing"], "clarification")


class ExternalRuleTests(RuleTests):
    """Phase 16.2: Telegram messages already read and calendar changes only feed suggestions."""

    def test_telegram_and_calendar_items_only_produce_text_suggestions(self):
        self.save('quando chegar mensagem do Telegram com "reunião" sugira minhas tarefas')
        self.save("quando houver mudança no calendario sugira minhas notas")
        external = [
            {
                "id": "telegram:1",
                "kind": "telegram_message",
                "title": "Mensagem do Telegram",
                "body": "reunião às 15h",
            },
            {
                "id": "telegram:2",
                "kind": "telegram_message",
                "title": "Mensagem do Telegram",
                "body": "oi",
            },
            {
                "id": "calendar:google:e1",
                "kind": "calendar_change",
                "title": "Calendário: evento alterado",
                "body": "Planejamento",
            },
        ]
        hub = self.hub()
        hub.external = lambda: external
        found = self.suggestions(hub)
        self.assertEqual(
            sorted(item["source_id"] for item in found), ["calendar:google:e1", "telegram:1"]
        )
        self.assertTrue(all("Nada foi executado" in item["body"] for item in found))
        items = hub.snapshot()["items"]
        self.assertFalse(
            any(item["kind"] in {"telegram_message", "calendar_change"} for item in items),
            "sources never enter the inbox",
        )
        self.assertEqual(self.notes.list(), ())

    def test_a_broken_source_never_hides_the_inbox(self):
        self.save("quando chegar mensagem no telegram sugira minhas tarefas")
        hub = self.hub()
        hub.external = lambda: (_ for _ in ()).throw(OSError("boom"))
        self.inbox("Lembrete: algo", "x")
        self.assertEqual(self.suggestions(hub), [])
        self.assertTrue(any(item["kind"] == "manual" for item in hub.snapshot()["items"]))
