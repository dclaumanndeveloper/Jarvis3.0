from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))


class CoreServerTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Unix permission bits")
    def test_handshake_is_private_before_any_token_is_written(self):
        from jarvis_core.server import _write_handshake
        real_open = os.open
        modes = []

        def observe(path, flags, mode):
            descriptor = real_open(path, flags, mode)
            modes.append(os.fstat(descriptor).st_mode & 0o777)
            return descriptor

        with TemporaryDirectory() as directory:
            target = Path(directory) / "session.json"
            with patch("jarvis_core.server.os.open", side_effect=observe):
                _write_handshake(target, SimpleNamespace(url="http://127.0.0.1:1", token="synthetic"))
            self.assertEqual(modes, [0o600])
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_handshake_collision_does_not_overwrite_or_remove_another_file(self):
        from jarvis_core.server import _write_handshake
        with TemporaryDirectory() as directory:
            target = Path(directory) / "session.json"
            existing = Path(directory) / ".session.json.collision.tmp"
            existing.write_text("preserve", encoding="utf-8")
            with patch("jarvis_core.server.secrets.token_hex", return_value="collision"):
                with self.assertRaises(FileExistsError):
                    _write_handshake(target, SimpleNamespace(url="http://127.0.0.1:1", token="synthetic"))
            self.assertEqual(existing.read_text(encoding="utf-8"), "preserve")
            self.assertFalse(target.exists())

    def test_sidecar_publishes_loopback_handshake(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            handshake = root / "session.json"
            source = str(Path(__file__).parents[1] / "src")
            environment = {**os.environ, "PYTHONPATH": source, "JARVIS_DATA_DIR": str(root / "data")}
            process = subprocess.Popen(
                [sys.executable, "-m", "jarvis_core.server", "--handshake-file", str(handshake)],
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 5
                while not handshake.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(handshake.exists(), "sidecar não publicou handshake")
                payload = json.loads(handshake.read_text(encoding="utf-8"))
                self.assertTrue(payload["url"].startswith("http://127.0.0.1:"))
                self.assertGreaterEqual(len(payload["token"]), 32)
            finally:
                process.terminate()
                process.wait(timeout=5)
