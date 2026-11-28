"""Autonomia nos painéis do Telegram e dos calendários (nível 2): desligados por padrão."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.autonomy import Autonomy
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase
from test_telegram import TelegramCase
from test_telegram_groups import GroupBot


class TelegramPanelAutonomyTests(TelegramCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.telegram._worker = GroupBot(self.bot)
        self.connect()
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("telegram", self.telegram)
        self.autonomy = Autonomy(self.root / "profile")
        self.server = LocalApiServer(
            self.runtime, self.registry, telegram=self.telegram, autonomy=self.autonomy
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None):
        joiner = "&" if "?" in path else "?"
        query = "" if payload is not None else f"{joiner}project_id={self.root.name}"
        body = None if payload is None else {"project_id": self.root.name, **payload}
        request = Request(
            self.server.url + path + query,
            data=None if body is None else json.dumps(body).encode(),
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

    def propose(self, action, payload):
        status, review = self.request("/v1/telegram/preview", {"action": action, **payload})
        self.assertEqual(status, 200, review)
        status, approval = self.request(
            "/v1/telegram/proposals",
            {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
        )
        self.assertEqual(status, 201, approval)
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def sends(self):
        return [call for call in self.bot.calls if call["action"] in {"send", "send_document"}]

    def test_group_off_by_default_keeps_the_click(self):
        approval = self.propose("send_text", {"text": "Chego às 19h"})
        self.assertEqual(
            (approval["autonomy"]["auto"], approval["autonomy"]["reason"]), (False, "group_off")
        )
        self.assertEqual(self.sends(), [])
        status, receipt = self.confirm(approval)
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertEqual(self.autonomy.snapshot()["ledger"], [])

    def test_group_on_releases_the_send_with_record_and_history(self):
        self.autonomy.update({"groups": {"telegram": True}})
        approval = self.propose("send_text", {"text": "Chego às 19h"})
        self.assertTrue(approval["autonomy"]["auto"], approval)
        self.assertEqual(
            (approval["autonomy"]["level"], approval["autonomy"]["group"]), (2, "telegram")
        )
        status, receipt = self.confirm(approval)
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertEqual(len(self.sends()), 1)
        ledger = self.autonomy.snapshot()["ledger"]
        self.assertEqual(
            [(item["capability"], item["action"]) for item in ledger], [("telegram", "send_text")]
        )
        self.assertNotIn("Chego", json.dumps(ledger))
        status, history = self.request("/v1/history?days=1&zone=UTC&origin=autonomy")
        self.assertEqual(status, 200, history)
        self.assertEqual(len(history["entries"]), 1)

    def test_level_three_operations_never_skip_the_click(self):
        self.autonomy.update({"groups": {"telegram": True}})
        approval = self.propose("send_briefing", {})
        self.assertEqual(
            (approval["autonomy"]["auto"], approval["autonomy"]["reason"]), (False, "level_3")
        )

    def test_stop_between_review_and_run_cancels_without_sending(self):
        self.autonomy.update({"groups": {"telegram": True}})
        approval = self.propose("send_text", {"text": "Vou atrasar"})
        self.assertTrue(approval["autonomy"]["auto"])
        self.request("/v1/autonomy/stop", {})
        status, error = self.confirm(approval)
        self.assertEqual((status, error["error"]), (409, "autonomy_changed"))
        self.assertEqual(self.sends(), [])
        # The cancelled approval cannot be replayed afterwards either.
        self.assertNotEqual(self.confirm(approval)[0], 200)

    def test_cap_reached_falls_back_to_the_click(self):
        self.autonomy.update({"groups": {"telegram": True}, "caps": {"telegram": 1}})
        first = self.propose("send_text", {"text": "um"})
        self.assertTrue(first["autonomy"]["auto"])
        second = self.propose("send_text", {"text": "dois"})
        self.assertEqual(second["autonomy"]["reason"], "cap_reached")


class FakeCalendars:
    def __init__(self, action):
        self.action = action

    def review_action(self, parameters):
        return self.action


class CalendarPanelAutonomyTests(OfflineCase):
    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("google_calendar", CapabilityState.READY))
        self.runtime = CoreRuntime(registry)
        self.runtime.register_executor("google_calendar", lambda proposal: None)
        self.autonomy = Autonomy(self.root)
        self.server = LocalApiServer(self.runtime, registry, autonomy=self.autonomy)

    def decide(self, action):
        turn = self.runtime.receive("calendário")
        request = self.runtime.request_approval(
            turn.id, ActionProposal("google_calendar", "apply", {}, "Calendário.")
        )
        return self.server._panel_autonomy(request, FakeCalendars(action))

    def test_invites_follow_the_group_and_deletes_never_do(self):
        self.assertEqual(self.decide("invite")["reason"], "group_off")
        self.autonomy.update({"groups": {"calendars": True}})
        for action in ("create", "update", "invite", "respond"):
            self.assertTrue(self.decide(action)["auto"], action)
        for action in ("delete", "connect", "sync"):
            self.assertEqual(self.decide(action)["reason"], "level_3", action)
