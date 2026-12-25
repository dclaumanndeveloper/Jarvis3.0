from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import hashlib
import io
import sys
import unittest
import zipfile
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core import owner_voice
from jarvis_core import owner_voice_model as ovm
from jarvis_core.voice_download import CATALOG, download, extract, install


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


class OwnerVoiceModelAssetTests(unittest.TestCase):
    def test_catalog_pins_revision_hash_and_size(self):
        [(url, digest, name)] = CATALOG["owner_voice_model"]
        self.assertEqual(name, ovm.MODEL_FILE)
        self.assertEqual(digest, ovm.MODEL_SHA256)
        self.assertRegex(ovm.MODEL_REVISION, r"^[0-9a-f]{40}$")
        self.assertIn("/resolve/" + ovm.MODEL_REVISION + "/", url)
        self.assertTrue(url.startswith("https://huggingface.co/Wespeaker/"))
        self.assertEqual(len(digest), 64)
        self.assertEqual(ovm.MODEL_SIZE, 26530309)

    def test_model_id_names_the_lm_variant(self):
        self.assertEqual(owner_voice.MODEL_ID, "wespeaker-resnet34-lm")

    def test_download_never_runs_in_tests_and_bad_hash_installs_nothing(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch("jarvis_core.voice_download.urlopen", return_value=io.BytesIO(b"bad")):
                with self.assertRaises(ValueError):
                    install("owner_voice_model", root)
            self.assertEqual(list(root.iterdir()), [])

    def test_existing_installation_with_wrong_content_is_refused(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "owner_voice_model-pinned-v1"
            target.mkdir()
            (target / ovm.MODEL_FILE).write_bytes(b"not the model")
            offline = AssertionError("Unexpected network")
            with patch("jarvis_core.voice_download.download", side_effect=offline):
                with self.assertRaisesRegex(ValueError, "alterado"):
                    install("owner_voice_model", root)

    def test_exact_size_and_hash_pass(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "m.onnx"
            path.write_bytes(b"abc")
            from jarvis_core.voice_download import _check_exact
            _check_exact(path, 3, hashlib.sha256(b"abc").hexdigest())
            with self.assertRaises(ValueError):
                _check_exact(path, 4, hashlib.sha256(b"abc").hexdigest())
