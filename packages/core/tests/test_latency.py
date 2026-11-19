import json
import unittest

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.latency import MAX_KINDS, MAX_SAMPLES, LatencyRecorder, percentile
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.runtime import CoreRuntime
from jarvis_core.turns import ActionProposal


class PercentileTests(unittest.TestCase):
    def test_nearest_rank_on_known_data(self):
        values = [float(number) for number in range(1, 101)]
        self.assertEqual(
            (percentile(values, 0.5), percentile(values, 0.95), percentile(values, 1.0)),
            (50.0, 95.0, 100.0),
        )
        self.assertEqual(percentile([7.0], 0.95), 7.0)
        self.assertEqual(percentile([1.0, 9.0], 0.5), 1.0)


class RecorderTests(unittest.TestCase):
    def test_report_summarizes_each_kind_slowest_first_with_states(self):
        recorder = LatencyRecorder()
        for seconds in (0.010, 0.020, 0.030, 0.040):
            recorder.record("notes", "create", seconds, "confirmed")
        recorder.record("geo", "refresh", 2.0, "uncertain")
        recorder.record("geo", "refresh", 1.0, "failed")
        report = recorder.report()
        self.assertEqual(report["samples"], 6)
        first, second = report["actions"]
        self.assertEqual(
            (first["key"], first["count"], first["uncertain"], first["failed"]),
            ("geo:refresh", 2, 1, 1),
        )
        self.assertEqual(
            (first["max_ms"], second["key"], second["mean_ms"], second["p50_ms"]),
            (2000.0, "notes:create", 25.0, 20.0),
        )
        self.assertIn("nunca o conteúdo", report["note"])
        self.assertIn("Fica só na memória", report["note"])

    def test_memory_is_bounded_by_samples_and_by_kinds(self):
        recorder = LatencyRecorder()
        for index in range(MAX_SAMPLES * 3):
            recorder.record("a", "b", 0.001 * (index + 1), "confirmed")
        self.assertEqual(recorder.report()["actions"][0]["count"], MAX_SAMPLES)
        self.assertEqual(
            recorder.report()["actions"][0]["max_ms"], round(0.001 * MAX_SAMPLES * 3 * 1000, 1)
        )
        for index in range(MAX_KINDS + 20):
            recorder.record(f"c{index}", "x", 0.01, "confirmed")
        recorder.record("depois", "x", 0.01, "confirmed")
        total = recorder.report()
        self.assertLessEqual(len(total["actions"]), 12)
        self.assertEqual(len(recorder._samples), MAX_KINDS)

    def test_invalid_durations_are_ignored_and_keys_are_sanitized(self):
        recorder = LatencyRecorder()
        for bad in (-1, float("nan"), "1", None):
            recorder.record("a", "b", bad, "confirmed")
        self.assertEqual(recorder.report()["samples"], 0)
        recorder.record("evil\x00<b>", "x y", 0.01, "confirmed")
        text = json.dumps(recorder.report())
        self.assertNotIn("<b>", text)
        self.assertNotIn("\\u0000", text)


class RuntimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry()
        self.runtime = CoreRuntime(self.registry)
        self.mode = "ok"

        def executor(proposal):
            if self.mode == "raise":
                raise RuntimeError("falhou no meio")
            if self.mode == "invalid":
                return "não é um recibo"
            return ExecutionReceipt(EffectState.CONFIRMED, "ok", {"state_verified": True})

        self.registry.publish(CapabilityStatus("notes", CapabilityState.READY))
        self.runtime.register_executor("notes", executor)

    def run_action(self, action="create"):
        turn = self.runtime.receive("anotar")
        request = self.runtime.request_approval(
            turn.id, ActionProposal("notes", action, {"content": "texto privado"}, "x")
        )
        return self.runtime.confirm_and_execute(request)

    def kinds(self):
        return {item["key"]: item for item in self.runtime._latency.report()["actions"]}

    def test_executed_actions_are_timed_with_their_outcome_and_never_their_content(self):
        self.run_action()
        self.run_action()
        self.assertEqual(self.kinds()["notes:create"]["count"], 2)
        self.assertNotIn("texto privado", json.dumps(self.runtime._latency.report()))

    def test_an_exception_and_an_invalid_receipt_are_timed_as_uncertain(self):
        self.mode = "raise"
        self.assertEqual(self.run_action("a").state, EffectState.UNCERTAIN)
        self.mode = "invalid"
        self.assertEqual(self.run_action("b").state, EffectState.UNCERTAIN)
        self.assertEqual(
            (self.kinds()["notes:a"]["uncertain"], self.kinds()["notes:b"]["uncertain"]), (1, 1)
        )

    def test_an_unavailable_capability_runs_nothing_and_records_nothing(self):
        turn = self.runtime.receive("anotar")
        request = self.runtime.request_approval(turn.id, ActionProposal("notes", "create", {}, "x"))
        self.registry.publish(CapabilityStatus("notes", CapabilityState.DISABLED))
        receipt = self.runtime.confirm_and_execute(request)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual(self.runtime._latency.report()["samples"], 0)

    def test_the_self_report_carries_the_latency_section(self):
        self.run_action()
        report = self.runtime.self_report(30, "UTC")
        self.assertEqual(report["latency"]["samples"], 1)
        self.assertEqual(report["latency"]["actions"][0]["key"], "notes:create")


if __name__ == "__main__":
    unittest.main()
