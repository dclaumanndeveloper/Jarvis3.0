"""Reviewed writes on editable secondary/shared calendars; read-only stays fail-closed."""

import json
import zipfile
from copy import deepcopy
from urllib.parse import quote, unquote, urlsplit

from jarvis_core import calendar_providers as providers
from jarvis_core.backups import LocalBackupService
from jarvis_core.calendar_providers import calendar_events_base, execute, request
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_calendar_rsvp import invite
from test_calendar_series import INSTANCE, occurrence
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

DEFAULT = "AAMkDEFAULT="
WRITABLE_OUTLOOK = "AAMkSHARED-edit="
READONLY_OUTLOOK = "AAMkTEAM-readonly="
TEAM_GOOGLE = "equipe@group.calendar.google.com"
QUERY = {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"}


class SecondaryWriteHTTP(FakeCalendarHTTP):
    """Fake HTTP router supporting editable and read-only secondary calendars."""

    def __init__(self, provider):
        super().__init__(provider)
        self.catalog = [
            {"id": DEFAULT, "name": "Calendário", "isDefaultCalendar": True, "canEdit": True},
            {
                "id": WRITABLE_OUTLOOK,
                "name": "Equipe Editável",
                "isDefaultCalendar": False,
                "canEdit": True,
            },
            {
                "id": READONLY_OUTLOOK,
                "name": "Equipe Leitura",
                "isDefaultCalendar": False,
                "canEdit": False,
            },
        ]
        self.access_role = "writer"
        self.secondary_items = {
            "event-sec-1": raw_event(provider, "event-sec-1"),
            "invite-sec-1": invite(provider),
            INSTANCE: occurrence(provider, id=INSTANCE),
        }
        self.secondary_items["invite-sec-1"]["id"] = "invite-sec-1"
        self.primary_calls = 0

    def _calendar_id_from_path(self, path):
        parts = path.split("/")
        if len(parts) >= 6 and parts[3] == "calendars":
            return unquote(parts[4])
        return None

    def __call__(self, method, url, **parameters):
        path = urlsplit(url).path
        if method == "GET" and path == "/v1.0/me/calendars":
            self.calls.append((method, url, deepcopy(parameters)))
            return 200, {"value": deepcopy(self.catalog)}
        cal_id = self._calendar_id_from_path(path)
        if cal_id in {"primary", None} and ("/calendars/" in path or "/me/calendar/" in path):
            self.primary_calls += 1
            return super().__call__(method, url, **parameters)
        if cal_id is not None:
            self.calls.append((method, url, deepcopy(parameters)))
            if method == "GET" and (path.endswith("/events") or path.endswith("/calendarView")):
                key = "items" if self.provider == "google" else "value"
                body = {key: deepcopy(list(self.secondary_items.values()))}
                if self.provider == "google" and self.access_role is not None:
                    body["accessRole"] = self.access_role
                return 200, body
            if method == "POST" and path.endswith("/events"):
                body = parameters["body"]
                identifier = body.get("id", "sec-outlook-created")
                created = {**raw_event(self.provider, identifier), **body}
                self.secondary_items[identifier] = created
                if self.after_send_error:
                    raise OSError("Synthetic reply loss")
                return 201, deepcopy(created)
            event_id = unquote(path.rsplit("/", 1)[-1])
            item = self.secondary_items.get(event_id)
            if method == "GET":
                return (200, deepcopy(item)) if item is not None else (404, {})
            if self.conflict:
                return 412, {}
            if item is None:
                return 404, {}
            etag_key = "etag" if self.provider == "google" else "@odata.etag"
            if parameters.get("etag") != item[etag_key]:
                raise AssertionError("Conditional mutation required")
            if method == "DELETE":
                self.secondary_items.pop(event_id)
                return 204, {}
            if method == "PATCH":
                item.update(parameters["body"])
                item[etag_key] = '"v2"'
                return 200, deepcopy(item)
        return super().__call__(method, url, **parameters)


def run(provider, http, action, **extra):
    return execute(
        {
            "kind": "operation",
            "provider": provider,
            "connection": connection(provider, extra.pop("writable", True)),
            "action": action,
            **extra,
        },
        http,
    )


class ProviderSecondaryWriteTests(OfflineCase):
    def test_google_access_role_enforces_fail_closed_permissions(self):
        for role, expected in (
            ("writer", True),
            ("owner", True),
            ("reader", False),
            ("freeBusyReader", False),
            (None, False),
        ):
            http = SecondaryWriteHTTP("google")
            http.access_role = role
            result = run(
                "google",
                http,
                "list",
                query=QUERY,
                calendar={"id": TEAM_GOOGLE, "name": TEAM_GOOGLE},
            )
            self.assertIs(result["can_edit"], expected, role)
            simple = result["events"][0]
            self.assertIs(simple["editable"], expected, role)
            self.assertIsNone(simple["rsvp"])
            self.assertFalse(result["events"][2]["series_editable"])

    def test_secondary_create_update_delete_never_touch_principal(self):
        for provider, cal_id in (("google", TEAM_GOOGLE), ("outlook", WRITABLE_OUTLOOK)):
            http = SecondaryWriteHTTP(provider)
            cal = {"id": cal_id, "name": "Equipe", "can_edit": True}
            listed = run(provider, http, "list", query=QUERY, calendar=cal)
            original = listed["events"][0]
            spec = {key: original[key] for key in ("title", "body", "location", "start", "end")}
            spec["title"] = "Criado secundário"
            created = run(
                provider, http, "create", spec=spec, calendar=cal, operation_id="opsec123"
            )
            self.assertTrue(created["verified"])
            self.assertEqual(http.primary_calls, 0)
            spec_update = {**spec, "title": "Editado secundário"}
            updated = run(
                provider,
                http,
                "update",
                original=original,
                spec=spec_update,
                calendar=cal,
            )
            self.assertTrue(updated["verified"])
            refreshed = run(provider, http, "list", query=QUERY, calendar=cal)["events"][0]
            deleted = run(provider, http, "delete", original=refreshed, calendar=cal)
            self.assertTrue(deleted["verified"])
            self.assertEqual(http.primary_calls, 0)
            encoded = quote(cal_id, safe="")
            for method, url, _ in http.calls:
                self.assertIn(encoded, url)
                if provider == "google" and method in {"POST", "PATCH", "DELETE"}:
                    self.assertIn("sendUpdates=none", url)

    def test_secondary_blocks_rsvp_occurrence_series_and_readonly(self):
        for provider, cal_id in (("google", TEAM_GOOGLE), ("outlook", WRITABLE_OUTLOOK)):
            http = SecondaryWriteHTTP(provider)
            ro_cal = {"id": cal_id, "name": "Equipe", "can_edit": False}
            with self.assertRaises(ValueError):
                run(provider, http, "create", spec=form(), calendar=ro_cal, operation_id="op1")
            rw_cal = {"id": cal_id, "name": "Equipe", "can_edit": True}
            with self.assertRaises(ValueError):
                run(
                    provider,
                    http,
                    "respond",
                    original=raw_event(provider),
                    response="accepted",
                    notify=False,
                    calendar=rw_cal,
                )
            with self.assertRaises(ValueError):
                run(
                    provider,
                    http,
                    "update",
                    original=raw_event(provider),
                    spec=form(),
                    scope="occurrence",
                    calendar=rw_cal,
                )
            self.assertEqual(http.calls, [])

    def test_url_allowlist_covers_secondary_crud_and_blocks_traversal_and_queries(self):
        for provider, cal_id in (("google", TEAM_GOOGLE), ("outlook", WRITABLE_OUTLOOK)):
            base = calendar_events_base(provider, {"id": cal_id})
            suffix = "?sendUpdates=none" if provider == "google" else ""
            self.assertTrue(
                any(p.fullmatch(base + suffix) for p in providers._SECONDARY_URLS),
                base + suffix,
            )
            item_url = base + "/" + quote("ev-1", safe="") + suffix
            self.assertTrue(
                any(p.fullmatch(item_url) for p in providers._SECONDARY_URLS),
                item_url,
            )
        for bad_method, evil in (
            ("GET", "https://graph.microsoft.com/v1.0/me/calendars/x/events"),
            ("POST", "https://graph.microsoft.com/v1.0/me/calendars/x/events?x=1"),
            ("GET", "https://www.googleapis.com/calendar/v3/calendars/a%2F..%2Fb/events"),
            ("GET", "https://www.googleapis.com/calendar/v3/calendars/a%2Fb/events"),
            ("PATCH", "https://www.googleapis.com/calendar/v3/calendars/x/events/a%2e%2e"),
            ("DELETE", "https://graph.microsoft.com/v1.0/me/calendars/a%2eb/events/1"),
        ):
            with self.assertRaises(ValueError, msg=(bad_method, evil)):
                request(bad_method, evil, token="t")


class ServiceSecondaryWriteTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.worker, self.registry = (
            FakeVault(),
            FakeCalendarWorker(),
            CapabilityRegistry(),
        )
        self.service = ExternalCalendars(
            self.root, self.registry, vault=self.vault, worker=self.worker, oauth_factory=FakeOAuth
        )
        self.addCleanup(self.service.close)
        for provider in ("google", "outlook"):
            self.worker.http[provider] = SecondaryWriteHTTP(provider)
            self.vault.items[provider] = connection(provider)
            self.perform("restore", provider)

    def apply(self, review):
        parameters = {key: review[key] for key in ("request_id", "payload_hash")}
        return self.service(proposal(self.service.capability(parameters), "apply", parameters))

    def perform(self, action, provider="google", **parameters):
        review = self.service.prepare(provider, action, parameters)
        self.assertEqual(self.apply(review).state.value, "dispatched")
        self.join(self.service)
        return review

    def account(self, provider):
        return self.service.status()["accounts"][provider]

    def test_outlook_writable_secondary_full_lifecycle_and_backup_privacy(self):
        self.perform("calendars", "outlook")
        self.perform("list", "outlook", **form(), calendar=WRITABLE_OUTLOOK)
        snap = self.account("outlook")["snapshot"]
        self.assertTrue(snap["calendar"]["can_edit"])
        ev = snap["events"][0]
        self.assertTrue(ev["editable"])
        create_review = self.perform("create", "outlook", **form(), calendar=WRITABLE_OUTLOOK)
        self.assertEqual(create_review["preview"]["calendar"]["id"], WRITABLE_OUTLOOK)
        self.perform("list", "outlook", **form(), calendar=WRITABLE_OUTLOOK)
        snap = self.account("outlook")["snapshot"]
        self.perform(
            "update",
            "outlook",
            event_id=snap["events"][0]["id"],
            snapshot_id=snap["snapshot_id"],
            **{**form(), "title": "Atualizado secundário"},
        )
        self.assertIsNone(self.account("outlook")["snapshot"])
        self.perform("list", "outlook", **form(), calendar=WRITABLE_OUTLOOK)
        snap = self.account("outlook")["snapshot"]
        self.perform(
            "delete",
            "outlook",
            event_id=snap["events"][0]["id"],
            snapshot_id=snap["snapshot_id"],
        )
        self.assertEqual(self.worker.http["outlook"].primary_calls, 0)
        journal_text = self.service.path.read_text()
        self.assertNotIn(WRITABLE_OUTLOOK, journal_text)
        self.assertNotIn("Equipe Editável", journal_text)
        backup = LocalBackupService(self.root).create(self.root / "backups" / "sec.zip")
        with zipfile.ZipFile(backup) as archive:
            raw = archive.read("external-calendars.json").decode()
        self.assertNotIn(WRITABLE_OUTLOOK, raw)
        self.assertNotIn("Atualizado secundário", raw)

    def test_google_requires_confirmed_writable_list_before_create_and_edit(self):
        with self.assertRaisesRegex(ValueError, "Consulte"):
            self.service.prepare("google", "create", {**form(), "calendar": TEAM_GOOGLE})
        self.worker.http["google"].access_role = "reader"
        self.perform("list", "google", **form(), calendar=TEAM_GOOGLE)
        snap = self.account("google")["snapshot"]
        self.assertFalse(snap["calendar"]["can_edit"])
        with self.assertRaises(ValueError):
            self.service.prepare("google", "create", {**form(), "calendar": TEAM_GOOGLE})
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google",
                "update",
                {"snapshot_id": snap["snapshot_id"], "event_id": snap["events"][0]["id"], **form()},
            )
        self.worker.http["google"].access_role = "owner"
        self.perform("list", "google", **form(), calendar=TEAM_GOOGLE)
        snap = self.account("google")["snapshot"]
        self.assertTrue(snap["calendar"]["can_edit"])
        self.perform("create", "google", **form(), calendar=TEAM_GOOGLE)
        self.assertEqual(self.worker.http["google"].primary_calls, 0)

    def test_outlook_readonly_secondary_and_unknown_id_are_refused(self):
        self.perform("calendars", "outlook")
        for bad in (READONLY_OUTLOOK, "AAMkNAOEXISTE=", "../bad"):
            with self.assertRaises(ValueError, msg=bad):
                self.service.prepare("outlook", "create", {**form(), "calendar": bad})

    def test_secondary_blocks_series_and_occurrence_edits_and_rsvp(self):
        self.perform("list", "google", **form(), calendar=TEAM_GOOGLE)
        snap = self.account("google")["snapshot"]
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google",
                "series",
                {"snapshot_id": snap["snapshot_id"], "event_id": INSTANCE},
            )
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google",
                "update",
                {"snapshot_id": snap["snapshot_id"], "event_id": INSTANCE, **form()},
            )
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google",
                "respond",
                {
                    "snapshot_id": snap["snapshot_id"],
                    "event_id": "invite-sec-1",
                    "response": "accepted",
                    "notify": False,
                },
            )

    def test_conflict_and_lost_reply_become_uncertain_without_retry(self):
        self.perform("calendars", "outlook")
        self.perform("list", "outlook", **form(), calendar=WRITABLE_OUTLOOK)
        snap = self.account("outlook")["snapshot"]
        self.worker.http["outlook"].conflict = True
        review = self.service.prepare(
            "outlook",
            "update",
            {
                "snapshot_id": snap["snapshot_id"],
                "event_id": snap["events"][0]["id"],
                **{**form(), "title": "Conflito"},
            },
        )
        before_calls = len(self.worker.calls)
        self.assertEqual(self.apply(review).state.value, "dispatched")
        self.join(self.service)
        last = list(self.service.journal()["operations"].values())[-1]
        self.assertEqual(last["state"], "uncertain")
        self.assertEqual(len(self.worker.calls), before_calls + 1)
        self.assertIsNone(self.account("outlook")["snapshot"])
        receipts = []
        self.service.drain_audit(lambda summary, receipt: receipts.append((summary, receipt)))
        self.assertNotIn("Equipe Editável", json.dumps([(s, r.message) for s, r in receipts]))
