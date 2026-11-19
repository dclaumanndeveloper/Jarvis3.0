from jarvis_core.agenda import wall_stamp
from jarvis_core.capabilities import CapabilityState, CapabilityStatus
from jarvis_core.receipts import EffectState
from test_undo import ZONE, UndoCase


class ScheduledPlanTests(UndoCase):
    def setUp(self):
        super().setUp()
        self.registry.publish(CapabilityStatus("desktop", CapabilityState.DISABLED))

    def items(self):
        return self.agenda.snapshot()["items"]

    def test_plan_is_a_reviewed_recurring_reminder_that_runs_nothing(self):
        outcome = self.commands.prepare("agende toda segunda às 09:00: minhas tarefas", ZONE)
        self.assertEqual(outcome["routing"], "proposal", outcome)
        self.assertEqual(outcome["review"]["capability"], "agenda")
        self.assertEqual(outcome["review"]["data"]["operation"], "create")
        self.assertEqual(list(self.items()), [])
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        item = self.items()[0]
        self.assertEqual(item["spec"]["weekdays"], [0])
        self.assertIn("minhas tarefas", item["spec"]["message"])
        self.assertTrue(item["spec"]["message"].startswith("Plano agendado, diga na Conversa:"))

    def test_daily_and_weekday_recurrences_and_variants(self):
        for text, _days in (
            ("Agende todo dia às 08:30 anote revisar o dia", list(range(7))),
            ("programe para dias úteis às 18:00 - minhas notas", list(range(5))),
            ("agendar toda sexta às 17:45, defina o volume para 30", [4]),
        ):
            outcome = self.commands.prepare(text, ZONE)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(sorted(i["spec"]["weekdays"] for i in self.items()), sorted([list(range(7)), list(range(5)), [4]]))

    def test_only_one_recognised_local_command_may_be_planned(self):
        for text in (
            "agende todo dia às 08:00 faça um café",
            "agende todo dia às 08:00 agende toda segunda às 09:00 anote algo",
            "agende todo dia às 08:00 desfazer",
            "agende todo dia às 08:00 criar compromisso exame em 10 minutos",
            "agende todo dia às 08:00 lembre-me de beber água em 20 minutos",
            "agende todo dia às 08:00 sim",
            "agende todo dia às 08:00 anote isto todo dia às 10:00",
            "agende todo dia às 08:00 criar timer 5 minutos",
            "agende todo dia às 08:00 ajuda comandos",
            "agende todo dia às 08:00 " + "x" * 200,
            "agende todo dia às 25:99 minhas notas",
        ):
            outcome = self.commands.prepare(text, ZONE)
            self.assertEqual(outcome["routing"], "clarification", (text, outcome))
        self.assertEqual(list(self.items()), [])
        self.assertEqual(self.commands._pending, {})

    def test_the_due_reminder_names_the_command_but_executes_nothing(self):
        outcome = self.commands.prepare("agende todo dia às 02:00 anote não executar sozinho", ZONE)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.now[0] = wall_stamp("2030-01-02T02:00", "UTC") + ZONE_OFFSET_SECONDS + 5
        receipts = self.agenda.tick()
        self.assertTrue(any(r.state == EffectState.CONFIRMED for _, r in receipts), receipts)
        self.assertEqual(self.notes.list(), ())  # the planned command was never run
        self.assertEqual(self.tasks.list(), ())

    def test_plan_creation_can_be_undone_as_an_agenda_reminder(self):
        self.apply(self.commands.prepare("agende todo dia às 08:00 minhas tarefas", ZONE))
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "proposal", outcome)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual([i["status"] for i in self.items()], ["cancelled"])

    def test_phrases_are_recognised_and_help_documents_them(self):
        self.assertTrue(self.commands.recognizes("agende toda segunda às 09:00 minhas tarefas"))
        self.assertFalse(self.commands.recognizes("como agendar toda segunda às 09:00 uma reunião"))
        self.assertIn("Plano agendado", self.commands.prepare("ajuda comandos", ZONE)["message"])


# São Paulo is UTC-3 in January: 02:00 local is 05:00 UTC.
ZONE_OFFSET_SECONDS = 3 * 3600 - 0
