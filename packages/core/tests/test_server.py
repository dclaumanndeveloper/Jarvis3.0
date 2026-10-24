from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))


class CoreServerTests(unittest.TestCase):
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
