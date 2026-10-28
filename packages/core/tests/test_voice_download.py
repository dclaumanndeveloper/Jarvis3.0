from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import hashlib
import io
import sys
import unittest
import zipfile
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.voice_download import download, extract, install


class VoiceDownloadTests(unittest.TestCase):
    def test_hash_mismatch_never_publishes_installation(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch("jarvis_core.voice_download.urlopen", return_value=io.BytesIO(b"bad")):
                with self.assertRaises(ValueError):
                    install("whisper_model", root)
            self.assertFalse((root / "whisper_model-pinned-v1").exists())
            self.assertEqual(list(root.iterdir()), [])

    def test_download_validates_checksum(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "model.bin"
            with patch("jarvis_core.voice_download.urlopen", return_value=io.BytesIO(b"model")):
                download("https://example.invalid", path, hashlib.sha256(b"model").hexdigest())
            self.assertEqual(path.read_bytes(), b"model")

    def test_zip_traversal_rejected_before_extraction(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "bad.zip"
            with zipfile.ZipFile(archive, "w") as file:
                file.writestr("../escape.exe", "bad")
            with self.assertRaises(ValueError):
                extract(archive, root / "stage")
            self.assertFalse((root / "stage").exists())

    def test_install_reuses_complete_assets_without_network(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "whisper_model-pinned-v1"
            target.mkdir()
            model = target / "ggml-base.bin"
            model.write_bytes(b"model")
            with patch("jarvis_core.voice_download.download", side_effect=AssertionError("Unexpected network")):
                self.assertEqual(install("whisper_model", root), {"whisper_model": str(model)})
