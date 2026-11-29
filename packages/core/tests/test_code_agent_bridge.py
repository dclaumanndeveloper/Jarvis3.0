from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.code_agent_bridge import CodeAgentBridge, CodeAgentBridgeError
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


class CodeAgentBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name).resolve()
        self.workspace = base / "ws"
        self.workspace.mkdir()
        self.main_repo = base / "main_repo"
        self.main_repo.mkdir()
        (self.main_repo / ".git").mkdir()
        self.iso_repo = base / "isolated_copy"
        self.iso_repo.mkdir()
        (self.iso_repo / ".git").mkdir()

    def test_isolated_repo_validation_secret_masking_and_timeout_uncertain(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(argv: list[str], cwd: str, timeout: int) -> str:
            calls.append(argv)
            if "timeout" in argv[-1]:
                raise subprocess.TimeoutExpired(argv, timeout)
            return "Patch aplicado na cópia isolada."

        bridge = CodeAgentBridge(
            self.workspace,
            main_repo_dir=self.main_repo,
            command_runner=fake_runner,
        )
        # Main repo blocked
        with self.assertRaises(CodeAgentBridgeError):
            bridge.prepare_delegation("opencode", str(self.main_repo), "Corrigir bug")
        # Non-git directory blocked
        with self.assertRaises(CodeAgentBridgeError):
            bridge.prepare_delegation("openhands", str(self.workspace), "Corrigir bug")

        rev = bridge.prepare_delegation(
            "claude_agent_sdk",
            str(self.iso_repo),
            "Corrigir testes sem expor sk-secret1234567890abcd",
        )
        self.assertTrue(rev["preview"]["requires_confirmation"])
        self.assertNotIn("sk-secret1234567890abcd", rev["preview"]["argv"][-1])

        res = bridge.confirm_delegation(rev["request_id"], rev["payload_hash"])
        self.assertEqual(res["state"], "completed")
        self.assertEqual(len(calls), 1)

        # Timeout marks state=uncertain with zero retry
        rev_to = bridge.prepare_delegation("opencode", str(self.iso_repo), "Executar timeout test")
        res_to = bridge.confirm_delegation(rev_to["request_id"], rev_to["payload_hash"])
        self.assertEqual(res_to["state"], "uncertain")
        self.assertEqual(len(calls), 2)

    def test_http_routes(self) -> None:
        registry = CapabilityRegistry(["developer"])
        registry.publish(CapabilityStatus("developer", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        backups = LocalBackupService(self.workspace)
        server = LocalApiServer(runtime, registry, backups=backups)
        server.start()
        self.addCleanup(server.stop)

        code, prev = _api(
            server.url,
            server.token,
            "POST",
            "/v1/agents/code-bridge/preview",
            {
                "provider": "openhands",
                "isolated_repo_dir": str(self.iso_repo),
                "task_prompt": "Rodar revisão estática",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(prev["preview"]["provider"], "openhands")

        code, st = _api(server.url, server.token, "GET", "/v1/agents/code-bridge")
        self.assertEqual(code, 200)
        self.assertEqual(st["pending_count"], 1)


if __name__ == "__main__":
    unittest.main()
