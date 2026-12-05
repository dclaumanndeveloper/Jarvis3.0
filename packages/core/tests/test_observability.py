"""Phase 9: turn stage latency, circuit breakers and the program's own event log (RAM only)."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation import DeterministicResponder, LocalAIResponder
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.observability import (
    BreakerBoard,
    CircuitBreaker,
    EventLog,
    Observability,
    TurnStageRecorder,
    conversation_text,
    safe_code,
)
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase

SECRET = "segredo-pessoal-7731"


class Clock:
    def __init__(self, value=0.0):
        self.value = value

    def __call__(self):
        return self.value

    def tick(self, seconds):
        self.value += seconds


class SafeCodeTests(OfflineCase):
    def test_only_identifiers_survive_and_free_text_becomes_other(self):
        self.assertEqual(safe_code("invalid_history_request"), "invalid_history_request")
        self.assertEqual(safe_code("note-proposals"), "other")
        self.assertEqual(safe_code("segredo-pessoal"), "other")
        self.assertEqual(safe_code("Turno com texto pessoal"), "other")
        self.assertEqual(safe_code("/etc/passwd"), "other")
        self.assertEqual(safe_code(None), "other")
        self.assertEqual(safe_code("x" * 49), "other")


class StageRecorderTests(OfflineCase):
    def test_stages_are_timed_and_summarised_by_stage_and_path(self):
        clock = Clock()
        recorder = TurnStageRecorder(clock=clock)
        for respond in (0.010, 0.020, 0.300):
            timer = recorder.timer()
            with timer.stage("receive"):
                clock.tick(0.001)
            with timer.stage("respond"):
                clock.tick(respond)
            timer.finish("local_ai")
        report = recorder.report()
        self.assertEqual(report["turns"], 3)
        respond = next(item for item in report["stages"] if item["stage"] == "respond")
        self.assertEqual(
            (respond["count"], respond["p50_ms"], respond["p95_ms"], respond["max_ms"]),
            (3, 20.0, 300.0, 300.0),
        )
        self.assertEqual(report["slowest_stage"], "respond")
        self.assertEqual([item["path"] for item in report["paths"]], ["local_ai"])
        self.assertIn("p95", report["how"])

    def test_unknown_paths_stages_and_bad_values_are_ignored_and_finish_runs_once(self):
        recorder = TurnStageRecorder()
        recorder.record("mystery", {"respond": 1.0})
        recorder.record("deterministic", {"respond": float("nan"), "other": 1.0})
        recorder.record("deterministic", {"respond": -1})
        self.assertEqual(recorder.report()["turns"], 0)
        timer = recorder.timer()
        with self.assertRaises(ValueError):
            with timer.stage("unknown"):
                pass
        timer.add("persist", 0.5)
        timer.finish("deterministic")
        timer.finish("deterministic")
        self.assertEqual(recorder.report()["turns"], 1)

    def test_only_the_most_recent_turns_are_kept(self):
        recorder = TurnStageRecorder(maxlen=5)
        for index in range(12):
            recorder.record("command", {"route": index / 1000})
        report = recorder.report()
        self.assertEqual(report["turns"], 5)
        self.assertEqual(report["stages"][0]["max_ms"], 11.0)

    def test_a_failing_stage_still_counts_its_duration(self):
        clock = Clock()
        recorder = TurnStageRecorder(clock=clock)
        timer = recorder.timer()
        with self.assertRaises(RuntimeError):
            with timer.stage("respond"):
                clock.tick(0.2)
                raise RuntimeError("boom")
        timer.finish("deterministic")
        self.assertEqual(recorder.report()["stages"][0]["max_ms"], 200.0)


class BreakerTests(OfflineCase):
    def test_enforced_breaker_opens_skips_then_allows_one_probe(self):
        clock = Clock()
        breaker = CircuitBreaker("x", enforced=True, threshold=3, cooldown=60, clock=clock)
        for _ in range(2):
            self.assertTrue(breaker.allow())
            breaker.failure()
        self.assertEqual(breaker.state, "closed")
        breaker.failure()
        self.assertEqual(breaker.state, "open")
        self.assertFalse(breaker.allow())
        self.assertEqual(breaker.snapshot()["retry_in_s"], 60)
        clock.tick(30)
        self.assertFalse(breaker.allow())
        self.assertEqual(breaker.snapshot()["skipped"], 2)
        clock.tick(30)
        self.assertTrue(breaker.allow())  # the single trial call
        self.assertEqual(breaker.state, "half_open")
        self.assertFalse(breaker.allow())  # no second call while the trial is pending
        breaker.failure()
        self.assertEqual((breaker.state, breaker.opens), ("open", 2))
        clock.tick(60)
        self.assertTrue(breaker.allow())
        breaker.success()
        self.assertEqual((breaker.state, breaker.consecutive), ("closed", 0))
        self.assertTrue(breaker.allow())

    def test_a_success_resets_the_consecutive_count(self):
        breaker = CircuitBreaker("x", enforced=True, threshold=2)
        breaker.failure()
        breaker.success()
        breaker.failure()
        self.assertEqual(breaker.state, "closed")

    def test_observed_breaker_reports_open_but_never_blocks(self):
        breaker = CircuitBreaker("x", enforced=False, threshold=1)
        breaker.failure()
        self.assertEqual(breaker.state, "open")
        self.assertTrue(breaker.allow())
        self.assertEqual(breaker.snapshot()["skipped"], 0)

    def test_limits_are_validated(self):
        with self.assertRaises(ValueError):
            CircuitBreaker("x", enforced=True, threshold=0)
        with self.assertRaises(ValueError):
            CircuitBreaker("x", enforced=True, cooldown=0.5)

    def test_board_is_bounded_and_records_transitions_in_the_event_log(self):
        events = EventLog()
        board = BreakerBoard(events=events, max_breakers=2)
        self.assertIsNotNone(board.get("a", enforced=True, threshold=1))
        board.get("a", enforced=True).failure()
        board.observe("notes", True)
        self.assertIsNone(board.get("c", enforced=True))
        report = board.report()
        self.assertEqual(report["open"], 1)
        self.assertEqual(report["breakers"][0]["name"], "a")
        self.assertEqual(report["breakers"][1]["label"], "Capacidade notes")
        codes = [item["code"] for item in events.report()["recent"]]
        self.assertIn("a_open", codes)


class EventLogTests(OfflineCase):
    def test_only_level_source_and_code_are_kept_and_the_log_is_bounded(self):
        log = EventLog(maxlen=3)
        log.record("warning", "history", "invalid_history_request")
        log.record("debug", SECRET, SECRET)
        for _ in range(3):
            log.record("info", "breaker", "x_closed")
        report = log.report()
        self.assertEqual((report["total"], report["kept"], report["dropped"]), (5, 3, 2))
        self.assertEqual(report["severity"], "ok")
        self.assertNotIn(SECRET, json.dumps(report))
        log.record("debug", SECRET, SECRET)  # unknown level is treated as an error, text dropped
        report = log.report()
        self.assertEqual(report["severity"], "attention")
        self.assertEqual(
            report["recent"][0], {**report["recent"][0], "source": "other", "code": "other"}
        )


class FailingClient:
    def __init__(self):
        self.calls, self.fail = 0, True

    def generate(self, text, context=None):
        self.calls += 1
        if self.fail:
            raise OSError("ollama down")
        return "resposta do modelo"


class LocalAIBreakerTests(OfflineCase):
    def test_open_breaker_skips_the_model_and_answers_deterministically(self):
        clock = Clock()
        breaker = CircuitBreaker(
            "local_ai_conversation", enforced=True, threshold=3, cooldown=60, clock=clock
        )
        client = FailingClient()
        responder = LocalAIResponder(
            DeterministicResponder(CapabilityRegistry()), client, breaker=breaker
        )
        for _ in range(3):
            self.assertEqual(responder.reply_with_kind("conte uma história")[1], "deterministic")
        self.assertEqual(client.calls, 3)
        content, kind = responder.reply_with_kind("conte uma história")
        self.assertEqual((client.calls, kind), (3, "deterministic"))
        self.assertTrue(content.startswith("IA local pausada por falhas seguidas"))
        clock.tick(60)
        client.fail = False
        self.assertEqual(
            responder.reply_with_kind("conte uma história"), ("resposta do modelo", "local_ai")
        )
        self.assertEqual((client.calls, breaker.state), (4, "closed"))

    def test_without_a_breaker_behaviour_is_unchanged(self):
        client = FailingClient()
        responder = LocalAIResponder(DeterministicResponder(CapabilityRegistry()), client)
        for _ in range(5):
            responder.reply_with_kind("oi modelo")
        self.assertEqual(client.calls, 5)


class Executor:
    def __init__(self):
        self.calls = 0
        self.mode = "ok"

    def __call__(self, proposal):
        self.calls += 1
        if self.mode == "raise":
            raise RuntimeError(SECRET)
        if self.mode == "fail":
            return ExecutionReceipt(EffectState.FAILED, SECRET)
        return ExecutionReceipt(EffectState.CONFIRMED, "ok", {"state_verified": True})


class RuntimeTests(OfflineCase):
    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("demo", CapabilityState.READY))
        self.runtime = CoreRuntime(registry)
        self.executor = Executor()
        self.runtime.register_executor("demo", self.executor)

    def run_once(self):
        turn = self.runtime.receive("pedido")
        request = self.runtime.request_approval(
            turn.id, ActionProposal("demo", "act", {"value": SECRET}, "Ação de teste")
        )
        return self.runtime.confirm_and_execute(request)

    def test_a_conversation_turn_records_receive_respond_and_persist(self):
        self.runtime.process_turn(f"olá {SECRET}")
        report = self.runtime.observability_report()
        stages = {item["stage"] for item in report["stages"]["stages"]}
        self.assertEqual(stages, {"receive", "respond", "persist"})
        self.assertEqual(report["stages"]["paths"][0]["path"], "deterministic")
        self.assertNotIn(SECRET, json.dumps(report))

    def test_execution_records_confirm_dispatch_persist_and_keeps_existing_action_latency(self):
        self.run_once()
        report = self.runtime.observability_report()
        stages = {item["stage"] for item in report["stages"]["stages"]}
        self.assertTrue({"confirm", "dispatch", "persist"} <= stages)
        self.assertEqual(report["actions"]["actions"][0]["key"], "demo:act")
        self.assertEqual(report["breakers"]["breakers"][0]["state"], "closed")

    def test_failures_are_logged_by_code_only_and_the_observed_breaker_never_blocks(self):
        self.executor.mode = "raise"
        self.assertEqual(self.run_once().state, EffectState.UNCERTAIN)
        self.executor.mode = "fail"
        self.run_once()
        self.run_once()
        report = self.runtime.observability_report()
        self.assertNotIn(SECRET, json.dumps(report))
        codes = {item["code"] for item in report["events"]["top_codes"]}
        self.assertTrue(
            {"demo.runtimeerror", "demo.act_failed", "breaker.capability_demo_open"} <= codes
        )
        breaker = report["breakers"]["breakers"][0]
        self.assertEqual((breaker["state"], breaker["enforced"]), ("open", False))
        self.executor.mode = "ok"
        self.assertEqual(self.run_once().state, EffectState.CONFIRMED)  # observed: still dispatched
        self.assertEqual(self.executor.calls, 4)
        self.assertEqual(
            self.runtime.observability_report()["breakers"]["breakers"][0]["state"], "closed"
        )

    def test_conversation_text_has_no_identifiers(self):
        self.runtime.process_turn(SECRET)
        text = conversation_text(self.runtime.observability_report())
        self.assertIn("Consulta local, sem executar nada", text)
        self.assertNotIn(SECRET, text)
        empty = conversation_text(Observability().report())
        self.assertIn("Nenhum turno medido ainda", empty)


class ObservabilityAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands"):
            registry.publish(CapabilityStatus(name, CapabilityState.READY))
        notes = LocalNoteExecutor(self.root / "notes")
        tasks = LocalTaskExecutor(self.root / "tasks")
        agenda = LocalAgenda(
            self.root,
            ProductivityHub(self.root, tasks),
            clock=lambda: wall_stamp("2030-01-02T01:00", "UTC"),
        )
        self.runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.commands = ConversationCommands(
            self.root,
            registry,
            notes,
            tasks,
            agenda,
            clock=agenda.clock,
            observability=self.runtime.observability_report,
        )
        self.runtime.register_executor("commands", self.commands)
        self.runtime.register_executor("notes", notes)
        self.server = LocalApiServer(
            self.runtime,
            registry,
            notes=notes,
            tasks=tasks,
            agenda=agenda,
            commands=self.commands,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=None):
        if payload is not None and path == "/v1/turns":
            payload = {"project_id": self.root.name, **payload}
        request = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + (token or self.server.token),
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_report_needs_the_token_and_shows_command_stages_without_text(self):
        status, _ = self.request("/v1/observability", token="wrong")
        self.assertEqual(status, 401)
        status, result = self.request("/v1/turns", {"text": "observabilidade", "time_zone": "UTC"})
        self.assertEqual(status, 201, result)
        self.assertIn("Consulta local, sem executar nada", result["response"]["content"])
        status, result = self.request(
            "/v1/turns", {"text": f"crie uma nota {SECRET}", "time_zone": "UTC"}
        )
        self.assertEqual(status, 201, result)
        status, report = self.request("/v1/observability")
        self.assertEqual(status, 200)
        stages = {item["stage"] for item in report["stages"]["stages"]}
        self.assertTrue({"route", "approval", "receive", "persist"} <= stages)
        self.assertEqual(report["stages"]["paths"][0]["path"], "command")
        self.assertNotIn(SECRET, json.dumps(report))

    def test_api_errors_enter_the_own_log_by_route_group_and_code_only(self):
        self.request(f"/v1/no-such-route-{SECRET}")
        self.request("/v1/history?days=999&zone=UTC")
        _, report = self.request("/v1/observability")
        codes = {item["code"] for item in report["events"]["top_codes"]}
        self.assertIn("history.invalid_history_request", codes)
        self.assertIn("api.not_found", codes)
        self.assertEqual(report["events"]["severity"], "watch")
        self.assertNotIn(SECRET, json.dumps(report))
        # Timestamps can coincidentally contain the digits from the query.
        event_fields = {**report["events"], "since": ""}
        event_fields["recent"] = [
            {key: value for key, value in event.items() if key != "at"}
            for event in report["events"]["recent"]
        ]
        self.assertNotIn("999", json.dumps(event_fields))

    def test_without_a_provider_the_command_explains_and_executes_nothing(self):
        commands = ConversationCommands(self.root, CapabilityRegistry(), None, None, None)
        self.assertTrue(commands.recognizes("observabilidade"))
        outcome = commands.prepare("latência do turno")
        self.assertEqual(outcome["routing"], "clarification")
        self.assertIn("Observabilidade indisponível", outcome["message"])
