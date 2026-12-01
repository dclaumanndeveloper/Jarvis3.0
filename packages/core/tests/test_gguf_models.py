"""Reviewed import and removal of local GGUF model files.

Every file is a tiny synthetic GGUF built in a temporary folder: no model, network or llama.cpp.
"""

import hashlib
import json
import os
import struct
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import gguf_models
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.gguf_models import GGUFError, GGUFModels, clean_name, read_header
from jarvis_core.local_api import LocalApiServer
from jarvis_core.projects import ProjectCatalog
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase, proposal

SIZE = 8192


def gguf_bytes(size=SIZE, version=3, tensors=2, metadata=5, magic=b"GGUF"):
    head = magic + struct.pack("<IQQ", version, tensors, metadata)
    return head + bytes((index * 7) % 251 for index in range(size - len(head)))


def service(root, **options):
    options.setdefault("min_size", 1024)
    options.setdefault("margin", 0)
    options.setdefault("chunk", 1024)
    return GGUFModels(root / "dados", **options)


class HeaderTests(OfflineCase):
    def write(self, data, name="m.gguf"):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_a_valid_header_gives_version_and_counts_without_reading_the_rest(self):
        path = self.write(gguf_bytes(version=2, tensors=3, metadata=9))
        self.assertEqual(read_header(path), {"version": 2, "tensors": 3, "metadata": 9})
        self.assertEqual(read_header(self.write(gguf_bytes(version=3)))["version"], 3)

    def test_everything_else_is_refused_with_a_short_message(self):
        cases = (
            gguf_bytes(magic=b"GGUX"),
            gguf_bytes(version=1),
            gguf_bytes(version=4),
            gguf_bytes(tensors=0),
            gguf_bytes(metadata=0),
            gguf_bytes(tensors=gguf_models.MAX_TENSORS + 1),
            gguf_bytes(metadata=gguf_models.MAX_METADATA + 1),
            b"GGUF",
            b"",
            b"<html>" + b"x" * 64,
        )
        for index, data in enumerate(cases):
            with self.assertRaises(GGUFError, msg=str(index)):
                read_header(self.write(data, f"x{index}.gguf"))
        with self.assertRaises(GGUFError):
            read_header(self.root / "nao-existe.gguf")

    def test_names_are_restricted_and_windows_device_names_are_refused(self):
        for good in ("a.gguf", "Qwen2.5-7B_Q4.gguf", "x" * 90 + ".gguf"):
            self.assertEqual(clean_name(good), good)
        for bad in (
            "a.GGUF",
            "a.bin",
            ".gguf",
            "-a.gguf",
            "../a.gguf",
            "a/b.gguf",
            "a\\b.gguf",
            "a b.gguf",
            "con.gguf",
            "NUL.gguf",
            "com1.gguf",
            "lpt9.gguf",
            "x" * 100 + ".gguf",
            "",
            None,
            5,
            "a.gguf\n",
        ):
            with self.assertRaises(GGUFError, msg=str(bad)):
                clean_name(bad)


class ImportTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.source = self.root / "baixados" / "tiny.gguf"
        self.source.parent.mkdir()
        self.data = gguf_bytes()
        self.source.write_bytes(self.data)
        self.models = service(self.root)
        self.addCleanup(self.models.close)

    def review(self, **overrides):
        payload = {"path": str(self.source), **overrides}
        return self.models.prepare("import", payload)

    def apply(self, review, action="import"):
        return self.models(
            proposal("gguf", action, {k: review[k] for k in ("request_id", "payload_hash")})
        )

    def settle(self):
        self.join(self.models)

    def test_a_review_names_the_checks_target_and_effect_and_copies_nothing(self):
        review = self.review()
        preview = review["preview"]
        self.assertEqual(
            (preview["kind"], preview["size"], preview["name"]), ("import", SIZE, "tiny.gguf")
        )
        self.assertEqual(preview["header"], {"version": 3, "tensors": 2, "metadata": 5})
        self.assertEqual(preview["target"], str(self.root / "dados" / "models" / "tiny.gguf"))
        self.assertIn("não é alterado", preview["effect"])
        self.assertIn("Nada é enviado pela rede", preview["effect"])
        self.assertFalse((self.root / "dados" / "models").exists(), "reviewing writes nothing")
        self.assertEqual(self.models.status()["models"], [])
        self.assertEqual(review["expires_in"], 300)

    def test_confirming_copies_in_the_background_hashes_and_verifies(self):
        review = self.review()
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.settle()
        target = self.root / "dados" / "models" / "tiny.gguf"
        self.assertEqual(target.read_bytes(), self.data)
        self.assertEqual(self.source.read_bytes(), self.data, "the original is untouched")
        digest = hashlib.sha256(self.data).hexdigest()
        item = self.models.status()["models"][0]
        self.assertEqual((item["name"], item["size"], item["sha256"]), ("tiny.gguf", SIZE, digest))
        job = self.models.status()["job"]
        self.assertEqual((job["state"], job["copied"], job["total"]), ("done", SIZE, SIZE))
        self.assertEqual(self.models.status()["partials"], [])
        audited = []
        self.models.drain_audit(lambda summary, receipt: audited.append((summary, receipt)))
        self.assertEqual(len(audited), 1)
        self.assertEqual(audited[0][1].state, EffectState.CONFIRMED)
        self.assertTrue(audited[0][1].evidence["state_verified"])
        self.models.drain_audit(lambda *args: audited.append(args))
        self.assertEqual(len(audited), 1, "each receipt is delivered once")

    def test_a_confirmation_is_single_use(self):
        review = self.review()
        self.assertEqual(self.apply(review).state, EffectState.DISPATCHED)
        self.settle()
        again = self.apply(review)
        self.assertEqual(again.state, EffectState.FAILED)
        self.assertTrue(again.evidence["execution_skipped"])

    def test_invalid_sources_are_refused_before_any_review(self):
        (self.root / "ruim.gguf").write_bytes(gguf_bytes(magic=b"NOPE"))
        (self.root / "pequeno.gguf").write_bytes(gguf_bytes(size=100))
        link = self.root / "link.gguf"
        try:
            os.symlink(self.source, link)
        except OSError:
            link = None
        for path in (
            str(self.root / "ruim.gguf"),
            str(self.root / "pequeno.gguf"),
            *([str(link)] if link else []),
            str(self.root / "nao-existe.gguf"),
            str(self.root),
            "relativo/tiny.gguf",
            "",
            " ",
            "a" * 2000,
            "x\0y",
            None,
            5,
        ):
            with self.assertRaises(GGUFError, msg=str(path)[:30]):
                self.models.prepare("import", {"path": path})
        for payload in ({}, {"path": str(self.source), "extra": 1}, {"nome": "x"}):
            with self.assertRaises(GGUFError, msg=str(payload)):
                self.models.prepare("import", payload)
        with self.assertRaises(GGUFError):
            self.models.prepare("copiar", {"path": str(self.source)})
        self.assertEqual(self.models._pending, {})

    def test_route_fields_are_ignored_but_unknown_ones_are_not(self):
        payload = {"action": "import", "project_id": "p", "path": str(self.source)}
        self.assertEqual(self.models.prepare("import", payload)["preview"]["name"], "tiny.gguf")
        with self.assertRaises(GGUFError):
            self.models.prepare("import", {**payload, "surprise": True})

    def test_the_target_name_cannot_collide_or_escape(self):
        self.review(name="outro.gguf")
        for bad in ("../fora.gguf", "a/b.gguf", "con.gguf", "tiny.bin"):
            with self.assertRaises(GGUFError, msg=bad):
                self.review(name=bad)
        self.apply(self.review())
        self.settle()
        for name in ("tiny.gguf", "TINY.GGUF".lower()):
            with self.assertRaises(GGUFError, msg=name):
                self.review(name=name)
        with self.assertRaises(GGUFError):
            self.review(name="Tiny.gguf")

    def test_a_file_already_in_the_models_folder_is_refused(self):
        self.apply(self.review())
        self.settle()
        inside = self.root / "dados" / "models" / "tiny.gguf"
        with self.assertRaisesRegex(GGUFError, "já está na pasta"):
            self.models.prepare("import", {"path": str(inside)})

    def test_not_enough_free_space_is_refused_with_the_numbers(self):
        tight = service(self.root, margin=1 << 60)
        self.addCleanup(tight.close)
        with self.assertRaisesRegex(GGUFError, "Espaço livre insuficiente"):
            tight.prepare("import", {"path": str(self.source)})

    def test_a_source_changed_after_the_review_is_not_copied(self):
        for change in (
            lambda: self.source.write_bytes(gguf_bytes(size=SIZE + 512)),
            lambda: self.source.write_bytes(gguf_bytes(tensors=3)),
            lambda: os.utime(self.source, (1000000000, 1000000000)),
            lambda: self.source.unlink(),
        ):
            review = self.review()
            change()
            receipt = self.apply(review)
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertTrue(receipt.evidence["execution_skipped"])
            self.assertFalse((self.root / "dados" / "models" / "tiny.gguf").exists())
            self.source.write_bytes(self.data)
            os.utime(self.source, (1000000100, 1000000100))
        self.assertIsNone(self.models._thread)

    def test_a_name_that_appears_after_the_review_is_not_overwritten(self):
        review = self.review()
        folder = self.root / "dados" / "models"
        folder.mkdir(parents=True)
        (folder / "tiny.gguf").write_bytes(b"outro conteudo")
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual((folder / "tiny.gguf").read_bytes(), b"outro conteudo")

    def test_review_expiry_discard_and_the_pending_cap(self):
        now = [0.0]
        timed = service(self.root, clock=lambda: now[0])
        self.addCleanup(timed.close)
        review = timed.prepare("import", {"path": str(self.source)})
        now[0] = 301
        self.assertEqual(
            timed(
                proposal("gguf", "import", {k: review[k] for k in ("request_id", "payload_hash")})
            ).state,
            EffectState.FAILED,
        )
        for index in range(3):
            timed.prepare("import", {"path": str(self.source), "name": f"m{index}.gguf"})
        with self.assertRaisesRegex(GGUFError, "Descarte"):
            timed.prepare("import", {"path": str(self.source), "name": "m9.gguf"})
        timed.discard()
        self.assertEqual(timed._pending, {})
        timed.prepare("import", {"path": str(self.source)})

    def test_tampered_review_is_refused(self):
        review = self.review()
        wrong = self.models(
            proposal(
                "gguf", "import", {"request_id": review["request_id"], "payload_hash": "0" * 64}
            )
        )
        self.assertEqual(wrong.state, EffectState.FAILED)
        other = self.models(
            proposal("gguf", "remove", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(
            other.state, EffectState.FAILED, "an import review cannot be run as a removal"
        )
        self.assertEqual(self.models(proposal("outra", "import", {})).state, EffectState.FAILED)


class CancelAndFailureTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.source = self.root / "big.gguf"
        self.data = gguf_bytes(size=64 * 1024)
        self.source.write_bytes(self.data)

    def build(self, **options):
        models = service(self.root, **options)
        self.addCleanup(models.close)
        return models

    def start(self, models):
        review = models.prepare("import", {"path": str(self.source)})
        receipt = models(
            proposal("gguf", "import", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(receipt.state, EffectState.DISPATCHED)

    def test_cancelling_mid_copy_removes_the_partial_file_and_installs_nothing(self):
        gate, reached = threading.Event(), threading.Event()
        models = self.build(chunk=1024)
        original = models._chunk

        class Slow:
            """Stops after the first chunk until the test cancels."""

        real_open = open

        def slow_open(path, mode="r", *args, **kwargs):
            stream = real_open(path, mode, *args, **kwargs)
            if "rb" in mode and str(path) == str(self.source):
                real_read = stream.read
                count = [0]

                class Wrapper:
                    def __getattr__(self, name):
                        return getattr(stream, name)

                    def __enter__(self):
                        stream.__enter__()
                        return self

                    def __exit__(self, *args):
                        return stream.__exit__(*args)

                    def read(self, size=-1):
                        count[0] += 1
                        if count[0] == 2:
                            reached.set()
                            gate.wait(5)
                        return real_read(size)

                return Wrapper()
            return stream

        self.assertEqual(original, 1024)
        from unittest.mock import patch

        with patch("jarvis_core.gguf_models.open", slow_open, create=True):
            self.start(models)
            self.assertTrue(reached.wait(5))
            self.assertEqual(models.status()["job"]["state"], "running")
            with self.assertRaisesRegex(GGUFError, "andamento"):
                models.prepare("import", {"path": str(self.source), "name": "b.gguf"})
            models.discard()
            gate.set()
            self.join(models)
        job = models.status()["job"]
        self.assertEqual(job["state"], "cancelled")
        self.assertEqual(models.status()["models"], [])
        self.assertEqual(models.status()["partials"], [])
        self.assertEqual(list((self.root / "dados" / "models").iterdir()), [])
        audited = []
        models.drain_audit(lambda summary, receipt: audited.append(receipt))
        self.assertEqual([item.state for item in audited], [EffectState.FAILED])

    def test_a_disk_error_leaves_nothing_behind_and_is_failed_not_confirmed(self):
        models = self.build()
        from unittest.mock import patch

        with patch("jarvis_core.gguf_models.os.fsync", side_effect=OSError("disco cheio")):
            self.start(models)
            self.join(models)
        self.assertEqual(models.status()["job"]["state"], "failed")
        self.assertNotIn("disco cheio", models.status()["job"]["message"])
        self.assertEqual(models.status()["models"], [])
        self.assertEqual(models.status()["partials"], [])

    def test_a_copy_whose_header_changed_is_not_installed(self):
        models = self.build()
        from unittest.mock import patch

        real = gguf_models.read_header
        calls = [0]

        def forged(path):
            calls[0] += 1
            if calls[0] >= 3:  # preview, confirm, then the copy
                raise GGUFError("O cabeçalho da cópia não confere.")
            return real(path)

        with patch("jarvis_core.gguf_models.read_header", forged):
            self.start(models)
            self.join(models)
        self.assertEqual(models.status()["job"]["state"], "failed")
        self.assertEqual(models.status()["models"], [])

    def test_closing_stops_a_running_copy(self):
        models = self.build(chunk=256)
        self.start(models)
        models.close()
        self.assertFalse(models._thread.is_alive())
        self.assertEqual(models.status()["models"], [])

    def test_a_project_switch_revokes_reviews_but_not_a_running_copy(self):
        models = self.build()
        review = models.prepare("import", {"path": str(self.source)})
        models.reset()
        receipt = models(
            proposal("gguf", "import", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(receipt.state, EffectState.FAILED)


class RemoveTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.models = service(self.root)
        self.addCleanup(self.models.close)
        self.folder = self.root / "dados" / "models"
        self.folder.mkdir(parents=True)
        (self.folder / "a.gguf").write_bytes(gguf_bytes())
        (self.folder / "a.gguf.sha256").write_text(json.dumps({"sha256": "0" * 64, "size": SIZE}))
        (self.folder / "resto.gguf.part").write_bytes(b"xx")

    def apply(self, review):
        return self.models(
            proposal("gguf", "remove", {k: review[k] for k in ("request_id", "payload_hash")})
        )

    def test_the_listing_shows_models_and_partials_and_ignores_everything_else(self):
        (self.folder / "notas.txt").write_text("x")
        try:
            (self.folder / "link.gguf").symlink_to(self.folder / "a.gguf")
        except OSError:
            pass
        (self.folder / "com1.gguf.sha256").write_text("x")
        status = self.models.status()
        self.assertEqual([item["name"] for item in status["models"]], ["a.gguf"])
        self.assertEqual(status["partials"], ["resto.gguf.part"])
        self.assertEqual(status["models"][0]["sha256"], "0" * 64)

    def test_a_sha256_note_that_no_longer_matches_the_size_is_not_shown(self):
        (self.folder / "a.gguf.sha256").write_text(
            json.dumps({"sha256": "0" * 64, "size": SIZE + 1})
        )
        self.assertIsNone(self.models.status()["models"][0]["sha256"])
        (self.folder / "a.gguf.sha256").write_text("não é json")
        self.assertIsNone(self.models.status()["models"][0]["sha256"])

    def test_removing_a_model_deletes_it_and_its_note_after_review(self):
        review = self.models.prepare("remove", {"name": "a.gguf"})
        self.assertIn("não tem desfazer", review["preview"]["effect"])
        self.assertTrue((self.folder / "a.gguf").exists(), "reviewing deletes nothing")
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertTrue(receipt.evidence["state_verified"])
        self.assertFalse((self.folder / "a.gguf").exists())
        self.assertFalse((self.folder / "a.gguf.sha256").exists())
        self.assertEqual(self.apply(review).state, EffectState.FAILED, "single use")

    def test_a_partial_can_be_removed_and_only_a_listed_name(self):
        receipt = self.apply(self.models.prepare("remove", {"name": "resto.gguf.part"}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertFalse((self.folder / "resto.gguf.part").exists())
        for bad in (
            "nao-existe.gguf",
            "../a.gguf",
            "con.gguf",
            "outro.gguf.part",
            None,
            5,
            "a.gguf.part",
        ):
            with self.assertRaises(GGUFError, msg=str(bad)):
                self.models.prepare("remove", {"name": bad})
        with self.assertRaises(GGUFError):
            self.models.prepare("remove", {"name": "a.gguf", "extra": 1})

    def test_a_model_changed_after_the_review_is_not_deleted(self):
        review = self.models.prepare("remove", {"name": "a.gguf"})
        (self.folder / "a.gguf").write_bytes(gguf_bytes(size=SIZE + 100))
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence["execution_skipped"])
        self.assertTrue((self.folder / "a.gguf").exists())

    def test_a_failure_while_deleting_is_uncertain_and_never_repeated(self):
        from unittest.mock import patch

        review = self.models.prepare("remove", {"name": "a.gguf"})
        with patch("pathlib.Path.unlink", side_effect=OSError("em uso")):
            receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertNotIn("em uso", receipt.message)


class APITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.source = self.root / "tiny.gguf"
        self.source.write_bytes(gguf_bytes())
        self.models = service(self.root)
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("gguf", CapabilityState.READY))
        self.runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("gguf", self.models)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = LocalApiServer(
            self.runtime,
            registry,
            gguf=self.models,
            backups=LocalBackupService(self.root),
            projects=self.projects,
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=True, raw=False):
        body = None
        if payload is not None:
            body = json.dumps(
                payload if raw else {**payload, "project_id": self.root.name}
            ).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + self.server.token
        try:
            with urlopen(
                Request(self.server.url + path, data=body, headers=headers), timeout=5
            ) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def approval(self):
        code, review = self.request("/v1/gguf/preview", {"path": str(self.source)})
        self.assertEqual(code, 200, review)
        code, approval = self.request(
            "/v1/gguf/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        self.assertEqual(code, 201, approval)
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_status_needs_the_token_and_lists_models(self):
        self.assertEqual(self.request("/v1/gguf", token=False)[0], 401)
        code, status = self.request("/v1/gguf")
        self.assertEqual((code, status["models"], status["job"]["state"]), (200, [], "idle"))

    def test_the_default_action_is_import_and_bad_input_is_a_422_with_the_capability_key(self):
        code, body = self.request("/v1/gguf/preview", {"path": str(self.root / "nao-existe.gguf")})
        self.assertEqual((code, body["error"]), (422, "invalid_gguf_review"))
        self.assertTrue(body["message"])

    def test_confirming_over_http_starts_the_copy_and_status_reports_it(self):
        code, receipt = self.confirm(self.approval())
        self.assertEqual(code, 200, receipt)
        self.assertEqual(receipt["state"], "dispatched")
        self.join(self.models)
        status = self.request("/v1/gguf")[1]
        self.assertEqual([item["name"] for item in status["models"]], ["tiny.gguf"])
        self.assertEqual(status["job"]["state"], "done")

    def test_a_project_switch_revokes_a_pending_approval(self):
        approval = self.approval()
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertFalse((self.root / "dados" / "models" / "tiny.gguf").exists())

    def test_discard_revokes_the_approval_and_returns_its_message(self):
        approval = self.approval()
        code, body = self.request("/v1/gguf/discard", {})
        self.assertEqual(code, 200)
        self.assertIn("descartadas", body["message"])
        self.assertGreaterEqual(self.confirm(approval)[0], 400)


URL = "https://huggingface.co/org/repo/resolve/main/tiny.gguf?download=true&sig=SECRET"


def serving(body, host="huggingface.co", total=None):
    """A fake ``fetch``: streams ``body`` like the real downloader would."""
    calls = []

    def fetch(url, write, *, cancel, max_size, on_start=None):
        calls.append(url)
        if on_start:
            on_start(len(body) if total is None else total, host)
        for index in range(0, len(body), 1024):
            if cancel.is_set():
                raise InterruptedError()
            write(body[index : index + 1024])
        return {"size": len(body), "host": host, "hops": 0}

    fetch.calls = calls
    return fetch


class DownloadServiceTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.body = gguf_bytes(size=4096)

    def build(self, fetch=None, **options):
        models = service(self.root, fetch=fetch or serving(self.body), **options)
        self.addCleanup(models.close)
        return models

    def run_download(self, models, **payload):
        review = models.prepare("download", {"url": URL, **payload})
        receipt = models(
            proposal("gguf", "download", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        return review, receipt

    def finished(self, models):
        self.join(models)
        out = []
        models.drain_audit(lambda summary, receipt: out.append((summary, receipt)))
        return out

    def test_the_review_shows_host_path_and_effect_hides_the_query_and_touches_no_network(self):
        fetch = serving(self.body)
        models = self.build(fetch)
        review = models.prepare("download", {"url": URL})
        preview = review["preview"]
        self.assertEqual(
            (preview["kind"], preview["host"], preview["name"], preview["has_query"]),
            ("download", "huggingface.co", "tiny.gguf", True),
        )
        self.assertEqual(preview["path"], "/org/repo/resolve/main/tiny.gguf")
        self.assertIn("redirecionar", preview["effect"])
        self.assertIn("Sem SHA-256 esperado", preview["effect"])
        self.assertNotIn("SECRET", json.dumps(preview))
        summary = models.summary({k: review[k] for k in ("request_id", "payload_hash")})
        self.assertNotIn("SECRET", summary)
        self.assertIn("huggingface.co", summary)
        self.assertEqual(fetch.calls, [])
        self.assertFalse((self.root / "dados" / "models").exists())

    def test_confirming_downloads_in_the_background_and_verifies_the_result(self):
        fetch = serving(self.body)
        models = self.build(fetch)
        _, receipt = self.run_download(models)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        done = self.finished(models)
        self.assertEqual(fetch.calls, [URL])
        target = self.root / "dados" / "models" / "tiny.gguf"
        self.assertEqual(target.read_bytes(), self.body)
        digest = hashlib.sha256(self.body).hexdigest()
        self.assertEqual(models.status()["models"][0]["sha256"], digest)
        job = models.status()["job"]
        self.assertEqual(
            (job["state"], job["kind"], job["host"], job["copied"]),
            ("done", "download", "huggingface.co", len(self.body)),
        )
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0][1].state, EffectState.CONFIRMED)
        self.assertIn("huggingface.co", done[0][1].message)
        self.assertEqual(done[0][0], "Modelos GGUF: baixar tiny.gguf")
        self.assertNotIn("SECRET", done[0][0] + done[0][1].message)
        self.assertEqual(models.status()["partials"], [])

    def test_a_matching_expected_sha256_is_reported_and_a_mismatch_installs_nothing(self):
        digest = hashlib.sha256(self.body).hexdigest()
        models = self.build()
        self.run_download(models, sha256=digest.upper())
        done = self.finished(models)
        self.assertEqual(done[0][1].state, EffectState.CONFIRMED)
        self.assertIn("Conferido com o SHA-256 informado", done[0][1].message)
        other = self.build()
        (self.root / "dados" / "models" / "tiny.gguf").unlink()
        review, _ = self.run_download(other, name="outro.gguf", sha256="0" * 64)
        self.assertIn("será comparado", review["preview"]["effect"])
        done = self.finished(other)
        self.assertEqual(done[0][1].state, EffectState.FAILED)
        self.assertIn("não confere com o informado", done[0][1].message)
        self.assertFalse((self.root / "dados" / "models" / "outro.gguf").exists())
        self.assertEqual(other.status()["partials"], [])

    def test_a_body_that_is_not_gguf_or_too_small_is_dropped(self):
        for body, fragment in (
            (b"<html>" + b"x" * 3000, "cabeçalho"),
            (gguf_bytes(size=512), "tamanho"),
        ):
            models = service(
                self.root / str(len(body)), fetch=serving(body, total=len(body) + 4096)
            )
            self.addCleanup(models.close)
            self.run_download(models)
            done = self.finished(models)
            self.assertEqual(done[0][1].state, EffectState.FAILED, fragment)
            self.assertEqual(models.status()["models"], [])
            self.assertEqual(models.status()["partials"], [])

    def test_provider_errors_disk_errors_and_free_space_are_short_failures_with_no_leftovers(self):
        from unittest.mock import patch

        from jarvis_core.gguf_download import DownloadError

        def not_found(url, write, **options):
            raise DownloadError("A fonte respondeu HTTP 404.")

        models = self.build(not_found)
        self.run_download(models)
        done = self.finished(models)
        self.assertEqual(
            (done[0][1].state, done[0][1].message),
            (EffectState.FAILED, "A fonte respondeu HTTP 404."),
        )

        disk = self.build()
        with patch("jarvis_core.gguf_models.os.fsync", side_effect=OSError("/dev/sda secret")):
            self.run_download(disk, name="b.gguf")
            done = self.finished(disk)
        self.assertEqual(done[0][1].state, EffectState.FAILED)
        self.assertNotIn("secret", done[0][1].message)

        small = self.build()
        review = small.prepare("download", {"url": URL, "name": "c.gguf"})
        small._free = lambda: 10
        receipt = small(
            proposal("gguf", "download", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        done = self.finished(small)
        self.assertIn("Espaço livre insuficiente", done[0][1].message)
        for item in (models, disk, small):
            self.assertEqual(item.status()["partials"], [])
            self.assertEqual(item.status()["models"], [])

    def test_cancelling_a_download_removes_the_partial_file(self):
        started = threading.Event()

        def waiting(url, write, *, cancel, max_size, on_start=None):
            on_start(8192, "huggingface.co")
            write(self.body[:1024])
            started.set()
            if not cancel.wait(5):
                raise AssertionError("never cancelled")
            raise InterruptedError()

        models = self.build(waiting)
        self.run_download(models)
        self.assertTrue(started.wait(5))
        self.assertEqual(models.status()["job"]["state"], "running")
        with self.assertRaisesRegex(GGUFError, "andamento"):
            models.prepare("download", {"url": URL, "name": "x.gguf"})
        models.discard()
        done = self.finished(models)
        self.assertEqual(models.status()["job"]["state"], "cancelled")
        self.assertEqual(done[0][1].state, EffectState.FAILED)
        self.assertIn("cancelado", done[0][1].message)
        self.assertEqual(list((self.root / "dados" / "models").iterdir()), [])

    def test_prepare_refuses_bad_urls_hashes_names_and_collisions_before_any_review(self):
        models = self.build()
        for payload in (
            {"url": "http://huggingface.co/a.gguf"},
            {"url": "https://user:pw@huggingface.co/a.gguf"},
            {"url": "https://127.0.0.1/a.gguf"},
            {"url": ""},
            {"url": None},
            {},
            {"url": "https://huggingface.co/a.bin"},
            {"url": "https://huggingface.co/"},
            {"url": URL, "sha256": "xyz"},
            {"url": URL, "sha256": "a" * 63},
            {"url": URL, "sha256": 5},
            {"url": URL, "name": "../x.gguf"},
            {"url": URL, "name": "con.gguf"},
            {"url": URL, "extra": 1},
        ):
            with self.assertRaises(GGUFError, msg=str(payload)[:50]):
                models.prepare("download", payload)
        self.assertEqual(models._pending, {})
        self.assertEqual(
            models.prepare("download", {"url": "https://h.example.com/a.bin", "name": "ok.gguf"})[
                "preview"
            ]["name"],
            "ok.gguf",
        )
        self.run_download(models)
        self.finished(models)
        for name in ("tiny.gguf", "TINY.GGUF".lower()):
            with self.assertRaisesRegex(GGUFError, "Já existe"):
                models.prepare("download", {"url": URL, "name": name})
        tight = service(self.root / "t", fetch=serving(self.body), margin=1 << 60)
        self.addCleanup(tight.close)
        with self.assertRaisesRegex(GGUFError, "Espaço livre insuficiente"):
            tight.prepare("download", {"url": URL})

    def test_a_confirmation_is_single_use_and_a_name_taken_meanwhile_is_not_overwritten(self):
        fetch = serving(self.body)
        models = self.build(fetch)
        review, first = self.run_download(models)
        self.finished(models)
        again = models(
            proposal("gguf", "download", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(again.state, EffectState.FAILED)
        self.assertEqual(len(fetch.calls), 1)
        other = self.build(serving(self.body))
        pending = other.prepare("download", {"url": URL, "name": "novo.gguf"})
        folder = self.root / "dados" / "models"
        (folder / "novo.gguf").write_bytes(b"outro")
        receipt = other(
            proposal("gguf", "download", {k: pending[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual((folder / "novo.gguf").read_bytes(), b"outro")

    def test_end_to_end_through_the_real_downloader_and_a_hugging_face_style_chain(self):
        from functools import partial

        from jarvis_core.gguf_download import download
        from test_gguf_download import FakeResponse, Network, redirect

        cdn = "https://us.aws.cdn.hf.co/xet-bridge-us/abc/def?sig=SECRET"
        network = Network(
            {
                ("huggingface.co", "/org/repo/resolve/main/tiny.gguf"): redirect(
                    "/org/repo/moved/tiny.gguf", 307
                ),
                ("huggingface.co", "/org/repo/moved/tiny.gguf"): redirect(cdn),
                ("us.aws.cdn.hf.co", "/xet-bridge-us/abc/def?sig=SECRET"): FakeResponse(
                    200, {"Content-Length": str(len(self.body))}, self.body
                ),
            }
        )
        models = self.build(partial(download, connect=network.connect, resolve=network.resolve))
        review = models.prepare(
            "download", {"url": "https://huggingface.co/org/repo/resolve/main/tiny.gguf"}
        )
        receipt = models(
            proposal("gguf", "download", {k: review[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        done = self.finished(models)
        self.assertEqual(done[0][1].state, EffectState.CONFIRMED)
        self.assertIn("us.aws.cdn.hf.co", done[0][1].message)
        self.assertNotIn("SECRET", done[0][1].message)
        self.assertEqual((self.root / "dados" / "models" / "tiny.gguf").read_bytes(), self.body)
        self.assertEqual(
            network.connected, ["huggingface.co", "huggingface.co", "us.aws.cdn.hf.co"]
        )


class DownloadAPITests(APITests):
    """The same HTTP surface, for the download action (no network: only reviews)."""

    def test_the_download_review_is_a_200_and_bad_addresses_are_422(self):
        code, review = self.request("/v1/gguf/preview", {"action": "download", "url": URL})
        self.assertEqual((code, review["preview"]["kind"]), (200, "download"))
        self.assertNotIn("SECRET", json.dumps(review))
        for url in (
            "http://huggingface.co/a.gguf",
            "https://127.0.0.1/a.gguf",
            "https://huggingface.co/a.bin",
        ):
            code, body = self.request("/v1/gguf/preview", {"action": "download", "url": url})
            self.assertEqual((code, body["error"]), (422, "invalid_gguf_review"), url)
