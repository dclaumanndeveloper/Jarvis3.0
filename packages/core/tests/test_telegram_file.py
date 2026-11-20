"""Sending one reviewed file: strict path checks, exact bytes, no secrets, no bulk."""

import io
import json
import shutil
import socket
import tempfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from jarvis_core import telegram_file, telegram_worker
from jarvis_core.receipts import EffectState
from jarvis_core.telegram import TelegramError, run_telegram_worker
from regression_helpers import OfflineCase
from test_telegram import CHAT, TOKEN, FakeVault, TelegramCase


class FileCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.files = Path(tempfile.mkdtemp(prefix="jarvis-files-"))
        self.addCleanup(shutil.rmtree, self.files, True)
        self.addCleanup(telegram_worker._STATE.update, applied=False)

    def make(self, name="relatorio.txt", content=b"conteudo de teste", folder=None):
        directory = folder or self.files
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        path.write_bytes(content)
        return path


class PathChecks(FileCase):
    def refuses(self, value, fragment=""):
        with self.assertRaises(ValueError, msg=value) as caught:
            telegram_file.check_path(value, self.root)
        self.assertIn(fragment, str(caught.exception))

    def test_a_plain_document_is_accepted_with_exact_facts(self):
        path = self.make(content=b"abc")
        data, facts = telegram_file.read_checked(str(path), self.root)
        self.assertEqual(data, b"abc")
        self.assertEqual((facts["name"], facts["size"]), ("relatorio.txt", 3))
        self.assertEqual(
            facts["sha256"], "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )

    def test_malformed_relative_and_traversing_paths_are_refused(self):
        for value in ("", "   ", None, 7, "relatorio.txt", "a\0b.txt", "x" * 501, "/tmp/a\n.txt"):
            self.refuses(value)
        self.make()
        self.refuses(str(self.files / "sub" / ".." / "relatorio.txt"), "links")
        self.refuses(str(self.files / "naoexiste.txt"), "exista")
        self.refuses(str(self.files), "arquivo comum")

    def test_links_are_refused_for_the_file_and_for_its_folders(self):
        target = self.make()
        link = self.files / "atalho.txt"
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.refuses(str(link), "links")
        folder = self.files / "real"
        self.make("a.txt", folder=folder)
        (self.files / "pasta").symlink_to(folder, target_is_directory=True)
        self.refuses(str(self.files / "pasta" / "a.txt"), "links")

    def test_the_jarvis_data_folder_is_never_sent(self):
        inside = self.make("nota.txt", folder=self.root)
        self.refuses(str(inside), "pasta de dados")
        deeper = self.make("a.txt", folder=self.root / "notes")
        self.refuses(str(deeper), "pasta de dados")

    def test_only_plain_document_and_image_types_are_allowed(self):
        for name in (
            "a.exe",
            "a.sh",
            "a.py",
            "a.db",
            "a.sqlite3",
            "a.json",
            "semextensao",
            "a.txt.exe",
        ):
            self.refuses(str(self.make(name)), "Tipo")
        for name in ("a.PDF", "b.png", "c.jpeg", "d.docx", "e.zip", "f.md"):
            self.assertEqual(telegram_file.check_path(str(self.make(name)), self.root).name, name)

    def test_names_that_look_like_secrets_are_refused(self):
        for name in (
            ".env.txt",
            "id_rsa.txt",
            "minha-senha.txt",
            "Password.pdf",
            "api_key.txt",
            "token.md",
        ):
            self.refuses(str(self.make(name)), "segredo")
        hidden = self.make("ok.txt", folder=self.files / "secrets")
        self.refuses(str(hidden), "segredo")

    def test_empty_and_oversized_files_are_refused_at_the_exact_limit(self):
        with self.assertRaises(ValueError) as caught:
            telegram_file.read_checked(str(self.make("vazio.txt", b"")), self.root)
        self.assertIn("vazio", str(caught.exception))
        limit = telegram_file.MAX_BYTES
        self.make("justo.txt", b"x" * limit)
        self.assertEqual(
            telegram_file.read_checked(str(self.files / "justo.txt"), self.root)[1]["size"], limit
        )
        self.make("grande.txt", b"x" * (limit + 1))
        with self.assertRaises(ValueError):
            telegram_file.read_checked(str(self.files / "grande.txt"), self.root)


class WorkerTests(FileCase):
    def setUp(self):
        super().setUp()
        self.vault, self.uploads = FakeVault(), []
        telegram_worker.operate(
            {"workspace": str(self.root), "action": "save", "token": TOKEN, "chat_id": CHAT},
            vault=self.vault,
            http=lambda *a: {"is_bot": True},
        )
        telegram_worker._STATE["applied"] = False
        self.path = self.make(content=b"conteudo revisado")
        _, self.facts = telegram_file.read_checked(str(self.path), self.root)

    def upload(self, token, chat_id, name, data):
        self.uploads.append((token, chat_id, name, data))
        return {"message_id": 9, "document": {"file_name": name}}

    def send(self, **override):
        value = {
            "workspace": str(self.root),
            "action": "send_document",
            "path": str(self.path),
            "sha256": self.facts["sha256"],
            **override,
        }
        return telegram_worker.operate(value, vault=self.vault, upload=self.upload)

    def test_the_reviewed_bytes_are_uploaded_once_to_the_configured_chat(self):
        result = self.send()
        self.assertEqual(result, {"ok": True, "message_id": 9, "chat": "…4321"})
        self.assertEqual(self.uploads, [(TOKEN, CHAT, "relatorio.txt", b"conteudo revisado")])
        self.assertNotIn(TOKEN, json.dumps(result))

    def test_a_file_changed_after_the_review_is_refused_before_any_upload(self):
        self.path.write_bytes(b"outro conteudo")
        with self.assertRaises(telegram_worker.Refused) as caught:
            self.send()
        self.assertEqual(caught.exception.reason, "changed")
        self.assertEqual(self.uploads, [])
        self.assertIs(telegram_worker._STATE["applied"], False)

    def test_a_removed_or_now_forbidden_file_is_refused(self):
        self.path.unlink()
        with self.assertRaises(telegram_worker.Refused):
            self.send()
        inside = self.make("nota.txt", folder=self.root)
        with self.assertRaises(telegram_worker.Refused):
            self.send(path=str(inside), sha256=self.facts["sha256"])
        self.assertEqual(self.uploads, [])

    def test_malformed_requests_and_missing_connections_upload_nothing(self):
        for override in ({"sha256": "abc"}, {"sha256": "A" * 64}, {"sha256": 5}):
            with self.assertRaises(ValueError):
                self.send(**override)
        with self.assertRaises(ValueError):
            telegram_worker.operate(
                {"workspace": str(self.root), "action": "send_document", "path": str(self.path)},
                vault=self.vault,
                upload=self.upload,
            )
        self.vault.items.clear()
        with self.assertRaises(telegram_worker.Refused):
            self.send()
        self.assertEqual(self.uploads, [])

    def test_a_reply_without_a_document_is_an_incident_not_a_confirmation(self):
        self.upload = lambda *a: {"message_id": 9}
        with self.assertRaises(OSError):
            self.send()
        self.assertIs(telegram_worker._STATE["applied"], True)

    def test_a_definite_refusal_clears_the_applied_flag(self):
        def refuse(*a):
            raise telegram_worker.Refused("rejected")

        self.upload = refuse
        with self.assertRaises(telegram_worker.Refused):
            self.send()
        self.assertIs(telegram_worker._STATE["applied"], False)


class UploadLayer(OfflineCase):
    class Opener:
        def __init__(self, outcome):
            self.outcome, self.requests = outcome, []

        def open(self, request, timeout):
            self.requests.append((request.full_url, request.headers, request.data, timeout))
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return io.BytesIO(self.outcome)

    def run_upload(self, outcome, name="a.txt", data=b"DADOS"):
        opener = self.Opener(outcome)
        return opener, telegram_worker.send_document(TOKEN, CHAT, name, data, opener=opener)

    def test_a_single_multipart_post_to_the_fixed_host(self):
        ok = json.dumps({"ok": True, "result": {"message_id": 3, "document": {}}}).encode()
        opener, result = self.run_upload(ok)
        self.assertEqual(result["message_id"], 3)
        url, headers, body, timeout = opener.requests[0]
        self.assertEqual(url, f"https://api.telegram.org/bot{TOKEN}/sendDocument")
        boundary = headers["Content-type"].split("boundary=")[1]
        self.assertTrue(body.startswith(f"--{boundary}".encode()))
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))
        self.assertIn(b'name="chat_id"\r\n\r\n' + CHAT.encode(), body)
        self.assertIn(b"DADOS", body)
        self.assertEqual(body.count(b"Content-Disposition"), 3)
        self.assertEqual(timeout, 40)

    def test_file_names_cannot_inject_headers_or_fields(self):
        ok = json.dumps({"ok": True, "result": {"message_id": 3, "document": {}}}).encode()
        opener, _ = self.run_upload(ok, name='a"\r\nX-Evil: 1\r\n\r\n;/b.txt')
        body = opener.requests[0][2]
        self.assertEqual(body.count(b"Content-Disposition"), 3)
        self.assertNotIn(b"\r\nX-Evil", body)
        self.assertIn(b'filename="aX-Evil: 1b.txt"', body)

    def test_failures_are_classified_like_the_other_calls(self):
        for outcome, expected in (
            (HTTPError("u", 400, "x", {}, io.BytesIO(b"{}")), telegram_worker.Refused),
            (HTTPError("u", 413, "x", {}, io.BytesIO(b"{}")), telegram_worker.Refused),
            (URLError(socket.gaierror()), telegram_worker.Refused),
            (HTTPError("u", 429, "x", {}, io.BytesIO(b"{}")), OSError),
            (HTTPError("u", 502, "x", {}, io.BytesIO(b"{}")), OSError),
            (URLError(TimeoutError()), OSError),
            (b'{"ok": false}', OSError),
            (b"[]", OSError),
        ):
            with self.assertRaises(expected, msg=outcome):
                self.run_upload(outcome)


class ServiceTests(TelegramCase, FileCase):
    def setUp(self):
        super().setUp()
        self.connect()

    def review(self, path):
        return self.telegram.prepare("send_file", {"path": str(path)})

    def test_the_review_shows_the_exact_file_and_nothing_is_read_or_sent_before_confirmation(self):
        path = self.make(content=b"dados reais")
        before = len(self.bot.calls)
        review = self.review(path)
        preview = review["preview"]
        self.assertEqual(preview["file"]["name"], "relatorio.txt")
        self.assertEqual(preview["file"]["size"], 11)
        self.assertEqual(len(preview["file"]["sha256"]), 64)
        for phrase in ("CONTEÚDO", "5 MB", "SHA-256", "nada é enviado"):
            self.assertIn(phrase, preview["effect"])
        self.assertEqual(len(self.bot.calls), before)
        self.assertNotIn("dados reais", json.dumps(review))

    def test_a_confirmed_send_records_only_size_and_a_hash_prefix(self):
        path = self.make(content=b"dados reais", name="Contrato-Cliente.pdf")
        review = self.review(path)
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(receipt.evidence["kind"], "send_file")
        self.assertEqual(receipt.evidence["size"], 11)
        self.assertEqual(len(receipt.evidence["sha256"]), 12)
        everything = json.dumps(dict(receipt.evidence)) + receipt.message
        for private in ("Contrato", str(self.files), "dados reais"):
            self.assertNotIn(private, everything)
        self.assertEqual(self.bot.calls[-1]["action"], "send_document")
        self.assertEqual(self.apply(review).state, EffectState.FAILED)

    def test_invalid_paths_fail_at_review_time(self):
        for value in (None, "x.txt", str(self.files / "nada.txt"), str(self.make("a.exe"))):
            with self.assertRaises(ValueError, msg=value):
                self.telegram.prepare("send_file", {"path": value})

    def test_a_refusal_fails_without_effect_and_a_timeout_is_uncertain(self):
        review = self.review(self.make())
        self.bot.failure, self.bot.reason = False, "changed"
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("mudou", receipt.message)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        review = self.review(self.make())
        self.bot.failure, self.bot.reason = True, None
        self.assertEqual(self.apply(review).state, EffectState.UNCERTAIN)

    def test_with_the_real_worker_a_swapped_file_is_never_uploaded(self):
        vault, uploads = FakeVault(), []
        telegram_worker.operate(
            {"workspace": self.workspace_str(), "action": "save", "token": TOKEN, "chat_id": CHAT},
            vault=vault,
            http=lambda *a: {"is_bot": True},
        )

        def worker(value):
            try:
                return telegram_worker.operate(
                    value,
                    vault=vault,
                    upload=lambda *a: uploads.append(a) or {"message_id": 5, "document": {}},
                )
            except telegram_worker.Refused as refused:
                raise TelegramError(False, refused.reason) from None

        self.telegram._worker = worker
        path = self.make(content=b"versao revisada")
        review = self.review(path)
        path.write_bytes(b"versao trocada")
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(uploads, [])
        review = self.review(path)
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        self.assertEqual(uploads[0][3], b"versao trocada")

    def workspace_str(self):
        return str(self.root)


class DeadlineTests(OfflineCase):
    class Child:
        returncode = 0

        def __init__(self):
            self.timeouts = []

        def communicate(self, input=None, timeout=None):
            self.timeouts.append(timeout)
            return b'{"ok": true}', b""

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    def test_an_upload_gets_a_longer_deadline_than_the_other_operations(self):
        deadlines = {}
        for action in ("send_document", "send", "probe"):
            child = self.Child()
            with patch("jarvis_core.telegram.subprocess.Popen", return_value=child):
                run_telegram_worker({"workspace": str(self.root), "action": action})
            deadlines[action] = child.timeouts[0]
        self.assertEqual(deadlines, {"send_document": 60, "send": 15, "probe": 15})
