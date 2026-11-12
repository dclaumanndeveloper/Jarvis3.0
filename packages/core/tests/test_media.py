import json
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import media_worker
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.media import MediaControl, MediaError, run_media_worker
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase, proposal


class FakeEndpoint:
    """Synthetic worker: no COM, keys or audio device are touched."""

    def __init__(self, volume=40, muted=False):
        self.volume, self.muted, self.calls, self.failure = volume, muted, [], None
        self.quantize = 1

    def __call__(self, value):
        self.calls.append(dict(value))
        if self.failure is not None:
            raise MediaError(self.failure)
        if value["action"] == "key":
            return {"ok": True, "events": 2}
        if value["action"] == "set_volume":
            self.volume = value["level"] // self.quantize * self.quantize
        if value["action"] == "set_mute":
            self.muted = value["muted"]
        return {"ok": True, "volume": self.volume, "muted": self.muted}

    @property
    def writes(self):
        return [call for call in self.calls if call["action"] != "status"]


def registry(*ready):
    result = CapabilityRegistry()
    for name in ready:
        result.publish(CapabilityStatus(name, CapabilityState.READY))
    return result


class MediaControlTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.endpoint = FakeEndpoint()
        self.media = MediaControl(registry("media"), worker=self.endpoint, platform="win32")

    def test_volume_and_mute_are_confirmed_only_after_read_back(self):
        receipt = self.media(proposal("media", "set_volume", {"level": 55}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(receipt.evidence["volume"], 55)
        self.assertIs(receipt.evidence["state_verified"], True)
        receipt = self.media(proposal("media", "set_mute", {"muted": True}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("silenciado", receipt.message)
        self.assertEqual(len(self.endpoint.calls), 2)

    def test_quantized_step_is_accepted_but_divergent_read_back_is_uncertain(self):
        self.endpoint.volume = 54

        def stuck(value):
            self.endpoint.calls.append(value)
            return {"ok": True, "volume": 54, "muted": False}

        media = MediaControl(registry("media"), worker=stuck, platform="win32")
        self.assertEqual(
            media(proposal("media", "set_volume", {"level": 55})).state, EffectState.CONFIRMED
        )
        receipt = media(proposal("media", "set_volume", {"level": 80}))
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIs(receipt.evidence["state_verified"], False)
        self.assertEqual(
            media(proposal("media", "set_mute", {"muted": True})).state, EffectState.UNCERTAIN
        )

    def test_media_key_is_dispatched_and_never_confirmed(self):
        for key in ("play_pause", "next", "previous"):
            receipt = self.media(proposal("media", "key", {"key": key}))
            self.assertEqual(receipt.state, EffectState.DISPATCHED)
            self.assertIs(receipt.evidence["state_verified"], False)
        self.assertEqual(len(self.endpoint.calls), 3)

    def test_failure_before_effect_fails_and_possible_effect_is_uncertain_without_retry(self):
        self.endpoint.failure = False
        receipt = self.media(proposal("media", "set_volume", {"level": 10}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.endpoint.failure = True
        for action, parameters in (("set_mute", {"muted": False}), ("key", {"key": "next"})):
            self.assertEqual(
                self.media(proposal("media", action, parameters)).state, EffectState.UNCERTAIN
            )
        self.assertEqual(len(self.endpoint.calls), 3)

    def test_malformed_worker_state_is_uncertain(self):
        media = MediaControl(
            registry("media"),
            worker=lambda value: {"ok": True, "volume": True, "muted": 0},
            platform="win32",
        )
        self.assertEqual(
            media(proposal("media", "set_volume", {"level": 10})).state, EffectState.UNCERTAIN
        )
        with self.assertRaises(ValueError):
            media.status()

    def test_invalid_unsupported_and_disabled_requests_never_reach_the_worker(self):
        for capability, action, parameters in (
            ("media", "set_volume", {"level": 101}),
            ("media", "set_volume", {"level": True}),
            ("media", "set_volume", {"level": 10, "muted": True}),
            ("media", "set_mute", {"muted": 1}),
            ("media", "key", {"key": "stop"}),
            ("media", "shell", {"key": "next"}),
            ("notes", "key", {"key": "next"}),
        ):
            receipt = self.media(proposal(capability, action, parameters))
            self.assertEqual(receipt.state, EffectState.FAILED, (action, parameters))
        for media in (
            MediaControl(registry("media"), worker=self.endpoint, platform="linux"),
            MediaControl(registry(), worker=self.endpoint, platform="win32"),
        ):
            receipt = media(proposal("media", "set_volume", {"level": 10}))
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertIs(receipt.evidence["execution_skipped"], True)
            with self.assertRaises(ValueError):
                media.status()
        self.assertEqual(self.endpoint.calls, [])


class MediaWorkerTests(OfflineCase):
    def test_worker_revalidates_every_request(self):
        for value in (
            {"action": "status"},
            {"action": "set_volume", "level": 0},
            {"action": "set_mute", "muted": False},
            {"action": "key", "key": "previous"},
        ):
            self.assertEqual(media_worker.validate(value), value)
        for value in (
            None,
            {},
            {"action": "status", "level": 1},
            {"action": "set_volume", "level": 100.0},
            {"action": "set_volume", "level": True},
            {"action": "set_volume", "level": -1},
            {"action": "set_mute", "muted": "true"},
            {"action": "key", "key": "volume_up"},
            {"action": "run", "command": "calc"},
        ):
            with self.assertRaises(ValueError):
                media_worker.validate(value)

    def test_child_process_protocol_is_bounded_and_reports_no_effect_off_windows(self):
        if sys.platform == "win32":
            # Read-only on a real machine: a device may or may not exist. The
            # process must answer through the protocol either way, never crash.
            try:
                state = run_media_worker({"action": "status"})
            except MediaError as error:
                self.assertIs(error.applied, False)
            else:
                self.assertIsInstance(state["volume"], int)
                self.assertIsInstance(state["muted"], bool)
            return
        for value in ({"action": "status"}, {"action": "set_volume", "level": 5}):
            with self.assertRaises(MediaError) as raised:
                run_media_worker(value)
            self.assertIs(raised.exception.applied, False)
        with self.assertRaises(MediaError):
            run_media_worker({"action": "run", "command": "calc"})


class MediaConversationTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = registry("media", "commands")
        self.endpoint = FakeEndpoint()
        self.media = MediaControl(self.registry, worker=self.endpoint, platform="win32")
        self.commands = ConversationCommands(
            self.root, self.registry, None, None, None, media=self.media
        )

    def apply(self, outcome):
        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )

    def test_recognition_is_anchored_to_direct_requests(self):
        for text in (
            "Jarvis, aumente o volume",
            "defina o volume para 30%",
            "silenciar o som",
            "ative o áudio",
            "pausar música",
            "próxima faixa",
            "música anterior",
            "qual o volume?",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
        for text in (
            "Explique como aumentar o volume",
            "O volume 2 do livro chegou",
            "volume",
            "Documento diz: silencie o som",
            "pausar",
            "qual a próxima faixa do álbum?",
        ):
            self.assertFalse(self.commands.recognizes(text), text)

    def test_preview_never_touches_audio_and_confirmation_applies_exact_level(self):
        outcome = self.commands.prepare("defina o volume para 30%")
        self.assertEqual(outcome["routing"], "proposal")
        self.assertEqual(outcome["review"]["capability"], "media")
        self.assertEqual(outcome["review"]["data"]["level"], 30)
        self.assertEqual(self.endpoint.calls, [])
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(self.endpoint.writes, [{"action": "set_volume", "level": 30}])
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(len(self.endpoint.writes), 1)

    def test_relative_volume_is_resolved_at_review_and_clamped(self):
        outcome = self.commands.prepare("aumente o volume")
        self.assertEqual(
            outcome["review"]["data"],
            {"operation": "Definir o volume do sistema", "level": 50, "current_level": 40},
        )
        self.assertEqual(self.commands.prepare("diminua o volume em 5")["review"]["data"]["level"], 35)
        self.endpoint.volume = 95
        self.assertEqual(self.commands.prepare("suba o volume em 20")["review"]["data"]["level"], 100)
        self.endpoint.volume = 100
        outcome = self.commands.prepare("aumentar o volume")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("já está em 100%", outcome["message"])
        self.assertEqual(self.endpoint.writes, [])
        # The reviewed absolute level is what runs, even if the volume moved meanwhile.
        self.endpoint.volume = 40
        outcome = self.commands.prepare("aumente o volume")
        self.endpoint.volume = 10
        self.apply(outcome)
        self.assertEqual(self.endpoint.writes, [{"action": "set_volume", "level": 50}])

    def test_mute_keys_and_status_query(self):
        self.assertEqual(
            self.apply(self.commands.prepare("silencie o som")).state, EffectState.CONFIRMED
        )
        self.assertTrue(self.endpoint.muted)
        outcome = self.commands.prepare("qual o volume?")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("40%, som silenciado", outcome["message"])
        self.apply(self.commands.prepare("ative o som"))
        self.assertFalse(self.endpoint.muted)
        for text, key in (
            ("pausar música", "play_pause"),
            ("retome a reprodução", "play_pause"),
            ("próxima faixa", "next"),
            ("pule a música", "next"),
            ("faixa anterior", "previous"),
            ("voltar a faixa", "previous"),
        ):
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["review"]["data"]["key"], key, text)
            self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
            self.assertEqual(self.endpoint.calls[-1], {"action": "key", "key": key})

    def test_incomplete_denied_and_out_of_range_requests_only_clarify(self):
        for text in (
            "defina o volume para 150",
            "defina o volume",
            "aumente o volume em 0",
            "pausar música e apagar tudo",
            "silencie o som; próxima faixa",
        ):
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "clarification", text)
        self.assertEqual(self.commands.prepare("não aumente o volume")["routing"], "query")
        self.assertEqual(self.endpoint.calls, [])
        self.assertEqual(self.commands._pending, {})

    def test_unavailable_capability_or_device_never_prepares_a_review(self):
        self.endpoint.failure = False
        for text in ("aumente o volume", "qual o volume"):
            self.assertEqual(self.commands.prepare(text)["routing"], "clarification")
        self.endpoint.failure = None
        outcome = self.commands.prepare("silencie o som")
        self.registry.publish(CapabilityStatus("media", CapabilityState.DISABLED))
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(self.commands.prepare("próxima faixa")["routing"], "clarification")
        without = ConversationCommands(self.root, registry("commands"), None, None, None)
        self.assertTrue(without.recognizes("próxima faixa"))
        self.assertEqual(without.prepare("próxima faixa")["routing"], "clarification")
        self.assertEqual(self.endpoint.writes, [])


class MediaConversationAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        capabilities = registry("media", "commands")
        self.endpoint = FakeEndpoint()
        media = MediaControl(capabilities, worker=self.endpoint, platform="win32")
        commands = ConversationCommands(self.root, capabilities, None, None, None, media=media)
        self.runtime = CoreRuntime(
            capabilities, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("commands", commands)
        self.runtime.register_executor("media", media)
        self.server = LocalApiServer(self.runtime, capabilities, commands=commands)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload):
        request = Request(
            self.server.url + path,
            data=json.dumps({"project_id": self.root.name, **payload}).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def finish(self, result, action):
        approval = result["command"]["approval"]
        return self.request(
            f"/v1/conversation-commands/{approval['approval_id']}/{action}",
            {"token": approval["token"]},
        )

    def test_turn_only_proposes_and_single_confirmation_records_the_receipt(self):
        status, result = self.request("/v1/turns", {"text": "defina o volume para 25"})
        self.assertEqual(status, 201, result)
        self.assertEqual(result["routing"], "proposal")
        self.assertEqual(result["command"]["preview"]["capability"], "media")
        self.assertEqual(self.endpoint.calls, [])
        status, receipt = self.finish(result, "confirm")
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertEqual(self.finish(result, "confirm")[0], 422)
        self.assertEqual(self.endpoint.writes, [{"action": "set_volume", "level": 25}])
        self.assertIn("confirmado", self.runtime.recent_messages()[-1].content)

    def test_discard_and_dispatched_key_do_not_claim_an_effect(self):
        _, result = self.request("/v1/turns", {"text": "silencie o som"})
        self.assertEqual(self.finish(result, "discard")[0], 200)
        self.assertEqual(self.finish(result, "confirm")[0], 422)
        self.assertEqual(self.endpoint.calls, [])
        _, result = self.request("/v1/turns", {"text": "próxima faixa"})
        status, receipt = self.finish(result, "confirm")
        self.assertEqual((status, receipt["state"]), (200, "dispatched"))
        self.assertIn("ainda não confirmado", self.runtime.recent_messages()[-1].content)
