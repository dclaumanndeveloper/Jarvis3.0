import json
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import self_report as sr
from jarvis_core.storage import ActivityRow
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase

UTC = timezone.utc
NOW = datetime(2030, 3, 20, 12, 0, tzinfo=UTC)


def events(key, outcomes, start_minutes=600):
    """Consecutive confirmed-approval rows for one action key, oldest first, ending before NOW."""
    capability, action = key.split(":")
    return [
        ActivityRow(capability, action, "consumed", outcome, (NOW - timedelta(minutes=start_minutes - 5 * index)).isoformat())
        for index, outcome in enumerate(outcomes)
    ]


def build(rows, days=30):
    return sr.report(sorted(rows, key=lambda row: row.occurred_at), NOW, days, UTC)


class WilsonTests(OfflineCase):
    def test_interval_shrinks_with_data_and_stays_in_range(self):
        self.assertEqual(sr.wilson(0, 0), (0.0, 1.0))
        narrow, wide = sr.wilson(90, 100), sr.wilson(9, 10)
        self.assertLess(narrow[1] - narrow[0], wide[1] - wide[0])
        for total in range(1, 40):
            for ok in range(total + 1):
                low, high = sr.wilson(ok, total)
                self.assertTrue(0.0 <= low <= ok / total <= high <= 1.0, (ok, total))


class StateTests(OfflineCase):
    def test_no_events_is_neutral_and_says_so_honestly(self):
        result = build([])
        self.assertEqual((result["functional_state"]["dominant"], result["functional_state"]["states"]), ("neutro", []))
        self.assertIn("Não tenho experiências, sentimentos nem consciência", result["statement"])
        self.assertIn("não é um sentimento", result["functional_state"]["note"])
        self.assertIn("não vejo nenhuma ação confirmada", " ".join(result["reflection"]))

    def test_failures_raise_frustration_with_a_stated_reason_and_a_tone_hint(self):
        result = build(events("geo:refresh", ["failed", "failed", "failed"]))
        state = result["functional_state"]
        top = state["states"][0]
        self.assertEqual((state["dominant"], top["name"]), ("frustração", "frustração"))
        self.assertGreaterEqual(top["level"], sr.THRESHOLD)
        self.assertIn("3 ocorrência(s)", top["why"])
        self.assertIn("alternativa concreta", state["tone_hint"])

    def test_uncertain_results_raise_concern_not_frustration(self):
        state = build(events("media:set_volume", ["uncertain"] * 3))["functional_state"]
        self.assertEqual(state["dominant"], "preocupação")
        self.assertIn("não puderam ser confirmados", state["tone_hint"])

    def test_a_streak_of_successes_gives_enthusiasm_and_it_decays_after_a_failure(self):
        streak = build(events("notes:create", ["confirmed"] * 8))["functional_state"]
        self.assertIn("entusiasmo", [item["name"] for item in streak["states"]])
        recovered = build(events("notes:create", ["confirmed"] * 8 + ["failed"] + ["confirmed"] * 1))["functional_state"]
        names = {item["name"]: item["level"] for item in recovered["states"]}
        self.assertLess(names.get("entusiasmo", 0), {item["name"]: item["level"] for item in streak["states"]}["entusiasmo"])

    def test_a_new_kind_of_action_raises_curiosity_and_levels_never_leave_zero_to_one(self):
        rows = events("notes:create", ["confirmed"]) + events("tasks:create", ["confirmed"], 300)
        for item in build(rows)["functional_state"]["states"]:
            self.assertTrue(0.0 <= item["level"] <= 1.0)
        self.assertIn("curiosidade", [item["name"] for item in build(rows)["functional_state"]["states"]])
        flood = build(events("a:b", ["failed"] * 200))["functional_state"]["states"]
        self.assertTrue(all(item["level"] <= 1.0 for item in flood))

    def test_abandoned_and_pending_approvals_do_not_move_the_state(self):
        rows = [ActivityRow("notes", "create", state, None, (NOW - timedelta(hours=1)).isoformat()) for state in ("invalidated", "issued")] * 5
        self.assertEqual(build(rows)["functional_state"]["states"], [])


class KnowledgeTests(OfflineCase):
    def test_a_small_sample_is_too_early_and_a_reliable_action_is_called_so_with_its_interval(self):
        small = build(events("tasks:create", ["confirmed"] * 3))["self_knowledge"]["actions"][0]
        self.assertEqual((small["verdict"], small["attempts"]), ("ainda cedo para dizer", 3))
        good = build(events("tasks:create", ["confirmed"] * 12))["self_knowledge"]["actions"][0]
        self.assertEqual(good["verdict"], "costuma dar certo")
        self.assertLessEqual(good["interval"][0], 1.0)
        self.assertIn("12 de 12 confirmadas", good["how"])
        self.assertIn("entre", good["how"])

    def test_a_failing_action_and_a_mixed_one_get_the_matching_verdict(self):
        bad = build(events("geo:refresh", ["failed"] * 8))["self_knowledge"]["actions"][0]
        self.assertEqual(bad["verdict"], "costuma dar problema")
        mixed = build(events("geo:refresh", ["confirmed", "failed"] * 5))["self_knowledge"]["actions"][0]
        self.assertEqual(mixed["verdict"], "resultado misto")

    def test_the_reflection_names_actions_with_little_experience_and_limits_are_listed(self):
        result = build(events("developer:run_tests", ["confirmed"] * 2))
        self.assertIn("pouca experiência com rodar testes", " ".join(result["reflection"]))
        limits = " ".join(result["self_knowledge"]["limits"])
        self.assertIn("Não sinto nada", limits)
        self.assertIn("passa pela sua confirmação", limits)
        self.assertLessEqual(len(build(sum((events(f"c{i}:a", ["confirmed"], 100 + i) for i in range(20)), []))["self_knowledge"]["actions"]), 10)

    def test_only_confirmed_actions_inside_the_window_count_and_no_text_leaks(self):
        old = [ActivityRow("notes", "create", "consumed", "confirmed", (NOW - timedelta(days=45)).isoformat())] * 6
        self.assertEqual(build(old)["window"]["confirmed_events"], 0)
        self.assertEqual(build(old, days=60)["window"]["confirmed_events"], 6)
        hostile = json.dumps(build(events("evil\x00<b>:x y", ["confirmed"] * 3)))
        self.assertNotIn("<b>", hostile)
        self.assertNotIn("\\u0000", hostile)

    def test_arguments_are_validated(self):
        for days in (0, 6, 91, "30", None, True):
            with self.assertRaises(sr.InsightsError):
                sr.window(days)
        with self.assertRaises(sr.InsightsError):
            sr.zone_of("Mars/Olympus")


class APITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        from jarvis_core.backups import LocalBackupService
        from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
        from jarvis_core.local_api import LocalApiServer
        from jarvis_core.notes import LocalNoteExecutor
        from jarvis_core.runtime import CoreRuntime
        from jarvis_core.storage import SQLiteRuntimeStore

        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("notes", CapabilityState.READY))
        self.runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        self.runtime.register_executor("notes", LocalNoteExecutor(self.root / "notes"))
        self.server = LocalApiServer(self.runtime, registry, backups=LocalBackupService(self.root))
        self.server.start()
        self.addCleanup(self.server.stop)

    def get(self, query="", token=True):
        headers = {"Authorization": "Bearer " + self.server.token} if token else {}
        try:
            with urlopen(Request(self.server.url + "/v1/self" + query, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_real_rows_reach_the_report_and_asking_writes_nothing(self):
        for index in range(3):
            turn = self.runtime.receive("anotar")
            request = self.runtime.request_approval(turn.id, ActionProposal("notes", "create", {"content": f"nota privada {index}"}, "criar nota"))
            self.runtime.confirm_and_execute(request)
        before = self.runtime.recent_activity(100)
        code, report = self.get("?days=7&zone=America/Sao_Paulo")
        self.assertEqual(code, 200, report)
        self.assertEqual(report["window"]["confirmed_events"], 3)
        self.assertEqual(report["self_knowledge"]["actions"][0]["key"], "notes:create")
        self.assertNotIn("nota privada", json.dumps(report))
        self.assertEqual(self.runtime.recent_activity(100), before)

    def test_bad_arguments_and_missing_auth_are_refused(self):
        for query in ("?days=3", "?days=500", "?days=abc", "?zone=Mars/Olympus"):
            self.assertEqual(self.get(query)[0], 422, query)
        self.assertEqual(self.get(token=False)[0], 401)
