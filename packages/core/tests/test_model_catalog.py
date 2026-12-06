"""Phase 12c: one read-only catalog of models; reading it never touches the network."""

import json
from urllib.request import Request, urlopen

from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.model_catalog import catalog
from jarvis_core.runtime import CoreRuntime
from jarvis_core.voice_download import CATALOG
from regression_helpers import OfflineCase


class CatalogTests(OfflineCase):
    def test_every_pinned_voice_asset_is_listed_with_host_and_hash_and_no_url_path(self):
        result = catalog()  # OfflineCase forbids any network connection
        assets = {item["asset"]: item for item in result["voice"]}
        self.assertEqual(set(assets), set(CATALOG))
        for item in assets.values():
            for entry in item["files"]:
                self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
                self.assertIn(
                    entry["host"],
                    {"huggingface.co", "github.com", "raw.githubusercontent.com"},
                )
                self.assertNotIn("/", entry["file"])
        self.assertEqual(
            {item["id"] for item in result["others"]}, {"gguf", "ollama", "vosk", "wake"}
        )

    def test_the_api_serves_it_with_the_token(self):
        self.allow_loopback = True
        registry = CapabilityRegistry()
        server = LocalApiServer(CoreRuntime(registry), registry)
        server.start()
        self.addCleanup(server.stop)
        with urlopen(
            Request(
                server.url + "/v1/models/catalog",
                headers={"Authorization": "Bearer " + server.token},
            ),
            timeout=3,
        ) as response:
            self.assertEqual(len(json.load(response)["voice"]), len(CATALOG))


class PiperVoiceCatalogTests(OfflineCase):
    def test_extra_pt_br_voices_are_pinned_to_one_revision_with_their_own_files_and_hashes(self):
        from jarvis_core import voice_download as vd

        voices = {asset for asset in CATALOG if asset.startswith("piper_model_")}
        self.assertEqual(voices, {"piper_model_cadu", "piper_model_edresson", "piper_model_jeff"})
        seen = set()
        for asset in voices:
            files = CATALOG[asset]
            self.assertEqual(len(files), 2)
            (model_url, model_hash, model_name), (config_url, config_hash, config_name) = files
            self.assertIn(vd.PIPER_REVISION, model_url)  # a commit, never a moving branch
            self.assertTrue(model_name.endswith(".onnx") and config_name == model_name + ".json")
            self.assertEqual(config_url, model_url + ".json")
            self.assertRegex(model_hash, r"^[0-9a-f]{64}$")
            self.assertRegex(config_hash, r"^[0-9a-f]{64}$")
            self.assertEqual(vd.EXPECTED[asset], ("piper_model", model_name))
            seen.add(model_hash)
            seen.add(config_hash)
        self.assertEqual(len(seen), 6)  # no two files share a hash
        # The original voice keeps the same revision, so all voices come from one reviewed snapshot.
        self.assertIn(vd.PIPER_REVISION, CATALOG["piper_model"][0][0])

    def test_the_catalog_lists_every_voice_with_a_readable_name(self):
        names = {item["asset"]: item["name"] for item in catalog()["voice"]}
        for asset in ("piper_model", "piper_model_cadu", "piper_model_edresson", "piper_model_jeff"):
            self.assertIn("Voz Piper", names[asset])

    def test_installing_a_voice_needs_its_config_file_and_returns_the_model_path(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from jarvis_core import voice_download as vd

        def fake_download(url, destination, expected_hash):
            destination.write_bytes(b"x")

        with tempfile.TemporaryDirectory() as raw, patch.object(vd, "download", fake_download):
            result = vd.install("piper_model_jeff", Path(raw))
            path = Path(result["piper_model"])
            self.assertEqual(path.name, "pt_BR-jeff-medium.onnx")
            self.assertTrue(path.with_suffix(".onnx.json").is_file())
            self.assertEqual(path.parent.name, "piper_model_jeff-pinned-v1")
