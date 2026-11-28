"""Autonomia por nível: tabela, origem, Parar, tetos, persistência e rotas."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.autonomy import (
    DEFAULT_CAPS,
    FILE_NAME,
    LEVEL2_GROUPS,
    WINDOW_S,
    Autonomy,
    classify,
)
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from regression_helpers import OfflineCase


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ClassifyTests(OfflineCase):
    def test_level_one_is_local_and_reversible(self):
        for capability, action, sub in (
            ("notes", "create", None),
            ("tasks", "create", None),
            ("tasks", "complete", None),
            ("agenda", "apply", "create"),
            ("agenda", "apply", "postpone"),
            ("routines", "create", None),
            ("command_routines", "save_routine", None),
            ("research", "fetch", None),
        ):
            self.assertEqual(classify(capability, action, sub), (1, "local"), (capability, action))

    def test_level_two_groups(self):
        self.assertEqual(classify("desktop", "open_app"), (2, "computer"))
        self.assertEqual(classify("media", "set_volume"), (2, "computer"))
        self.assertEqual(classify("plugins", "call"), (2, "plugins"))
        self.assertEqual(classify("telegram", "apply", "send_text"), (2, "telegram"))
        self.assertEqual(classify("google_calendar", "apply", "invite"), (2, "calendars"))
        self.assertEqual(classify("outlook_calendar", "apply", "create"), (2, "calendars"))

    def test_level_three_and_unknown_always_confirm(self):
        for capability, action, sub in (
            ("notes", "delete", None),
            ("tasks", "delete", None),
            ("agenda", "apply", "remove"),
            ("agenda", "apply", None),
            ("desktop", "shutdown", None),
            ("desktop", "restart", None),
            ("desktop", "hibernate", None),
            ("desktop", "empty_trash", None),
            ("desktop", "close_app", None),
            ("telegram", "apply", "send_file"),
            ("telegram", "apply", "delete_sent"),
            ("telegram", "apply", "connect"),
            ("google_calendar", "apply", "delete"),
            ("calendar_accounts", "apply", "connect"),
            ("browser", "apply", None),
            ("research_synthesis", "synthesize", None),
            ("something_new", "run", None),
        ):
            self.assertEqual(
                classify(capability, action, sub), (3, None), (capability, action, sub)
            )

    def test_undo_of_a_local_action_is_local_but_not_other_deletes(self):
        self.assertEqual(classify("notes", "delete", undo=True), (1, "local"))
        self.assertEqual(classify("command_routines", "delete_rule", undo=True), (1, "local"))
        self.assertEqual(classify("desktop", "empty_trash", undo=True), (3, None))
        self.assertEqual(classify("meetings", "remove", undo=True), (3, None))


class PolicyTests(OfflineCase):
    def make(self, **kwargs):
        self.clock = Clock()
        return Autonomy(self.root, clock=self.clock, **kwargs)

    def test_defaults_level_one_on_level_two_off(self):
        autonomy = self.make()
        self.assertTrue(autonomy.decide("notes", "create", origin="user").auto)
        for capability, action, sub in (
            ("desktop", "open_app", None),
            ("plugins", "call", None),
            ("telegram", "apply", "send_text"),
        ):
            decision = autonomy.decide(capability, action, sub, origin="user")
            self.assertFalse(decision.auto)
            self.assertEqual(decision.reason, "group_off")
        snapshot = autonomy.snapshot()
        self.assertTrue(snapshot["enabled"])
        self.assertEqual(
            {group["id"]: group["enabled"] for group in snapshot["groups"]},
            {"local": True, **{name: False for name in LEVEL2_GROUPS}},
        )
        self.assertFalse((self.root / FILE_NAME).exists())

    def test_external_origin_is_level_three_even_for_level_one(self):
        autonomy = self.make()
        autonomy.update({"groups": {name: True for name in LEVEL2_GROUPS}})
        for capability, action, sub in (("notes", "create", None), ("desktop", "open_app", None)):
            decision = autonomy.decide(capability, action, sub, origin="external")
            self.assertFalse(decision.auto)
            self.assertEqual((decision.level, decision.reason), (3, "external_origin"))
        with self.assertRaises(ValueError):
            autonomy.decide("notes", "create", origin="model")

    def test_unknown_is_never_auto(self):
        decision = self.make().decide("brand_new", "do", origin="user")
        self.assertEqual((decision.auto, decision.level, decision.reason), (False, 3, "level_3"))

    def test_stop_turns_everything_off_and_survives_restart(self):
        autonomy = self.make()
        autonomy.update({"groups": {"computer": True}})
        snapshot = autonomy.stop()
        self.assertFalse(snapshot["enabled"])
        self.assertTrue(snapshot["persisted"])
        self.assertEqual(autonomy.decide("notes", "create", origin="user").reason, "stopped")
        self.assertEqual(autonomy.decide("desktop", "open_app", origin="user").reason, "stopped")
        restarted = Autonomy(self.root, clock=self.clock)
        self.assertFalse(restarted.snapshot()["enabled"])
        self.assertFalse(restarted.decide("notes", "create", origin="user").auto)
        restarted.update({"enabled": True})
        self.assertTrue(restarted.decide("notes", "create", origin="user").auto)
        self.assertTrue(restarted.decide("desktop", "open_app", origin="user").auto)

    def test_hourly_cap_claims_slots_and_frees_them_after_an_hour(self):
        autonomy = self.make()
        autonomy.update({"caps": {"local": 2}})
        self.assertTrue(autonomy.decide("notes", "create", origin="user").auto)
        self.assertTrue(autonomy.decide("tasks", "create", origin="user").auto)
        blocked = autonomy.decide("notes", "create", origin="user")
        self.assertEqual((blocked.auto, blocked.reason), (False, "cap_reached"))
        # Other groups keep their own budget.
        autonomy.update({"groups": {"computer": True}})
        self.assertTrue(autonomy.decide("desktop", "open_app", origin="user").auto)
        self.clock.now += WINDOW_S + 1
        self.assertTrue(autonomy.decide("notes", "create", origin="user").auto)
        local = next(item for item in autonomy.snapshot()["groups"] if item["id"] == "local")
        self.assertEqual(local["used_last_hour"], 1)

    def test_invalid_settings_change_nothing(self):
        autonomy = self.make()
        for payload in (
            None,
            {"enabled": "yes"},
            {"groups": {"local": False}},
            {"groups": {"computer": 1}},
            {"caps": {"local": 0}},
            {"caps": {"local": 61}},
            {"caps": {"local": True}},
            {"caps": {"unknown": 5}},
            {"extra": 1},
        ):
            with self.assertRaises(ValueError, msg=payload):
                autonomy.update(payload)
        self.assertEqual(
            {item["id"]: item["cap_per_hour"] for item in autonomy.snapshot()["groups"]},
            DEFAULT_CAPS,
        )
        self.assertFalse((self.root / FILE_NAME).exists())

    def test_corrupt_or_unknown_file_falls_back_to_safe_defaults(self):
        path = self.root / FILE_NAME
        for content in (
            "{not json",
            json.dumps({"version": 99, "enabled": True}),
            json.dumps(
                {
                    "version": 1,
                    "enabled": True,
                    "groups": {name: True for name in LEVEL2_GROUPS},
                    "caps": {**DEFAULT_CAPS, "local": 500},
                }
            ),
            "x" * 5000,
        ):
            path.write_text(content, encoding="utf-8")
            autonomy = Autonomy(self.root)
            snapshot = autonomy.snapshot()
            self.assertTrue(snapshot["note"])
            self.assertFalse(autonomy.decide("desktop", "open_app", origin="user").auto)

    def test_saved_file_holds_only_switches_and_caps(self):
        autonomy = self.make()
        autonomy.update({"groups": {"telegram": True}, "caps": {"telegram": 5}})
        saved = json.loads((self.root / FILE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(set(saved), {"version", "enabled", "groups", "caps"})
        self.assertTrue(saved["groups"]["telegram"])
        self.assertEqual(saved["caps"]["telegram"], 5)
        self.assertEqual(list(self.root.glob(".autonomy.json.*")), [])

    def test_failed_write_is_reported_and_stop_still_holds_in_memory(self):
        blocker = self.root / "blocked"
        blocker.write_text("file, not a folder", encoding="utf-8")
        autonomy = Autonomy(blocker)
        snapshot = autonomy.stop()
        self.assertFalse(snapshot["enabled"])
        self.assertFalse(snapshot["persisted"])
        self.assertEqual(autonomy.decide("notes", "create", origin="user").reason, "stopped")

    def test_ledger_records_only_auto_runs_without_command_text(self):
        autonomy = self.make()
        allowed = autonomy.decide("notes", "create", origin="user")
        autonomy.record(allowed, "notes", "create", "confirmed", "Nota local salva.")
        refused = autonomy.decide("notes", "delete", origin="user")
        autonomy.record(refused, "notes", "delete", "confirmed", "Nota excluída.")
        ledger = autonomy.snapshot()["ledger"]
        self.assertEqual(len(ledger), 1)
        self.assertEqual(
            {key: ledger[0][key] for key in ("level", "group", "capability", "action", "state")},
            {
                "level": 1,
                "group": "local",
                "capability": "notes",
                "action": "create",
                "state": "confirmed",
            },
        )

    def test_backup_never_carries_the_autonomy_file(self):
        autonomy = self.make()
        autonomy.update({"groups": {"computer": True}})
        # Neither written into a backup nor accepted back from one: a restore never turns it on.
        self.assertNotIn(FILE_NAME, LocalBackupService._ROOTS)
        self.assertFalse(LocalBackupService._allowed(FILE_NAME))


class AutonomyAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        self.autonomy = Autonomy(self.root)
        self.server = LocalApiServer(CoreRuntime(registry), registry, autonomy=self.autonomy)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=None, raw=None):
        data = raw if raw is not None else None if payload is None else json.dumps(payload).encode()
        request = Request(
            self.server.url + path,
            data=data,
            headers={
                "Authorization": "Bearer " + (token or self.server.token),
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_routes_need_the_token(self):
        self.assertEqual(self.request("/v1/autonomy", token="wrong")[0], 401)
        self.assertEqual(self.request("/v1/autonomy/stop", {}, token="wrong")[0], 401)
        self.assertTrue(self.autonomy.snapshot()["enabled"])

    def test_read_change_and_stop(self):
        status, snapshot = self.request("/v1/autonomy")
        self.assertEqual(status, 200)
        self.assertTrue(snapshot["enabled"])
        self.assertIn("always_confirm", snapshot)
        status, snapshot = self.request("/v1/autonomy/settings", {"groups": {"plugins": True}})
        self.assertEqual(status, 200, snapshot)
        self.assertTrue(next(g for g in snapshot["groups"] if g["id"] == "plugins")["enabled"])
        status, error = self.request("/v1/autonomy/settings", {"caps": {"local": 999}})
        self.assertEqual((status, error["error"]), (422, "invalid_autonomy"))
        # Stop works with an empty body, a JSON body or even a broken body.
        for raw in (b"", b"{}", b"not json"):
            self.autonomy.update({"enabled": True})
            status, snapshot = self.request("/v1/autonomy/stop", raw=raw)
            self.assertEqual(status, 200)
            self.assertFalse(snapshot["enabled"])

    def test_unavailable_without_a_policy(self):
        registry = CapabilityRegistry()
        server = LocalApiServer(CoreRuntime(registry), registry)
        server.start()
        self.addCleanup(server.stop)
        request = Request(
            server.url + "/v1/autonomy", headers={"Authorization": "Bearer " + server.token}
        )
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=3)
        self.assertEqual(caught.exception.code, 503)
        caught.exception.close()
