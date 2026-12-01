"""Testes da ferramenta de Git, leitura de arquivos e patches por diff (Fase 24.6)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.backups import LocalBackupService  # noqa: E402
from jarvis_core.capabilities import CapabilityRegistry  # noqa: E402
from jarvis_core.git_patch_tool import (  # noqa: E402
    GitPatchToolError,
    GitPatchToolService,
    inspect_workspace,
)
from jarvis_core.local_api import LocalApiServer  # noqa: E402
from jarvis_core.projects import ProjectCatalog  # noqa: E402
from jarvis_core.runtime import CoreRuntime  # noqa: E402


class GitPatchToolTests(unittest.TestCase):
    def test_traversal_and_readonly_inspection(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "notes").mkdir()
            (root / "notes" / "todo.txt").write_text(
                "task 1\ntoken=sk-ant-api03-1234567890abcdefghij\n",
                encoding="utf-8",
            )
            for bad in ("../secret.txt", "/etc/passwd", ".git/config"):
                with self.assertRaises(GitPatchToolError):
                    inspect_workspace(root, "read_file", rel_path=bad)

            res = inspect_workspace(root, "read_file", rel_path="notes/todo.txt")
            self.assertTrue(res["untrusted_content"])
            self.assertIn("[chave de api removida]", res["content"])

            env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
            subprocess.run(["git", "init"], cwd=root, capture_output=True, check=True, env=env)
            with patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1"}):
                status = inspect_workspace(root, "git_status")
            self.assertEqual(status["action"], "git_status")
            self.assertIn("notes/", status["content"])

    def test_diff_review_single_use_and_conflict_detection(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "app.py"
            target.write_text("print('v1')\n", encoding="utf-8")

            svc = GitPatchToolService()
            prep = svc.prepare_patch("proj-a", root, "app.py", "print('v2')\n")
            self.assertTrue(prep["requires_diff_review"])
            self.assertIn("-print('v1')", prep["diff_preview"])
            self.assertIn("+print('v2')", prep["diff_preview"])

            # Wrong project rejects without losing protection
            with self.assertRaises(GitPatchToolError):
                svc.confirm_patch("proj-b", prep["confirmation_token"])

            # Optimistic concurrency lock when disk changes after preview
            prep2 = svc.prepare_patch("proj-a", root, "app.py", "print('v3')\n")
            target.write_text("print('concurrent_edit')\n", encoding="utf-8")
            with self.assertRaises(GitPatchToolError):
                svc.confirm_patch("proj-a", prep2["confirmation_token"])

            # Clean flow
            prep3 = svc.prepare_patch("proj-a", root, "app.py", "print('v4')\n")
            done = svc.confirm_patch(
                "proj-a",
                prep3["confirmation_token"],
                expected_diff_sha256=prep3["diff_sha256"],
            )
            self.assertEqual(done["receipt"]["state"], "confirmed")
            self.assertEqual(target.read_text(encoding="utf-8"), "print('v4')\n")

    def test_local_api_workspace_patch_routes(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "hello.txt").write_text("antes\n", encoding="utf-8")
            runtime = CoreRuntime(root / "runtime.sqlite3")
            projects = ProjectCatalog(root)
            backups = LocalBackupService(root)
            api = LocalApiServer(
                runtime,
                CapabilityRegistry(),
                backups=backups,
                projects=projects,
            )
            api.start()
            try:
                headers = {
                    "Authorization": f"Bearer {api.token}",
                    "Content-Type": "application/json",
                }
                prep_req = Request(
                    f"{api.url}/v1/tools/workspace/patch/prepare",
                    data=json.dumps({"path": "hello.txt", "new_content": "depois\n"}).encode(
                        "utf-8"
                    ),
                    headers=headers,
                    method="POST",
                )
                with urlopen(prep_req) as resp:
                    prep = json.loads(resp.read().decode("utf-8"))
                self.assertIn("+depois", prep["diff_preview"])

                conf_req = Request(
                    f"{api.url}/v1/tools/workspace/patch/confirm",
                    data=json.dumps(
                        {
                            "confirmation_token": prep["confirmation_token"],
                            "diff_sha256": prep["diff_sha256"],
                        }
                    ).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(conf_req) as resp:
                    done = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(done["receipt"]["state"], "confirmed")
                self.assertEqual((root / "hello.txt").read_text(encoding="utf-8"), "depois\n")

                bad_req = Request(
                    f"{api.url}/v1/tools/workspace/inspect",
                    data=json.dumps({"action": "read_file", "path": "../escape.txt"}).encode(
                        "utf-8"
                    ),
                    headers=headers,
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad_req)
                self.assertEqual(ctx.exception.code, 422)
                ctx.exception.close()
            finally:
                api.stop()


if __name__ == "__main__":
    unittest.main()
