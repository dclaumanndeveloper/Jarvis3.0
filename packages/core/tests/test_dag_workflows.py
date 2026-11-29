from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.dag_workflows import DagWorkflowEngine, DagWorkflowError, validate_dag
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime


def _api(url: str, token: str, method: str, path: str, body=None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        with err:
            return err.code, json.loads(err.read().decode("utf-8"))


class DagWorkflowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve() / "ws"
        self.workspace.mkdir()

    def test_cycle_detection_topological_order_halt_and_backup(self) -> None:
        # Cycle rejected
        with self.assertRaises(DagWorkflowError):
            validate_dag(
                [{"id": "a"}, {"id": "b"}],
                [("a", "b"), ("b", "a")],
            )

        # Diamond DAG valid
        order = validate_dag(
            [{"id": "fetch"}, {"id": "analyze"}, {"id": "summarize"}],
            [("fetch", "analyze"), ("analyze", "summarize")],
        )
        self.assertEqual(order, ["fetch", "analyze", "summarize"])

        engine = DagWorkflowEngine(self.workspace)
        rev = engine.prepare_graph(
            "Pipeline revisão",
            [{"id": "a"}, {"id": "b"}, {"id": "c"}],
            [("a", "b"), ("b", "c")],
        )
        self.assertEqual(rev["topo_order"], ["a", "b", "c"])
        self.assertTrue(rev["preview"]["requires_confirmation"])

        # Halt on middle failure, skip downstream without retry
        def failing_runner(node: dict, _upstream: dict) -> dict:
            if node["id"] == "b":
                raise RuntimeError("falha simulada em b")
            return {"ok": True}

        halted = engine.confirm_and_run(
            rev["request_id"], rev["payload_hash"], node_runner=failing_runner
        )
        self.assertEqual(halted["status"], "halted")
        self.assertEqual(halted["node_states"], {"a": "completed", "b": "failed", "c": "skipped"})

        backups = LocalBackupService(self.workspace)
        dest = self.workspace / "backup-dag.zip"
        backups.create(dest)
        self.assertIn("dag-workflows.json", backups.preview(dest)["files"])

    def test_http_routes(self) -> None:
        registry = CapabilityRegistry(["plans"])
        registry.publish(CapabilityStatus("plans", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        backups = LocalBackupService(self.workspace)
        server = LocalApiServer(runtime, registry, backups=backups)
        server.start()
        self.addCleanup(server.stop)

        code, prev = _api(
            server.url,
            server.token,
            "POST",
            "/v1/workflows/dag/preview",
            {
                "name": "Grafo HTTP",
                "nodes": [{"id": "n1"}, {"id": "n2"}],
                "edges": [["n1", "n2"]],
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(prev["topo_order"], ["n1", "n2"])

        code, run_res = _api(
            server.url,
            server.token,
            "POST",
            "/v1/workflows/dag/confirm",
            {"request_id": prev["request_id"], "payload_hash": prev["payload_hash"]},
        )
        self.assertEqual(code, 200)
        self.assertEqual(run_res["status"], "completed")

        code, hist = _api(server.url, server.token, "GET", "/v1/workflows/dag")
        self.assertEqual(code, 200)
        self.assertEqual(len(hist["runs"]), 1)


if __name__ == "__main__":
    unittest.main()
