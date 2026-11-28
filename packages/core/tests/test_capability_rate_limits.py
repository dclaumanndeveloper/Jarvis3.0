"""Testes sintéticos do rate limiting deslizante por capacidade (Fase 17.5)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.autonomy import Autonomy
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.rate_limits import FILE_NAME, CapabilityRateLimits
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.turns import ActionProposal


class _Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class CapabilityRateLimitsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name)
        self.clock = _Clock()

    def test_sliding_windows_enforce_minute_and_hour_limits_and_refuse_dispatch(self):
        limits = CapabilityRateLimits(self.root, clock=self.clock)
        limits.update({"defaults": {"per_minute": 2, "per_hour": 3}, "overrides": {}})

        registry = CapabilityRegistry(["notes"])
        registry.publish(CapabilityStatus("notes", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(
            registry,
            store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"),
            rate_limits=limits,
        )
        autonomy = Autonomy(self.root, clock=self.clock, rate_limits=limits)
        executed: list[str] = []

        def executor(proposal: ActionProposal) -> ExecutionReceipt:
            executed.append(proposal.summary)
            return ExecutionReceipt(EffectState.CONFIRMED, "Nota salva.", {"state_verified": True})

        runtime.register_executor("notes", executor)

        # Two executions succeed within the minute window; autonomy allows them before cap.
        for idx in (1, 2):
            self.assertTrue(autonomy.decide("notes", "create", origin="user").auto)
            turn = runtime.receive(f"nota {idx}")
            req = runtime.request_approval(
                turn.id,
                ActionProposal("notes", "create", {"title": f"N{idx}"}, f"Nota {idx}"),
            )
            receipt = runtime.confirm_and_execute(req)
            self.assertEqual(receipt.state, EffectState.CONFIRMED)

        # Third call in the same minute is stopped in both Autonomy and CoreRuntime.
        blocked_decision = autonomy.decide("notes", "create", origin="user")
        self.assertFalse(blocked_decision.auto)
        self.assertEqual(blocked_decision.reason, "rate_limited")

        turn3 = runtime.receive("nota 3")
        req3 = runtime.request_approval(
            turn3.id,
            ActionProposal("notes", "create", {"title": "N3"}, "Nota 3"),
        )
        receipt3 = runtime.confirm_and_execute(req3)
        self.assertEqual(receipt3.state, EffectState.FAILED)
        self.assertTrue(receipt3.evidence.get("rate_limited"))
        self.assertGreaterEqual(receipt3.evidence.get("retry_after_s", 0), 1)
        self.assertEqual(len(executed), 2)

        # Advance 61 seconds: minute window opens, allowing the 3rd hourly run.
        self.clock.now += 61.0
        turn4 = runtime.receive("nota 4")
        req4 = runtime.request_approval(
            turn4.id,
            ActionProposal("notes", "create", {"title": "N4"}, "Nota 4"),
        )
        self.assertEqual(runtime.confirm_and_execute(req4).state, EffectState.CONFIRMED)

        # Advance another 61 seconds: still within 1h (3/3), so hourly cap still blocks.
        self.clock.now += 61.0
        turn5 = runtime.receive("nota 5")
        req5 = runtime.request_approval(
            turn5.id,
            ActionProposal("notes", "create", {"title": "N5"}, "Nota 5"),
        )
        receipt5 = runtime.confirm_and_execute(req5)
        self.assertEqual(receipt5.state, EffectState.FAILED)
        self.assertTrue(receipt5.evidence.get("rate_limited"))
        self.assertEqual(receipt5.evidence.get("blocked_by"), "capability")
        self.assertEqual(len(executed), 3)

        # Origin-scoped limit also enforces per-origin ceiling across capabilities.
        limits.update(
            {
                "defaults": {"per_minute": 20, "per_hour": 100},
                "origins": {"external": {"per_minute": 1, "per_hour": 5}},
            }
        )
        turn6 = runtime.receive("nota externa 1")
        req6 = runtime.request_approval(
            turn6.id,
            ActionProposal("notes", "create", {"title": "Ext1"}, "Nota ext 1"),
        )
        self.assertEqual(
            runtime.confirm_and_execute(req6, origin="external").state,
            EffectState.CONFIRMED,
        )
        turn7 = runtime.receive("nota externa 2")
        req7 = runtime.request_approval(
            turn7.id,
            ActionProposal("notes", "create", {"title": "Ext2"}, "Nota ext 2"),
        )
        receipt7 = runtime.confirm_and_execute(req7, origin="external")
        self.assertEqual(receipt7.state, EffectState.FAILED)
        self.assertTrue(receipt7.evidence.get("rate_limited"))
        self.assertEqual(receipt7.evidence.get("blocked_by"), "origin")
        self.assertEqual(len(executed), 4)

    def test_persistence_validation_backup_exclusion_and_http_routes(self):
        limits = CapabilityRateLimits(self.root, clock=self.clock)
        limits.update(
            {
                "defaults": {"per_minute": 5, "per_hour": 25},
                "overrides": {"plugins.call": {"per_minute": 1, "per_hour": 4}},
            }
        )
        reloaded = CapabilityRateLimits(self.root, clock=self.clock)
        self.assertEqual(reloaded.snapshot()["defaults"], {"per_minute": 5, "per_hour": 25})
        self.assertEqual(
            reloaded.snapshot()["overrides"],
            {"plugins.call": {"per_minute": 1, "per_hour": 4}},
        )

        # Never included in project backups (stays profile-scoped alongside autonomy.json).
        self.assertNotIn(FILE_NAME, LocalBackupService._ROOTS)
        self.assertFalse(LocalBackupService._allowed(FILE_NAME))

        registry = CapabilityRegistry()
        runtime = CoreRuntime(registry, rate_limits=reloaded)
        server = LocalApiServer(runtime, registry, rate_limits=reloaded)
        server.start()
        self.addCleanup(server.stop)

        get_req = Request(
            server.url + "/v1/rate-limits",
            headers={"Authorization": "Bearer " + server.token},
        )
        with urlopen(get_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            snap = json.load(resp)
        self.assertEqual(snap["defaults"]["per_minute"], 5)

        post_req = Request(
            server.url + "/v1/rate-limits/settings",
            data=json.dumps({"defaults": {"per_minute": 12, "per_hour": 40}}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with urlopen(post_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            updated = json.load(resp)
        self.assertEqual(updated["defaults"], {"per_minute": 12, "per_hour": 40})

        bad_req = Request(
            server.url + "/v1/rate-limits/settings",
            data=json.dumps({"defaults": {"per_minute": 50, "per_hour": 10}}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(bad_req, timeout=5)
        try:
            self.assertEqual(ctx.exception.code, 422)
        finally:
            ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
