from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys
import unittest
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.local_ai_settings import LocalAISettings
from jarvis_core.settings import Settings
from jarvis_core.runtime import CoreRuntime
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.ollama import OllamaError


class LocalAISettingsTests(unittest.TestCase):
    def setup_service(self, root):
        registry = CapabilityRegistry(["local_ai"])
        runtime = CoreRuntime(registry)
        settings = Settings.from_environ({}, home=root)
        return LocalAISettings(settings, runtime, registry)

    def test_save_restart_applies_model_without_environment(self):
        with TemporaryDirectory() as temp, patch("jarvis_core.local_ai_settings.OllamaClient.models", return_value=["local:3b"]):
            service = self.setup_service(Path(temp))
            service.save({"enabled": True, "url": "http://127.0.0.1:11434", "model": "local:3b"})
            restarted = self.setup_service(Path(temp))
            restarted.apply()
            self.assertEqual(restarted.snapshot()["model"], "local:3b")
            self.assertTrue(restarted.snapshot()["enabled"])
            self.assertEqual(restarted.capabilities.status("local_ai").state.value, "ready")
            restarted.save({**restarted.value, "enabled": False})
            self.assertEqual(restarted.capabilities.status("local_ai").state.value, "disabled")

    def test_remote_configuration_does_not_replace_saved_preferences(self):
        with TemporaryDirectory() as temp:
            service = self.setup_service(Path(temp))
            service.save(service.value)
            before = service.path.read_bytes()
            with self.assertRaises(ValueError):
                service.save({**service.value, "url": "https://example.com"})
            self.assertEqual(service.path.read_bytes(), before)

    def test_offline_and_missing_model_are_degraded_not_ready(self):
        with TemporaryDirectory() as temp:
            service = self.setup_service(Path(temp))
            with patch("jarvis_core.local_ai_settings.OllamaClient.models", return_value=[]):
                service.save({**service.value, "enabled": True})
                self.assertEqual(service.capabilities.status("local_ai").state.value, "degraded")
            with patch("jarvis_core.local_ai_settings.OllamaClient.models", side_effect=OllamaError("Ollama desligado")):
                service.apply()
                self.assertEqual(service.capabilities.status("local_ai").state.value, "degraded")
