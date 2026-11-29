from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.react_codeact import (
    CodeActSandbox,
    ReactCodeActError,
    ReactLoop,
    build_codeact_wsb,
)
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


class ReactCodeActTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve() / "ws"
        self.workspace.mkdir()

    def test_react_loop_bounds_and_single_use_confirmation(self) -> None:
        loop = ReactLoop(max_iterations=2)
        p1 = loop.propose_step(
            "Verificar tarefa sk-secret1234567890abcd",
            {"tool": "list_tasks", "arguments": {}},
        )
        self.assertNotIn("sk-secret1234567890abcd", p1["preview"]["thought"])
        self.assertTrue(p1["preview"]["requires_confirmation"])
        self.assertEqual(loop.history, [])

        step1 = loop.confirm_step(
            p1["request_id"],
            p1["payload_hash"],
            executor=lambda act: f"executado:{act['tool']}",
        )
        self.assertEqual(step1["iteration"], 1)
        self.assertEqual(step1["observation"], "executado:list_tasks")

        # Replay rejected
        with self.assertRaises(ReactCodeActError):
            loop.confirm_step(p1["request_id"], p1["payload_hash"])

        p2 = loop.propose_step("Segundo passo", {"tool": "search_memory", "arguments": {"q": "a"}})
        loop.confirm_step(p2["request_id"], p2["payload_hash"])

        # Iteration cap enforced
        with self.assertRaises(ReactCodeActError):
            loop.propose_step("Terceiro passo", {"tool": "list_tasks", "arguments": {}})

    def test_codeact_sandbox_refuses_host_and_generates_isolated_wsb(self) -> None:
        wsb = build_codeact_wsb(r"C:\Py", r"C:\In", r"C:\Out")
        self.assertIn("<Networking>Disable</Networking>", wsb)
        self.assertIn("<ClipboardRedirection>Disable</ClipboardRedirection>", wsb)
        self.assertIn("script.py", wsb)

        # Without sandbox binary / runner, NEVER executes on host
        no_vm = CodeActSandbox(self.workspace, platform="linux", system_root=self.workspace)
        rev = no_vm.prepare_code("print(2 + 2)", purpose="Teste aritmético", timeout_seconds=30)
        self.assertTrue(rev["preview"]["sandbox_only"])
        with self.assertRaises(ReactCodeActError):
            no_vm.confirm_run(rev["request_id"], rev["payload_hash"])

        # With injected sandbox runner
        ran: list[str] = []
        with_runner = CodeActSandbox(
            self.workspace,
            sandbox_runner=lambda code, _wsb, _t: (ran.append(code), "4")[1],
        )
        rev2 = with_runner.prepare_code(
            "TOKEN='sk-secret1234567890abcd'\nprint(1)", purpose="Calculo"
        )
        self.assertNotIn("sk-secret1234567890abcd", rev2["preview"]["code_preview"])
        out = with_runner.confirm_run(rev2["request_id"], rev2["payload_hash"])
        self.assertTrue(out["executed_in_sandbox"])
        self.assertEqual(out["output"], "4")
        self.assertEqual(len(ran), 1)

    def test_http_routes(self) -> None:
        registry = CapabilityRegistry(["agents"])
        registry.publish(CapabilityStatus("agents", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        backups = LocalBackupService(self.workspace)
        server = LocalApiServer(runtime, registry, backups=backups)
        server.start()
        self.addCleanup(server.stop)

        code, prop = _api(
            server.url,
            server.token,
            "POST",
            "/v1/agents/react/step",
            {"thought": "Checar agenda", "action": {"tool": "list_tasks", "arguments": {}}},
        )
        self.assertEqual(code, 200)
        code, obs = _api(
            server.url,
            server.token,
            "POST",
            "/v1/agents/react/step",
            {"request_id": prop["request_id"], "payload_hash": prop["payload_hash"]},
        )
        self.assertEqual(code, 200)
        self.assertEqual(obs["iteration"], 1)

        code, ca_prev = _api(
            server.url,
            server.token,
            "POST",
            "/v1/agents/codeact/preview",
            {"code": "print('hi')", "purpose": "Teste"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(ca_prev["preview"]["sandbox_only"])

        # Confirm on test env returns 422 if WindowsSandbox.exe not present (no host fallback)
        code, _res = _api(
            server.url,
            server.token,
            "POST",
            "/v1/agents/codeact/confirm",
            {"request_id": ca_prev["request_id"], "payload_hash": ca_prev["payload_hash"]},
        )
        self.assertIn(code, {200, 422})


if __name__ == "__main__":
    unittest.main()
