from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.ollama import OllamaClient, OllamaError


class OllamaClientTests(unittest.TestCase):
    def test_rejects_non_loopback_url(self):
        with self.assertRaises(ValueError):
            OllamaClient("http://example.com:11434", "qwen2.5:3b")

    def test_generate_limits_input_and_validates_response(self):
        client = OllamaClient("http://127.0.0.1:11434", "qwen2.5:3b")
        with self.assertRaises(OllamaError):
            client.generate(" ")

        client._request = lambda _path, _payload: {"response": "  resposta local  "}  # type: ignore[method-assign]
        self.assertEqual(client.generate("olá"), "resposta local")
        with self.assertRaises(OllamaError):
            client.generate("olá", context="x" * 6_001)
