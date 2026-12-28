"""Only validate artifact integrity/schema; never run the user's weights in CI."""
import hashlib
import json
import unittest
from pathlib import Path


class BundledWakeTests(unittest.TestCase):
    def test_files_match_fixed_hashes_and_remain_experimental(self):
        root = Path(__file__).resolve().parents[3] / "models" / "jarvis-wake-v1"
        if not root.is_dir():
            # O modelo é opcional e fica fora do Git (models/ é ignorado); sem ele não há o que validar.
            self.skipTest("models/jarvis-wake-v1 ausente neste checkout")
        report = json.loads((root / "report.json").read_text())
        expected = {
            "json": "85fcb28666841c973bb56404c0be183211720778883b73823a9be95ac94884ca",
            "onnx": "baf68805fcfba6f08cea518fa92bef70a8deae94d284de8e5918a79618095a83",
        }
        for extension, digest in expected.items():
            path = root / f"model.{extension}"
            self.assertLess(path.stat().st_size, 4 * 1024 * 1024)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
            self.assertEqual(report[f"model_{extension}_sha256"], digest)
        model = json.loads((root / "model.json").read_text())
        self.assertTrue(model["metadata"]["experimental"])
        self.assertFalse(report["deployment_approved"])
        self.assertIsNone(report["independent_evaluation"])
        self.assertEqual({path.name for path in root.iterdir()},
                         {"model.json", "model.onnx", "report.json", "README.md"})
