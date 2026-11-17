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
        self.sessions, self.current, self.control, self.reason = None, "", None, None

    def __call__(self, value):
        self.calls.append(dict(value))
        if self.failure is not None:
            raise MediaError(self.failure, self.reason)
        if value["action"] in {"key", "open_search"}:
            return {"ok": True, "events": 2}
        if value["action"] == "sessions":
            if self.sessions is None:
                raise MediaError(False, "unavailable")
            return {"ok": True, "sessions": self.sessions, "current_app_id": self.current}
        if value["action"] == "session":
            return {"ok": True, **self.control}
        if value["action"] == "set_volume":
            self.volume = value["level"] // self.quantize * self.quantize
        if value["action"] == "set_mute":
            self.muted = value["muted"]
        return {"ok": True, "volume": self.volume, "muted": self.muted}

    @property
    def writes(self):
        return [call for call in self.calls if call["action"] not in {"status", "sessions"}]


def session(app_id, state="Playing", title="Faixa de teste"):
    return {"app_id": app_id, "title": title, "state": state}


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


class MediaSessionTests(OfflineCase):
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

    def test_session_receipts_follow_the_observation(self):
        request = proposal("media", "session", {"command": "pause", "app_id": "Player.exe"})
        for control, state in (
            ({"accepted": True, "observed": True, "state": "Paused"}, EffectState.CONFIRMED),
            ({"accepted": True, "observed": False, "state": "Playing"}, EffectState.DISPATCHED),
            ({"accepted": False, "observed": False, "state": "Playing"}, EffectState.FAILED),
            ({"accepted": True, "observed": "yes", "state": "Paused"}, EffectState.UNCERTAIN),
            ({"accepted": True, "observed": True, "state": "Exploded"}, EffectState.UNCERTAIN),
        ):
            self.endpoint.control = control
            receipt = self.media(request)
            self.assertEqual(receipt.state, state, control)
            self.assertNotIn("title", receipt.evidence)
        self.endpoint.failure, self.endpoint.reason = False, "missing"
        receipt = self.media(request)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("não está mais ativa", receipt.message)
        self.endpoint.failure = True
        self.assertEqual(self.media(request).state, EffectState.UNCERTAIN)
        for parameters in (
            {"command": "stop", "app_id": "Player.exe"},
            {"command": "pause", "app_id": ""},
            {"command": "pause", "app_id": "a\nb"},
            {"command": "pause"},
        ):
            self.assertEqual(
                self.media(proposal("media", "session", parameters)).state, EffectState.FAILED
            )
        self.assertEqual(len(self.endpoint.calls), 7)

    def test_listing_is_bounded_and_read_only(self):
        self.endpoint.sessions = [session("Spotify.exe"), session("chrome", "Paused", "")]
        outcome = self.commands.prepare("sessões de mídia")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("Spotify.exe — Faixa de teste · Playing", outcome["message"])
        self.assertIn("chrome — sem título · Paused", outcome["message"])
        self.endpoint.sessions = []
        self.assertIn("Nenhuma sessão ativa", self.commands.prepare("o que está tocando?")["message"])
        for broken in (
            [{"app_id": "x", "title": "t", "state": "Dancing"}],
            [{"app_id": "x" * 513, "title": "t", "state": None}],
            [session("x")] * 33,
            "Spotify",
        ):
            self.endpoint.sessions = broken
            self.assertEqual(self.commands.prepare("sessões de mídia")["routing"], "clarification")
        self.assertEqual(self.endpoint.writes, [])

    def test_playback_binds_to_the_single_or_current_session_seen_at_review(self):
        self.endpoint.sessions = [session("Spotify.exe")]
        self.endpoint.control = {"accepted": True, "observed": True, "state": "Paused"}
        outcome = self.commands.prepare("pausar música")
        self.assertEqual(
            outcome["review"]["data"],
            {
                "operation": "Pausar a sessão de mídia",
                "app_id": "Spotify.exe",
                "title": "Faixa de teste",
                "state": "Playing",
            },
        )
        self.assertEqual(self.endpoint.writes, [])
        # Another player appearing later does not change the reviewed target.
        self.endpoint.sessions = [session("chrome"), session("Spotify.exe")]
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(
            self.endpoint.writes,
            [{"action": "session", "command": "pause", "app_id": "Spotify.exe"}],
        )
        self.endpoint.current = "chrome"
        outcome = self.commands.prepare("próxima faixa")
        self.assertEqual(outcome["review"]["data"]["app_id"], "chrome")
        self.endpoint.control = {"accepted": True, "observed": False, "state": "Playing"}
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)

    def test_ambiguous_named_and_already_satisfied_targets(self):
        self.endpoint.sessions = [session("Spotify.exe"), session("chrome", "Paused")]
        outcome = self.commands.prepare("pausar música")
        self.assertEqual(outcome["routing"], "clarification")
        self.assertIn("Spotify.exe; chrome", outcome["message"])
        outcome = self.commands.prepare("retomar música em Chrome")
        self.assertEqual(outcome["review"]["data"]["app_id"], "chrome")
        self.assertEqual(outcome["review"]["data"]["operation"], "Retomar a sessão de mídia")
        outcome = self.commands.prepare("pausar música no chrome")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("já está pausada", outcome["message"])
        for text in ("pausar música em vlc", "faixa anterior em e"):
            self.assertEqual(self.commands.prepare(text)["routing"], "clarification", text)
        self.endpoint.sessions = []
        self.assertEqual(self.commands.prepare("pausar música em vlc")["routing"], "clarification")
        self.assertEqual(self.endpoint.writes, [])

    def test_without_sessions_playback_falls_back_to_an_unverified_key(self):
        for sessions in (None, []):
            self.endpoint.sessions = sessions
            outcome = self.commands.prepare("retomar música")
            self.assertEqual(outcome["review"]["action"], "key")
            self.assertEqual(outcome["review"]["data"]["key"], "play_pause")
            self.assertIn("Nenhuma sessão", outcome["review"]["data"]["effect"])
        self.endpoint.sessions = [session("Spotify.exe")]
        outcome = self.commands.prepare("alternar reprodução")
        self.assertEqual(outcome["review"]["action"], "key")
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)

    def test_play_title_only_opens_a_reviewed_search_and_stays_dispatched(self):
        for text, query in (
            ("tocar música Hey Jude", "Hey Jude"),
            ("Jarvis, toque a música  Águas de Março.", "Águas de Março"),
            ("reproduzir vídeo aula de Rust", "aula de Rust"),
            ("tocar jazz suave no youtube", "jazz suave"),
            ("toque a música Clube da Esquina no YouTube!", "Clube da Esquina"),
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["review"]["action"], "open_search", text)
            self.assertEqual(outcome["review"]["data"]["query"], query)
        self.assertEqual(self.endpoint.calls, [])
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertNotIn("Clube", json.dumps(dict(receipt.evidence)))
        self.assertEqual(
            self.endpoint.calls, [{"action": "open_search", "query": "Clube da Esquina"}]
        )
        for text in ("tocar violão é difícil?", "toque no assunto", "tocar"):
            self.assertFalse(self.commands.recognizes(text), text)
        long = self.commands.prepare("tocar música " + "a" * 201)
        self.assertEqual(long["routing"], "clarification")
        for parameters in ({"query": ""}, {"query": "a\nb"}, {"query": "a" * 201}, {"url": "x"}):
            self.assertEqual(
                self.media(proposal("media", "open_search", parameters)).state, EffectState.FAILED
            )


class MediaWorkerTests(OfflineCase):
    def test_session_bridge_output_is_validated_before_use(self):
        before = {"app_id": "Player", "title": "A", "state": "Playing", "position": 40, "duration": 200}
        paused = {**before, "state": "Paused"}
        skipped = {"app_id": "Player", "title": "B", "state": "Playing", "position": 1, "duration": 180}
        self.assertTrue(media_worker.effect_observed("pause", before, paused))
        self.assertFalse(media_worker.effect_observed("play", before, paused))
        self.assertTrue(media_worker.effect_observed("next", before, skipped))
        self.assertFalse(media_worker.effect_observed("next", before, {**before, "title": "B"}))
        self.assertFalse(media_worker.effect_observed("pause", before, {**paused, "app_id": "Other"}))
        result = media_worker.decode_control(
            "pause", "player", {"ok": True, "accepted": True, "before": before, "after": paused}
        )
        self.assertEqual(result, {"ok": True, "accepted": True, "observed": True, "state": "Paused"})
        refused = {"ok": True, "accepted": False, "before": before, "after": before}
        self.assertFalse(media_worker.decode_control("pause", "Player", refused)["observed"])
        with self.assertRaises(media_worker.Refused) as raised:
            media_worker.decode_control(
                "pause", "Player", {"ok": False, "attempted": False, "reason": "missing"}
            )
        self.assertEqual(raised.exception.reason, "missing")
        for value in (
            {"ok": False, "attempted": True, "reason": "unavailable"},
            {"ok": False},
            {"ok": True, "accepted": True, "before": before, "after": {**paused, "app_id": "Other"}},
            {"ok": True, "accepted": "yes", "before": before, "after": paused},
            {"ok": True, "accepted": True, "before": {**before, "app_id": "Other"}, "after": paused},
            None,
        ):
            with self.assertRaises(ValueError):
                media_worker.decode_control("pause", "Player", value)
        listing = media_worker.decode_sessions(
            {
                "ok": True,
                "current_app_id": "Player",
                "sessions": [{"app_id": "Player", "title": "A\x1b[2J" + "x" * 300, "state": "Odd"}],
            }
        )
        self.assertEqual(listing["sessions"][0]["state"], None)
        self.assertEqual(len(listing["sessions"][0]["title"]), 160)
        self.assertNotIn("\x1b", listing["sessions"][0]["title"])
        for value in (
            {"ok": True, "sessions": [{"app_id": ""}], "current_app_id": ""},
            {"ok": True, "sessions": [{}] * 33, "current_app_id": ""},
            {"ok": True, "sessions": [], "current_app_id": 5},
        ):
            with self.assertRaises(ValueError):
                media_worker.decode_sessions(value)
        with self.assertRaises(media_worker.Refused):
            media_worker.decode_sessions({"ok": False})

    def test_worker_revalidates_every_request(self):
        for value in (
            {"action": "status"},
            {"action": "set_volume", "level": 0},
            {"action": "set_mute", "muted": False},
            {"action": "key", "key": "previous"},
            {"action": "sessions"},
            {"action": "session", "command": "next", "app_id": "Spotify.exe"},
            {"action": "open_search", "query": "Hey Jude"},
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
            {"action": "session", "command": "list", "app_id": "x"},
            {"action": "session", "command": "pause", "app_id": "x", "script": "y"},
            {"action": "session", "command": "pause", "app_id": " x"},
            {"action": "open_search", "query": "a\r\nb"},
            {"action": "open_search", "query": "x", "url": "https://example.com"},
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
            # The ported PowerShell bridge is exercised for listing only.
            try:
                listing = run_media_worker({"action": "sessions"})
            except MediaError as error:
                self.assertIs(error.applied, False)
            else:
                self.assertIsInstance(listing["sessions"], list)
            return
        for value in (
            {"action": "status"},
            {"action": "set_volume", "level": 5},
            {"action": "sessions"},
            {"action": "session", "command": "pause", "app_id": "Player"},
            {"action": "open_search", "query": "teste"},
        ):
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
        # Reviewing may read the current state (for undo); it never writes to the device.
        self.assertEqual(self.endpoint.writes, [])
        self.assertTrue(all(call["action"] == "status" for call in self.endpoint.calls))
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
        # Reviewing may read the current state (for undo); it never writes to the device.
        self.assertEqual(self.endpoint.writes, [])
        self.assertTrue(all(call["action"] == "status" for call in self.endpoint.calls))
        status, receipt = self.finish(result, "confirm")
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertEqual(self.finish(result, "confirm")[0], 422)
        self.assertEqual(self.endpoint.writes, [{"action": "set_volume", "level": 25}])
        self.assertIn("confirmado", self.runtime.recent_messages()[-1].content)

    def test_discard_and_dispatched_key_do_not_claim_an_effect(self):
        _, result = self.request("/v1/turns", {"text": "silencie o som"})
        self.assertEqual(self.finish(result, "discard")[0], 200)
        self.assertEqual(self.finish(result, "confirm")[0], 422)
        # Reviewing may read the current state (for undo); it never writes to the device.
        self.assertEqual(self.endpoint.writes, [])
        self.assertTrue(all(call["action"] == "status" for call in self.endpoint.calls))
        _, result = self.request("/v1/turns", {"text": "próxima faixa"})
        status, receipt = self.finish(result, "confirm")
        self.assertEqual((status, receipt["state"]), (200, "dispatched"))
        self.assertIn("ainda não confirmado", self.runtime.recent_messages()[-1].content)
