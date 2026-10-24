from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.settings import Settings, SettingsError


class SettingsTests(unittest.TestCase):
    def test_uses_safe_local_defaults(self):
        home = Path.cwd()
        settings = Settings.from_environ({}, home=home)

        self.assertEqual(settings.data_dir, home / ".jarvis3")
        self.assertEqual(settings.local_api_url, "http://127.0.0.1:8765")
        self.assertFalse(settings.allow_network)
        self.assertFalse(settings.local_ai_enabled)
        self.assertEqual(settings.ollama_url, "http://127.0.0.1:11434")
        self.assertEqual(settings.ollama_model, "qwen2.5:3b")

    def test_rejects_a_remote_local_api_url(self):
        with self.assertRaises(SettingsError):
            Settings.from_environ({"JARVIS_LOCAL_API_URL": "https://example.com"}, home=Path.cwd())

    def test_rejects_relative_data_directory(self):
        with self.assertRaises(SettingsError):
            Settings.from_environ({"JARVIS_DATA_DIR": "relative"}, home=Path.cwd())

    def test_rejects_remote_ollama_url(self):
        with self.assertRaises(SettingsError):
            Settings.from_environ({"JARVIS_OLLAMA_URL": "https://example.com"}, home=Path.cwd())
