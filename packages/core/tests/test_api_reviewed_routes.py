"""Characterization of the routes shared by geo, identity, plugins, developer and gguf.

These capabilities expose the same HTTP shape: a status ``GET`` plus ``preview``,
``proposals`` and ``discard``. The test pins that shape (status codes, error keys, messages,
the five-approval cap, discard and project-switch revocation) so the routes can be refactored
without changing behavior.
"""

import hashlib
import json
import random
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.agenda import LocalAgenda
from jarvis_core.app_update import AppUpdate
from jarvis_core.face_identity import FaceIdentity
from jarvis_core.geo import GeoPanel
from jarvis_core.gmail_draft import GmailDraftStore
from jarvis_core.gmail_draft_account import GmailDraftAccount
from jarvis_core.gguf_models import GGUFModels
from jarvis_core.identity import DEFAULT, IdentityStore
from jarvis_core.learning_proposals import LearningProposals
from jarvis_core.legacy_import import LegacyImport
from jarvis_core.llama_server import LlamaServer
from jarvis_core.screen_time import ScreenTime
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.owner_voice import DIMENSION, OwnerVoice
from jarvis_core.productivity import ProductivityHub
from jarvis_core.plugins import PluginCatalog
from jarvis_core.proactive_assistant import ProactiveAssistant
from jarvis_core.projects import ProjectCatalog
from jarvis_core.reviewed_agents import ReviewedAgents
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.workouts import Workouts
from test_developer import DeveloperCase
from test_gguf_models import gguf_bytes
from test_llama_server import FakeProcess
from test_plugins import GOOD
from test_face_identity import samples as face_samples
from legacy_samples import NOW, legacy_folder
from update_signing import public_key, signed_folder

CAPABILITIES = (
    "geo",
    "identity",
    "plugins",
    "developer",
    "gguf",
    "llama_server",
    "screen_time",
    "agents",
    "proactive",
    "learning",
    "face_identity",
    "owner_voice",
    "gmail_draft",
    "app_update",
    "legacy_import",
)
DISCARDED = {
    "geo": "Revisões do Olho de Deus descartadas. Os dados já consultados continuam na tela.",
    "identity": "Revisões da identidade descartadas. Nada foi alterado.",
    "plugins": "Revisões de plugins descartadas. Aprovações já gravadas não mudam.",
    "developer": "Revisões do modo Desenvolvedor descartadas. Cópias já criadas não são removidas.",
    "gguf": "Revisões de modelos GGUF descartadas; uma cópia em andamento foi cancelada e nada fica pela metade.",
    "llama_server": "Revisões do servidor llama.cpp descartadas. Um servidor que já está rodando continua; use Parar.",
    "screen_time": "Revisões do tempo de tela descartadas. Um registro que já está ligado continua; use Parar.",
    "agents": "Revisões de agentes descartadas. Sessões já salvas permanecem como estão.",
    "proactive": "Revisões proativas descartadas. Nenhuma sugestão foi executada.",
    "learning": "Revisões de aprendizado e plugins descartadas. Nada foi salvo nem executado.",
    "face_identity": "Revisões da identificação facial descartadas. Nenhum modelo facial foi alterado.",
    "owner_voice": "Revisões da voz do dono descartadas. Nenhum cadastro foi alterado.",
    "gmail_draft": "Revisões de rascunho descartadas. Nenhum rascunho foi criado.",
    "app_update": "Revisões de atualização descartadas. Nenhum instalador foi iniciado.",
    "legacy_import": "Revisões de importação do Jarvis 2.0 descartadas. Nada foi gravado.",
}
PATHS = {
    "geo": "/v1/geo",
    "identity": "/v1/identity",
    "plugins": "/v1/plugins",
    "developer": "/v1/developer",
    "gguf": "/v1/gguf",
    "llama_server": "/v1/llama_server",
    "screen_time": "/v1/screen_time",
    "agents": "/v1/agents",
    "proactive": "/v1/proactive",
    "learning": "/v1/learning",
    "face_identity": "/v1/face_identity",
    "owner_voice": "/v1/owner_voice",
    "gmail_draft": "/v1/gmail_draft",
    "app_update": "/v1/app_update",
    "legacy_import": "/v1/legacy_import",
}


def voice_vector(seed, noise=0.0):
    base = random.Random(seed)
    jitter = random.Random(seed * 1000 + int(noise * 100) + 1)
    return [base.gauss(0, 1) + noise * jitter.gauss(0, 1) for _ in range(DIMENSION)]


def voice_samples(seed):
    return [voice_vector(seed, noise) for noise in (0.1, 0.2, 0.3)]


class ReviewedRoutesTests(DeveloperCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        (self.data / "plugins").mkdir()
        (self.data / "plugins" / "clima.py").write_text(GOOD, encoding="utf-8")
        self.services = {
            "geo": GeoPanel(),
            "identity": IdentityStore(self.data),
            "plugins": PluginCatalog(self.data),
            "developer": self.mode,
            "gguf": GGUFModels(self.data, margin=0),
        }
        self.addCleanup(self.services["gguf"].close)
        (self.root / "model.gguf").write_bytes(gguf_bytes(1 << 20))
        folder = self.data / "models"
        folder.mkdir(exist_ok=True)
        content = gguf_bytes(4096)
        (folder / "serve.gguf").write_bytes(content)
        (folder / "serve.gguf.sha256").write_text(
            json.dumps({"sha256": hashlib.sha256(content).hexdigest(), "size": 4096})
        )
        self.binary = self.root / (
            "llama-server.exe" if sys.platform == "win32" else "llama-server"
        )
        self.binary.write_text("#!/bin/sh\nexit 0\n")
        self.binary.chmod(0o755)
        self.services["llama_server"] = LlamaServer(
            self.data,
            models=self.services["gguf"],
            spawn=lambda *a: FakeProcess(),
            probe=lambda *a: False,
            free_port=lambda port: True,
            grace=0.05,
            poll=0.05,
        )
        self.addCleanup(self.services["llama_server"].close)
        self.services["screen_time"] = ScreenTime(
            self.data, foreground=lambda: "app.exe", idle=lambda: 0.0, interval=0.05
        )
        self.addCleanup(self.services["screen_time"].close)
        self.services["agents"] = ReviewedAgents(self.data)
        self.addCleanup(self.services["agents"].close)
        self.services["proactive"] = ProactiveAssistant(
            self.data, tasks=LocalTaskExecutor(self.data / "tasks")
        )
        self.addCleanup(self.services["proactive"].close)
        self.services["learning"] = LearningProposals(
            self.data,
            identity=self.services["identity"],
            plugins=self.services["plugins"],
        )
        self.addCleanup(self.services["learning"].close)
        self.services["face_identity"] = FaceIdentity(self.data)
        self.services["owner_voice"] = OwnerVoice(self.data)
        self.services["gmail_draft"] = GmailDraftAccount(
            self.data, CapabilityRegistry(), lambda source: GmailDraftStore(token_source=source)
        )
        self.services["app_update"] = AppUpdate(
            self.data, keys={"teste": public_key(b"\x01" * 32)}, launcher=lambda path: None
        )
        tasks = LocalTaskExecutor(self.data / "tasks")
        self.services["legacy_import"] = LegacyImport(
            self.data,
            notes=LocalNoteExecutor(self.data / "notes"),
            agenda=LocalAgenda(self.data, ProductivityHub(self.data, tasks)),
            workouts=Workouts(self.data),
            now=lambda: NOW,
        )
        self.registry = CapabilityRegistry()
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        for name, service in self.services.items():
            self.registry.publish(CapabilityStatus(name, CapabilityState.READY))
            self.runtime.register_executor(name, service)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = self.start(self.services)

    def start(self, services):
        server = LocalApiServer(
            self.runtime,
            self.registry,
            backups=LocalBackupService(self.root),
            projects=self.projects,
            **services,
        )
        server.start()
        self.addCleanup(server.stop)
        return server

    def request(self, path, payload=None, token=True, server=None, raw=False):
        server = server or self.server
        body = (
            None
            if payload is None
            else json.dumps(payload if raw else {**payload, "project_id": self.root.name}).encode()
        )
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + server.token
        try:
            with urlopen(
                Request(server.url + path, data=body, headers=headers), timeout=5
            ) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def valid(self, name, tag=""):
        """A preview payload each service accepts; ``tag`` makes repeated ones differ."""
        if name == "geo":
            return {"action": "refresh", "layers": ["earthquakes"]}
        if name == "identity":
            return {"action": "save", "identity": {**DEFAULT, "name": "Ana" + tag}}
        if name == "plugins":
            return {"action": "approve", "name": "clima"}
        if name == "screen_time":
            return {"action": "start"}
        if name == "llama_server":
            return {
                "action": "start",
                "binary": str(self.binary),
                "model": "serve.gguf",
                "port": 9000 + int(tag or 0),
            }
        if name == "gguf":
            return {
                "action": "import",
                "path": str(self.root / "model.gguf"),
                "name": f"m{tag}.gguf",
            }
        if name == "agents":
            return {
                "action": "create_session",
                "title": f"Plano {tag or '0'}",
                "goal": "Validar etapa",
                "mode": "project_workflow",
                "max_steps": 2,
                "time_budget_minutes": 10,
                "steps": [
                    {
                        "kind": "checkpoint_note",
                        "title": "Anotar marco",
                        "parameters": {"content": "Marco " + (tag or "0")},
                    }
                ],
            }
        if name == "proactive":
            return {
                "action": "apply_candidate",
                "candidate_id": "task_review_uncertain",
                "title": f"Revisar {tag or '0'}",
            }
        if name == "learning":
            return {
                "action": "propose_preference",
                "name": f"Jarvis {tag or '0'}",
            }
        if name == "legacy_import":
            return {"action": "import", "path": str(legacy_folder(self.root / f"legado{tag or '0'}", tag or "0"))}  # noqa: E501
        if name == "app_update":
            return {"action": "install", "folder": str(signed_folder(self.root / f"update{tag or '0'}"))}
        if name == "gmail_draft":
            return {
                "action": "create",
                "draft": {"to": [f"ana{tag or 0}@exemplo.com"], "subject": "Oi", "body": "Texto"},
            }
        if name == "owner_voice":
            return {
                "action": "enroll",
                "consent": True,
                "embeddings": voice_samples(int(tag or 0)),
            }
        if name == "face_identity":
            return {
                "action": "enroll",
                "label": f"Pessoa {tag or '0'}",
                "consent": True,
                "descriptors": face_samples(1 + int(tag or 0)),
            }
        return {"action": "prepare", "repository": str(self.repo)}

    def preview(self, name, tag=""):
        code, review = self.request(f"/v1/{name}/preview", self.valid(name, tag))
        self.assertEqual(code, 200, (name, review))
        return review

    def approval(self, name, tag=""):
        review = self.preview(name, tag)
        code, approval = self.request(
            f"/v1/{name}/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        self.assertEqual(code, 201, (name, approval))
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_status_requires_the_token_and_is_unavailable_without_the_service(self):
        bare = self.start({})
        for name in CAPABILITIES:
            code, body = self.request(PATHS[name])
            self.assertEqual(code, 200, name)
            self.assertIsInstance(body, dict)
            self.assertEqual(self.request(PATHS[name], token=False)[0], 401, name)
            code, body = self.request(PATHS[name], server=bare)
            self.assertEqual((code, body), (503, {"error": f"{name}_unavailable"}), name)

    def test_post_routes_require_the_token_and_are_unavailable_without_the_service(self):
        bare = self.start({})
        for name in CAPABILITIES:
            for suffix in ("preview", "proposals", "discard"):
                self.assertEqual(
                    self.request(f"/v1/{name}/{suffix}", {}, token=False)[0], 401, (name, suffix)
                )
                code, body = self.request(f"/v1/{name}/{suffix}", {}, server=bare)
                self.assertEqual(
                    (code, body), (503, {"error": f"{name}_unavailable"}), (name, suffix)
                )

    def test_a_valid_preview_is_200_and_an_invalid_one_is_a_422_with_the_capability_error_key(self):
        for name in CAPABILITIES:
            review = self.preview(name)
            self.assertTrue(review["request_id"] and review["payload_hash"], name)
            code, body = self.request(f"/v1/{name}/preview", {"action": "nao-existe"})
            self.assertEqual((code, body["error"]), (422, f"invalid_{name}_review"), name)
            self.assertTrue(isinstance(body["message"], str) and body["message"], name)
            self.assertLessEqual(len(body["message"]), 300, name)

    def test_proposals_create_an_approval_and_refuse_unknown_reviews(self):
        for name in CAPABILITIES:
            approval = self.approval(name)
            self.assertTrue(approval["approval_id"] and approval["token"], name)
            self.assertTrue(approval["proposal"]["summary"], name)
            code, body = self.request(
                f"/v1/{name}/proposals", {"request_id": "x", "payload_hash": "y"}
            )
            self.assertEqual((code, body["error"]), (422, f"invalid_{name}_review"), name)

    def test_a_confirmation_is_single_use(self):
        for name in CAPABILITIES:
            approval = self.approval(name)
            first = self.confirm(approval)[0]
            self.assertEqual(first, 200, name)
            self.assertNotEqual(self.confirm(approval)[0], 200, name)

    def test_too_many_pending_reviews_are_refused_with_the_capability_error_key(self):
        for name in CAPABILITIES:
            refused = None
            for index in range(6):
                code, body = self.request(f"/v1/{name}/preview", self.valid(name, tag=str(index)))
                if code != 200:
                    refused = (code, body)
                    break
            self.assertIsNotNone(refused, f"{name} never limited its pending reviews")
            self.assertEqual(
                (refused[0], refused[1]["error"]), (422, f"invalid_{name}_review"), name
            )
            self.assertTrue(refused[1]["message"], name)
            self.assertEqual(self.request(f"/v1/{name}/discard", {})[0], 200, name)
            self.assertEqual(self.request(f"/v1/{name}/preview", self.valid(name))[0], 200, name)

    def test_owner_voice_verify_is_read_only_gated_and_needs_an_enrolled_voice(self):
        path = "/v1/owner_voice/verify"
        sample = voice_vector(0, 0.2)
        self.assertEqual(self.request(path, {"embedding": sample}, token=False)[0], 401)
        code, body = self.request(path, {"embedding": sample})
        self.assertEqual((code, body["error"]), (422, "invalid_owner_voice_review"))
        self.assertIn("cadastr", body["message"])
        self.assertFalse(self.data.joinpath("owner-voice.json").exists())
        self.assertEqual(self.confirm(self.approval("owner_voice"))[0], 200)
        self.assertEqual(self.request(PATHS["owner_voice"])[1]["enrolled"], True)
        code, body = self.request(path, {"embedding": voice_vector(0, 0.15)})
        self.assertEqual(code, 200)
        self.assertTrue(body["match"])
        code, body = self.request(path, {"embedding": voice_vector(99, 0.0)})
        self.assertEqual(code, 200)
        self.assertFalse(body["match"])
        for bad in (None, [], [1.0] * 10, [float("nan")] * DIMENSION, "x", [0.0] * DIMENSION):
            code, body = self.request(path, {"embedding": bad})
            self.assertEqual((code, body["error"]), (422, "invalid_owner_voice_review"), bad)

    def test_owner_voice_verify_is_rate_limited(self):
        self.assertEqual(self.confirm(self.approval("owner_voice"))[0], 200)
        codes = [
            self.request("/v1/owner_voice/verify", {"embedding": voice_vector(0, 0.15)})[0]
            for _ in range(22)
        ]
        self.assertEqual(codes[:20], [200] * 20)
        self.assertEqual(codes[20:], [422, 422])

    def test_discard_returns_its_message_and_revokes_every_pending_approval(self):
        for name in CAPABILITIES:
            approval = self.approval(name)
            code, body = self.request(f"/v1/{name}/discard", {})
            self.assertEqual((code, body), (200, {"message": DISCARDED[name]}), name)
            self.assertGreaterEqual(self.confirm(approval)[0], 400, name)

    def test_a_project_switch_revokes_pending_approvals_of_all_of_them(self):
        approvals = {name: self.approval(name) for name in CAPABILITIES}
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        for name, approval in approvals.items():
            self.assertGreaterEqual(self.confirm(approval)[0], 400, name)


class RegistryTests(DeveloperCase):
    def test_routing_helpers_match_only_the_declared_routes(self):
        from jarvis_core import api_reviewed as reviewed

        for spec in reviewed.REVIEWED:
            self.assertIs(reviewed.for_status(spec.prefix), spec)
            for suffix in spec.suffixes():
                self.assertIs(
                    reviewed.for_post(f"{spec.prefix}/{suffix}"), spec, (spec.capability, suffix)
                )
        for path in (
            "/v1/geo/outra",
            "/v1/geo",
            "/v1/geo/image/x",
            "/v1/geox/preview",
            "/v1/identity/image",
            "/v1/plugins/camera",
            "/v1/",
            "",
            "/v1/developer/preview/",
            "/geo/preview",
        ):
            self.assertIsNone(reviewed.for_post(path), path)
        for path in ("/v1/geo/preview", "/v1/unknown", "/v1/geo/", ""):
            self.assertIsNone(reviewed.for_status(path), path)

    def test_every_entry_is_consistent_with_the_server_and_has_distinct_names(self):
        import inspect

        from jarvis_core import api_reviewed as reviewed

        parameters = inspect.signature(LocalApiServer.__init__).parameters
        names = [spec.capability for spec in reviewed.REVIEWED]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(
            set(names),
            set(CAPABILITIES)
            | {"documents", "deep_research", "fact_extraction", "user_profile", "connectors", "gmail_draft"},
        )
        for spec in reviewed.REVIEWED:
            expected_attribute = "_fact_extractor" if spec.capability == "fact_extraction" else "_" + spec.capability
            self.assertIn(
                expected_attribute[1:], parameters, "LocalApiServer needs a keyword for each capability"
            )
            self.assertEqual(spec.attribute, expected_attribute)
            self.assertTrue(spec.discarded and spec.received and spec.fallback)
            self.assertEqual(spec.error, f"invalid_{spec.capability}_review")
