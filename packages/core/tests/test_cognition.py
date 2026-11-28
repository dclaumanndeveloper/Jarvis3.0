"""Phase 11: integration index, operational state and rule-based reflections as usage indicators."""

import json
import math
from datetime import datetime, timedelta

from jarvis_core import cognition
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.storage import ActivityRow
from regression_helpers import OfflineCase
from test_self_report import NOW, UTC, build

FORBIDDEN = ("sinto", "consciên", "consciente", "experiência interna", "emoção", "sentimento meu")


def row(capability, minutes, outcome="confirmed", action="act"):
    return ActivityRow(
        capability, action, "consumed", outcome, (NOW - timedelta(minutes=minutes)).isoformat()
    )


def done(rows):
    return [
        (datetime.fromisoformat(r.occurred_at).astimezone(UTC), (r.capability, r.action), r.outcome)
        for r in rows
    ]


class IntegrationTests(OfflineCase):
    def test_single_capability_is_zero_and_says_why(self):
        result = cognition.integration(done([row("notes", 30), row("notes", 20)]))
        self.assertEqual(result["value"], 0)
        self.assertEqual(result["parts"]["capabilities"], 1)
        self.assertIn("Com menos de duas capacidades, o índice é 0", result["formula"])

    def test_balanced_connected_use_scores_high_and_the_arithmetic_is_reproducible(self):
        rows = [
            row("notes", 40),
            row("tasks", 35),
            row("agenda", 30),
            row("notes", 25),
            row("agenda", 20),
            row("tasks", 15),
        ]
        result = cognition.integration(done(rows))
        parts = result["parts"]
        self.assertEqual(
            (parts["capabilities"], parts["possible_pairs"], parts["pairs_used_together"]),
            (3, 3, 3),
        )
        self.assertAlmostEqual(parts["balance"], 1.0)
        self.assertEqual(result["value"], 100)
        self.assertIn("100 × 1.00 × 1.00 = 100", result["how"])
        self.assertIn("Não é o Φ", result["not"])

    def test_gaps_longer_than_thirty_minutes_do_not_connect_capabilities(self):
        rows = [row("notes", 300), row("tasks", 200), row("agenda", 100)]
        result = cognition.integration(done(rows))
        self.assertEqual((result["parts"]["pairs_used_together"], result["value"]), (0, 0))

    def test_imbalance_lowers_the_index(self):
        rows = [row("notes", 60 - i) for i in range(9)] + [row("tasks", 50)]
        result = cognition.integration(done(sorted(rows, key=lambda r: r.occurred_at)))
        balance = -(0.9 * math.log(0.9) + 0.1 * math.log(0.1)) / math.log(2)
        self.assertAlmostEqual(result["parts"]["balance"], round(balance, 2))
        self.assertLess(result["value"], 100)


class ReportTests(OfflineCase):
    def test_report_carries_cognition_with_disclaimer_state_and_rules(self):
        rows = [row("notes", 50), row("tasks", 45, "uncertain"), row("notes", 40, "failed")]
        result = build(rows)
        cog = result["cognition"]
        self.assertIn("não medem consciência", cog["disclaimer"])
        names = [item["name"] for item in cog["operational_state"]]
        self.assertEqual(
            names[:3], ["Carga das últimas 24 h", "Confiabilidade", "Resultados incertos"]
        )
        self.assertTrue(all(item["how"] for item in cog["operational_state"]))
        rules = [item["rule"] for item in cog["reflections"]["items"]]
        self.assertIn("resultados incertos ≥ 1", rules)
        self.assertIn("não são pensamentos nem sentimentos", cog["reflections"]["note"])
        for state in result["functional_state"]["states"]:
            self.assertIn("nunca guardado", state["formula"])

    def test_empty_window_reflects_that_there_is_no_history(self):
        cog = build([])["cognition"]
        self.assertEqual(cog["integration"]["value"], 0)
        self.assertEqual(
            cog["reflections"]["items"][0]["rule"], "nenhuma ação confirmada na janela"
        )
        confiability = next(
            item for item in cog["operational_state"] if item["name"] == "Confiabilidade"
        )
        self.assertEqual(confiability["value"], "sem dados")

    def test_rules_for_high_failure_success_and_load(self):
        failing = [row("notes", 60 - i, "failed" if i % 2 else "confirmed") for i in range(6)]
        rules = [item["rule"] for item in build(failing)["cognition"]["reflections"]["items"]]
        self.assertIn("falhas ≥ 30% com 5 ou mais ações", rules)
        good = [row(name, 300 - i * 5) for i, name in enumerate(["notes", "tasks", "agenda"] * 4)]
        rules = [item["rule"] for item in build(good, days=30)["cognition"]["reflections"]["items"]]
        self.assertIn("confirmadas ≥ 90% com 10 ou mais ações", rules)
        self.assertIn("índice de integração ≥ 50", rules)
        self.assertIn("carga das últimas 24 h ≥ 2 × a média", rules)

    def test_observability_line_appears_when_given(self):
        rows = [row("notes", 10)]
        done_rows = done(rows)
        state = cognition.operational_state(done_rows, NOW, UTC, 30, {"breakers": {"open": 2}})
        line = next(item for item in state["lines"] if item["name"] == "Disjuntores abertos agora")
        self.assertEqual(line["value"], "2")

    def test_no_text_claims_feelings_or_consciousness(self):
        rows = [row("notes", 50), row("tasks", 45, "uncertain")]
        cog = build(rows)["cognition"]
        text = json.dumps(
            {k: v for k, v in cog.items() if k != "disclaimer"}, ensure_ascii=False
        ).casefold()
        for word in FORBIDDEN:
            self.assertNotIn(word, text)


class CommandTests(OfflineCase):
    def test_conversation_command_is_read_only_text(self):
        commands = ConversationCommands(
            self.root,
            CapabilityRegistry(),
            None,
            None,
            None,
            cognition=lambda days, zone: build([row("notes", 10)]),
        )
        self.assertTrue(commands.recognizes("índice de integração"))
        outcome = commands.prepare("estado operacional", "UTC")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("Consulta local, sem executar nada", outcome["message"])
        self.assertIn("Índice de integração:", outcome["message"])
        bare = ConversationCommands(self.root, CapabilityRegistry(), None, None, None)
        self.assertEqual(bare.prepare("reflexões")["routing"], "clarification")
