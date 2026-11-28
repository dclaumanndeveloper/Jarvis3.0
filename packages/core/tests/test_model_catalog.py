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
