import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.geo import GeoPanel, parse_contacts
from jarvis_core.local_api import LocalApiServer
from jarvis_core.projects import ProjectCatalog
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase
from test_geo import NOW, quake


class GeoAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.calls = []

        def runner(layer, latitude, longitude, now):
            self.calls.append(layer)
            return parse_contacts("earthquakes", {"features": [quake()]}, now)

        self.geo = GeoPanel(now=lambda: NOW, runner=runner)
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("geo", CapabilityState.READY))
        self.runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        self.runtime.register_executor("geo", self.geo)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = LocalApiServer(self.runtime, registry, geo=self.geo, backups=LocalBackupService(self.root), projects=self.projects)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=True, raw=False):
        body = None if payload is None else json.dumps(payload if raw else {**payload, "project_id": self.root.name}).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + self.server.token
        try:
            with urlopen(Request(self.server.url + path, data=body, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def approval(self, layers=("earthquakes",)):
        code, review = self.request("/v1/geo/preview", {"layers": list(layers)})
        self.assertEqual(code, 200, review)
        code, approval = self.request("/v1/geo/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        self.assertEqual(code, 201, approval)
        return review, approval

    def confirm(self, approval):
        return self.request(f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]})

    def test_nothing_is_fetched_until_a_confirmed_review(self):
        code, status = self.request("/v1/geo")
        self.assertEqual((code, status["layers"]), (200, {}))
        self.assertEqual(sorted(status["sources"]), ["earthquakes", "flights", "satellites", "ships", "traffic"])
        review, approval = self.approval()
        self.assertIn("USGS", approval["proposal"]["summary"])
        self.assertEqual(self.calls, [])
        code, result = self.confirm(approval)
        self.assertEqual((code, result["state"]), (200, "confirmed"), result)
        self.assertEqual(self.calls, ["earthquakes"])
        status = self.request("/v1/geo")[1]
        self.assertEqual(status["layers"]["earthquakes"]["contacts"][0]["id"], "q1")
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertEqual(self.calls, ["earthquakes"])

    def test_bad_requests_and_missing_token(self):
        self.assertEqual(self.request("/v1/geo/preview", {"layers": ["cameras"]})[0], 422)
        self.assertEqual(self.request("/v1/geo/preview", {"layers": ["flights"]})[0], 422)
        self.assertEqual(self.request("/v1/geo", token=False)[0], 401)
        self.assertEqual(self.request("/v1/geo/preview", {"layers": ["earthquakes"]}, token=False)[0], 401)

    def test_discard_and_project_switch_revoke_pending_approvals_and_clear_data(self):
        _, approval = self.approval()
        self.assertEqual(self.request("/v1/geo/discard", {})[0], 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        _, approval = self.approval()
        self.confirm(self.approval()[1])
        self.assertTrue(self.request("/v1/geo")[1]["layers"])
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertEqual(self.request("/v1/geo")[1]["layers"], {}, "data never outlives the project it was fetched in")
