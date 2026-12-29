import io
import json
import socket
from dataclasses import asdict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jarvis_core import telegram_worker
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.telegram import TEST_TEXT, Telegram, TelegramError, run_telegram_worker
from regression_helpers import OfflineCase, proposal

TOKEN = "123456789:" + "A" * 35
CHAT = "987654321"


class FakeVault:
    def __init__(self):
        self.items = {}

    def get_password(self, service, user):
        return self.items.get((service, user))

    def set_password(self, service, user, value):
        self.items[(service, user)] = value

    def delete_password(self, service, user):
        del self.items[(service, user)]


class FakeBot:
    """Synthetic worker: no vault, token or network is touched."""

    def __init__(self):
        self.calls, self.failure, self.reason, self.connected = [], None, None, False

    def __call__(self, value):
        self.calls.append(dict(value))
        if self.failure is not None:
            raise TelegramError(self.failure, self.reason)
        action = value["action"]
        if action == "save":
            self.connected = True
        if action == "forget":
            self.connected = False
        if action in {"send", "send_document"}:
            if not self.connected:
                raise TelegramError(False, "absent")
            return {"ok": True, "message_id": 42, "chat": "…4321"}
        return {"ok": True, "connected": self.connected, "chat": "…4321" if self.connected else ""}


class FakeProductivity:
    """Mirrors only the real ``snapshot`` contract; ``read`` is the raw file and has no digest."""

    def __init__(self, digest="Resumo local: 2 pendências abertas."):
        self.digest = digest

    def snapshot(self):
        return {"digest": self.digest}


def registry(*ready):
    result = CapabilityRegistry()
    for name in ready:
        result.publish(CapabilityStatus(name, CapabilityState.READY))
    return result


class TelegramCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = registry("telegram")
        self.bot, self.productivity = FakeBot(), FakeProductivity()
        self.telegram = Telegram(self.root, self.registry, self.productivity, worker=self.bot)

    def apply(self, review):
        return self.telegram(
            proposal(
                "telegram",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )

    def connect(self):
        return self.apply(self.telegram.prepare("connect", {"token": TOKEN, "chat_id": CHAT}))


class TelegramServiceTests(TelegramCase):
    def test_nothing_runs_before_an_explicit_check_or_confirmation(self):
        self.assertEqual(self.telegram.status()["connection"], "unknown")
        review = self.telegram.prepare("connect", {"token": " " + TOKEN + " ", "chat_id": CHAT})
        self.assertEqual(review["preview"]["token"], "…AAAA")
        self.assertEqual(review["preview"]["chat"], "…4321")
        self.assertNotIn(TOKEN, json.dumps(review))
        self.assertNotIn(TOKEN, self.telegram.summary(review))
        self.assertEqual(self.bot.calls, [])
        self.assertEqual(self.telegram.check()["connection"], "absent")
        self.assertEqual(self.bot.calls, [{"workspace": str(self.root), "action": "probe"}])

    def test_connect_send_and_disconnect_are_single_use_and_confirmed(self):
        review = self.telegram.prepare("connect", {"token": TOKEN, "chat_id": CHAT})
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertNotIn(TOKEN, json.dumps(dict(receipt.evidence)) + receipt.message)
        self.assertEqual(self.bot.calls[-1]["token"], TOKEN)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        status = self.telegram.status()
        self.assertEqual(
            (status["connection"], status["chat"], status["pending"]), ("connected", "…4321", 0)
        )
        self.assertEqual(status["auto"]["state"], "idle")
        self.assertFalse(status["auto"]["armed"])
        review = self.telegram.prepare("send_briefing", {})
        self.assertEqual(review["preview"]["text"], self.productivity.digest)
        # The reviewed text is what goes out, even if the local summary changes meanwhile.
        self.productivity.digest = "Outro resumo"
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(receipt.evidence["message_id"], 42)
        self.assertEqual(self.bot.calls[-1]["text"], "Resumo local: 2 pendências abertas.")
        self.assertNotIn("pendências", json.dumps(dict(receipt.evidence)))
        review = self.telegram.prepare("send_test", {})
        self.assertEqual(review["preview"]["text"], TEST_TEXT)
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        self.assertEqual(
            self.apply(self.telegram.prepare("disconnect", {})).state, EffectState.CONFIRMED
        )
        self.assertEqual(self.telegram.status()["connection"], "absent")
        self.assertEqual(len(self.bot.calls), 4)

    def test_briefing_comes_from_the_real_productivity_hub(self):
        hub = ProductivityHub(self.root, LocalTaskExecutor(self.root / "tasks"))
        self.assertNotIn("digest", hub.read())
        telegram = Telegram(self.root, self.registry, hub, worker=self.bot)
        review = telegram.prepare("send_briefing", {})
        self.assertTrue(review["preview"]["text"].startswith("Resumo do projeto"))
        self.assertIn("Caixa de entrada: 0 pendência(s).", review["preview"]["text"])
        self.bot.connected = True
        receipt = telegram(
            proposal(
                "telegram",
                "apply",
                {key: review[key] for key in ("request_id", "payload_hash")},
            )
        )
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(self.bot.calls[-1]["text"], review["preview"]["text"])

    def test_refusals_fail_without_effect_and_interruptions_are_uncertain(self):
        review = self.telegram.prepare("send_test", {})
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("Conexão ausente", receipt.message)
        for reason, text in (("rejected", "recusou"), ("vault", "Cofre"), ("offline", "Sem conexão")):
            self.bot.failure, self.bot.reason = False, reason
            receipt = self.connect()
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertIs(receipt.evidence["execution_skipped"], True)
            self.assertIn(text, receipt.message)
        self.bot.failure = True
        for action, payload in (("connect", {"token": TOKEN, "chat_id": CHAT}), ("send_test", {})):
            receipt = self.apply(self.telegram.prepare(action, payload))
            self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.bot.failure = None
        malformed = Telegram(
            self.root, self.registry, self.productivity, worker=lambda value: {"ok": True}
        )
        review = malformed.prepare("send_test", {})
        self.assertEqual(
            malformed(proposal("telegram", "apply", {k: review[k] for k in ("request_id", "payload_hash")})).state,
            EffectState.UNCERTAIN,
        )

    def test_invalid_reviews_expiry_discard_and_limits(self):
        for action, payload in (
            ("connect", {"token": "curto", "chat_id": CHAT}),
            ("connect", {"token": TOKEN, "chat_id": "@canal"}),
            ("connect", {"token": TOKEN}),
            ("send", {}),
            ("send_message", {"text": "livre"}),
            ("send_briefing", None),
        ):
            with self.assertRaises(ValueError, msg=action):
                self.telegram.prepare(action, payload)
        for digest in ("", "   ", "x" * 4097, None):
            self.productivity.digest = digest
            with self.assertRaises(ValueError):
                self.telegram.prepare("send_briefing", {})
        review = self.telegram.prepare("connect", {"token": TOKEN, "chat_id": CHAT})
        tampered = {"request_id": review["request_id"], "payload_hash": "0" * 64}
        self.assertEqual(self.telegram(proposal("telegram", "apply", tampered)).state, EffectState.FAILED)
        self.telegram.discard()
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        for _ in range(5):
            self.telegram.prepare("send_test", {})
        with self.assertRaises(ValueError):
            self.telegram.prepare("send_test", {})
        self.telegram._pending[next(iter(self.telegram._pending))]["expires"] = 0
        expiring = self.telegram.prepare("send_test", {})
        self.telegram._pending[expiring["request_id"]]["expires"] = 0
        self.assertEqual(self.apply(expiring).state, EffectState.FAILED)
        self.registry.publish(CapabilityStatus("telegram", CapabilityState.DISABLED))
        with self.assertRaises(ValueError):
            self.telegram.prepare("send_test", {})
        with self.assertRaises(ValueError):
            self.telegram.check()
        self.assertEqual(self.telegram(proposal("notes", "apply", {})).state, EffectState.FAILED)
        self.assertEqual(self.bot.calls, [])


class TelegramWorkerTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.requests = FakeVault(), []
        self.base = {"workspace": str(self.root)}

    def http(self, token, method, payload):
        self.requests.append((token, method, payload))
        return {"is_bot": True} if method == "getMe" else {"message_id": 7}

    def run_worker(self, value, http=None):
        return telegram_worker.operate({**self.base, **value}, vault=self.vault, http=http or self.http)

    def test_token_is_validated_stored_only_in_the_vault_and_never_returned(self):
        self.assertEqual(self.run_worker({"action": "probe"}), {"ok": True, "connected": False, "chat": ""})
        result = self.run_worker({"action": "save", "token": TOKEN, "chat_id": CHAT})
        self.assertEqual(result, {"ok": True, "connected": True, "chat": "…4321"})
        self.assertEqual(self.requests, [(TOKEN, "getMe", {})])
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertEqual(len(self.vault.items), 1)
        self.assertFalse(any(self.root.iterdir()))
        result = self.run_worker({"action": "send", "text": "Olá"})
        self.assertEqual(result, {"ok": True, "message_id": 7, "chat": "…4321"})
        self.assertEqual(
            self.requests[-1],
            (TOKEN, "sendMessage", {"chat_id": CHAT, "text": "Olá", "disable_web_page_preview": True}),
        )
        other = telegram_worker.operate(
            {"workspace": str(self.root / "outro"), "action": "probe"}, vault=self.vault
        )
        self.assertFalse(other["connected"])
        self.assertFalse(self.run_worker({"action": "forget"})["connected"])
        self.assertEqual(self.vault.items, {})
        self.assertFalse(self.run_worker({"action": "forget"})["connected"])

    def test_rejected_token_is_not_stored_and_absent_connection_sends_nothing(self):
        def rejected(token, method, payload):
            raise telegram_worker.Refused("rejected")

        with self.assertRaises(telegram_worker.Refused):
            self.run_worker({"action": "save", "token": TOKEN, "chat_id": CHAT}, rejected)
        self.assertEqual(self.vault.items, {})
        self.assertIs(telegram_worker._STATE["applied"], False)
        with self.assertRaises(telegram_worker.Refused) as raised:
            self.run_worker({"action": "send", "text": "Olá"})
        self.assertEqual(raised.exception.reason, "absent")
        self.assertEqual(self.requests, [])
        self.vault.set_password(telegram_worker.service(self.root), "bot", "{corrompido")
        with self.assertRaises(telegram_worker.Refused) as raised:
            self.run_worker({"action": "send", "text": "Olá"})
        self.assertEqual(raised.exception.reason, "vault")
        for value in (
            {"action": "save", "token": TOKEN, "chat_id": "@canal"},
            {"action": "save", "token": "x", "chat_id": CHAT},
            {"action": "send", "text": ""},
            {"action": "send", "text": "x" * 4097},
            {"action": "send", "text": "Olá", "chat_id": "1"},
            {"action": "send", "text": "Olá", "token": TOKEN},
            {"action": "getUpdates"},
            {"action": "probe", "extra": 1},
        ):
            with self.assertRaises(ValueError, msg=value):
                self.run_worker(value)
        self.assertEqual(self.requests, [])

    def test_http_layer_uses_one_fixed_host_and_classifies_failures(self):
        class Opener:
            def __init__(self, outcome):
                self.outcome, self.requests = outcome, []

            def open(self, request, timeout):
                self.requests.append((request.full_url, request.get_method(), request.data, timeout))
                if isinstance(self.outcome, Exception):
                    raise self.outcome
                return io.BytesIO(self.outcome)

        opener = Opener(json.dumps({"ok": True, "result": {"message_id": 3}}).encode())
        self.assertEqual(
            telegram_worker.call(TOKEN, "sendMessage", {"text": "x"}, opener=opener), {"message_id": 3}
        )
        url, method, body, timeout = opener.requests[0]
        self.assertEqual(url, f"https://api.telegram.org/bot{TOKEN}/sendMessage")
        self.assertEqual((method, json.loads(body), timeout), ("POST", {"text": "x"}, 8))
        for outcome, expected in (
            (HTTPError("u", 401, "x", {}, io.BytesIO(b"{}")), telegram_worker.Refused),
            (HTTPError("u", 400, "x", {}, io.BytesIO(b"{}")), telegram_worker.Refused),
            (URLError(socket.gaierror()), telegram_worker.Refused),
            (HTTPError("u", 429, "x", {}, io.BytesIO(b"{}")), OSError),
            (HTTPError("u", 502, "x", {}, io.BytesIO(b"{}")), OSError),
            (URLError(TimeoutError()), OSError),
            (b'{"ok": false}', OSError),
            (b'{"ok": true, "result": []}', OSError),
        ):
            with self.assertRaises(expected, msg=outcome):
                telegram_worker.call(TOKEN, "getMe", {}, opener=Opener(outcome))
        for method in ("setWebhook", "../getMe"):  # getFile: nota de voz; deleteMessage: 16.3
            with self.assertRaises(ValueError):
                telegram_worker.call(TOKEN, method, {}, opener=opener)

    def test_child_process_answers_through_the_protocol_without_network(self):
        # Malformed requests are refused before the vault or the network is reached.
        for value in ({"action": "send"}, {"workspace": str(self.root), "action": "getUpdates"}):
            with self.assertRaises(TelegramError) as raised:
                run_telegram_worker(value)
            self.assertIs(raised.exception.applied, False)


class TelegramAPITests(TelegramCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("telegram", self.telegram)
        self.server = LocalApiServer(self.runtime, self.registry, telegram=self.telegram)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, project=None):
        project = self.root.name if project is None else project
        request = Request(
            self.server.url + path + ("" if payload is not None else f"?project_id={project}"),
            data=None if payload is None else json.dumps({"project_id": project, **payload}).encode(),
            headers={"Authorization": "Bearer " + self.server.token, "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def propose(self, action, payload=None):
        status, review = self.request("/v1/telegram/preview", {"action": action, **(payload or {})})
        self.assertEqual(status, 200, review)
        status, approval = self.request(
            "/v1/telegram/proposals",
            {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
        )
        self.assertEqual(status, 201, approval)
        return review, approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_reviewed_flow_keeps_the_token_out_of_responses_history_and_audit(self):
        self.assertEqual(self.request("/v1/telegram")[1]["connection"], "unknown")
        review, approval = self.propose("connect", {"token": TOKEN, "chat_id": CHAT})
        self.assertEqual(self.bot.calls, [])
        status, receipt = self.confirm(approval)
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertNotEqual(self.confirm(approval)[0], 200)
        review, approval = self.propose("send_briefing")
        self.assertEqual(review["preview"]["text"], self.productivity.digest)
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")
        self.assertEqual(self.request("/v1/telegram")[1]["connection"], "connected")
        everything = json.dumps(
            [review, approval, receipt]
            + [asdict(entry) for entry in self.runtime.recent_activity(100)]
            + [asdict(message) for message in self.runtime.recent_messages(100)]
        )
        self.assertNotIn(TOKEN, everything)
        self.assertNotIn(CHAT, everything)
        self.assertNotIn("pendências", json.dumps([asdict(e) for e in self.runtime.recent_activity(100)]))

    def test_wrong_project_invalid_reviews_and_discard_never_send(self):
        self.assertEqual(self.request("/v1/telegram", project="outro")[0], 409)
        self.assertEqual(
            self.request("/v1/telegram/preview", {"action": "send_test"}, project="outro")[0], 409
        )
        status, body = self.request("/v1/telegram/preview", {"action": "connect", "token": "x", "chat_id": CHAT})
        self.assertEqual(status, 422)
        self.assertIn("Token", body["message"])
        self.assertEqual(
            self.request("/v1/telegram/proposals", {"request_id": "nada", "payload_hash": "0" * 64})[0], 422
        )
        _, approval = self.propose("send_test")
        self.assertEqual(self.request("/v1/telegram/discard", {})[0], 200)
        self.assertNotEqual(self.confirm(approval)[0], 200)
        status, state = self.request("/v1/telegram/check", {})
        self.assertEqual((status, state["connection"]), (200, "absent"))
        self.assertEqual([call["action"] for call in self.bot.calls], ["probe"])
        without = LocalApiServer(self.runtime, self.registry)
        without.start()
        self.addCleanup(without.stop)
        request = Request(
            without.url + f"/v1/telegram?project_id={self.root.name}",
            headers={"Authorization": "Bearer " + without.token},
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        with raised.exception:
            self.assertEqual(raised.exception.code, 503)
