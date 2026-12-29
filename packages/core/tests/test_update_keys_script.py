"""O script de chaves assina e verifica sem gravar segredo no repositório."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jarvis_core.app_update import inspect
from jarvis_core.ed25519 import verify

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "update_keys.py"


class UpdateKeysScriptTests(unittest.TestCase):
    def test_generate_sign_and_verify_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            private = folder / "owner.priv.json"
            generated = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "generate",
                    "--private",
                    str(private),
                    "--id",
                    "teste-script",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("public_key:", generated.stdout)
            public_line = [
                line
                for line in generated.stdout.splitlines()
                if line.startswith("public_key:")
            ][0]
            public_b64 = public_line.split(":", 1)[1].strip()
            installer = folder / "Jarvis3-setup.exe"
            installer.write_bytes(b"MZ teste")
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "manifest",
                    "--folder",
                    str(folder / "rel"),
                    "--version",
                    "0.2.0",
                    "--installer",
                    str(installer),
                    "--notes",
                    "teste",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            manifest = folder / "rel" / "update.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "sign",
                    "--private",
                    str(private),
                    "--manifest",
                    str(manifest),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            signature = (folder / "rel" / "update.json.sig").read_text(encoding="utf-8")
            signature = signature.strip()
            self.assertTrue(
                verify(
                    base64.b64decode(public_b64),
                    manifest.read_bytes(),
                    base64.b64decode(signature),
                )
            )
            keys = {"teste-script": base64.b64decode(public_b64)}
            info = inspect(str(folder / "rel"), keys=keys)
            self.assertEqual(info["version"], "0.2.0")
            keys_path = ROOT / "packages/core/src/jarvis_core/update_keys.json"
            repo_keys = json.loads(keys_path.read_text(encoding="utf-8"))
            self.assertEqual(repo_keys.get("keys"), [])
