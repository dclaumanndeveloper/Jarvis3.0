from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.settings import Settings, SettingsError


class SettingsTests(unittest.TestCase):
    def test_uses_safe_local_defaults(self):
        settings = Settings.from_environ({}, home=Path("/tmp/user"))

        self.assertEqual(settings.data_dir, Path("/tmp/user/.jarvis3"))
        self.assertEqual(settings.local_api_url, "http://127.0.0.1:8765")
        self.assertFalse(settings.allow_network)

    def test_rejects_a_remote_local_api_url(self):
        with self.assertRaises(SettingsError):
            Settings.from_environ({"JARVIS_LOCAL_API_URL": "https://example.com"}, home=Path("/tmp/user"))

    def test_rejects_relative_data_directory(self):
        with self.assertRaises(SettingsError):
            Settings.from_environ({"JARVIS_DATA_DIR": "relative"}, home=Path("/tmp/user"))
