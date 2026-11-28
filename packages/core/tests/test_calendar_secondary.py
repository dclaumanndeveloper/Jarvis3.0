"""Listing calendars and querying a non-principal one: read-only, validated, never writable."""

import json
from copy import deepcopy
from urllib.parse import parse_qs, unquote, urlsplit

from jarvis_core import calendar_providers as providers
from jarvis_core.calendar_providers import (
    SECONDARY_REASON,
    calendar_catalog,
    calendar_url,
    execute,
    request,
    valid_calendar_id,
)
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_calendar_rsvp import invite
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

DEFAULT = "AAMkDEFAULT="
TEAM = "AAMkTEAM-calendar_id="
TEAM_GOOGLE = "equipe@group.calendar.google.com"
QUERY = {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"}


class SecondaryHTTP(FakeCalendarHTTP):
    def __init__(self, provider):
        super().__init__(provider)
        self.catalog = [
            {"id": DEFAULT, "name": "Calendário", "isDefaultCalendar": True, "canEdit": True},
            {"id": TEAM, "name": "Equipe", "isDefaultCalendar": False, "canEdit": False},
        ]
        self.catalog_status, self.next_link = 200, False
        self.secondary_raw = [invite(provider)]

    def __call__(self, method, url, **parameters):
        path = urlsplit(url).path
        if method == "GET" and path == "/v1.0/me/calendars":
            self.calls.append((method, url, deepcopy(parameters)))
            body = {"value": deepcopy(self.catalog)}
            if self.next_link:
                body["@odata.nextLink"] = "https://never-followed.example/next"
            return self.catalog_status, body
        secondary = (
            method == "GET"
            and ("/calendars/" in path)
            and (path.endswith("/events") or path.endswith("/calendarView"))
            and path != urlsplit(providers.BASES[self.provider]).path
        )
        if secondary:
            self.calls.append((method, url, deepcopy(parameters)))
            key = "items" if self.provider == "google" else "value"
            return 200, {key: deepcopy(self.secondary_raw)}
        return super().__call__(method, url, **parameters)


def run(provider, http, action, **extra):
    return execute(
        {
            "kind": "operation",
            "provider": provider,
            "connection": connection(provider),
            "action": action,
            **extra,
        },
        http,
    )


class CatalogTests(OfflineCase):
    def test_outlook_calendars_are_listed_and_normalised(self):
        http = SecondaryHTTP("outlook")
        result = run("outlook", http, "calendars")
        self.assertEqual(
            result["calendars"],
            [
                {"id": DEFAULT, "name": "Calendário", "default": True, "can_edit": True},
                {"id": TEAM, "name": "Equipe", "default": False, "can_edit": False},
            ],
        )
        self.assertFalse(result["partial"])
        method, url, _ = http.calls[-1]
        query = parse_qs(urlsplit(url).query)
        self.assertEqual((method, query["$top"]), ("GET", ["50"]))
        self.assertEqual(query["$select"], ["id,name,canEdit,isDefaultCalendar"])
        http.next_link = True
        self.assertTrue(run("outlook", http, "calendars")["partial"])
        self.assertEqual(sum(1 for c in http.calls if "never-followed" in c[1]), 0)

    def test_bad_lists_and_refusals_are_failures(self):
        http = SecondaryHTTP("outlook")
        http.catalog_status = 403
        with self.assertRaises(ValueError):
            run("outlook", http, "calendars")
        for bad in (
            "texto",
            [{"id": "a b", "name": "x"}],
            [{"id": "../x", "name": "x"}],
            [{"name": "sem id"}],
            ["não é objeto"],
            [{"id": "ok", "name": "x" * 301}],
            [{"id": "c%d" % n, "name": "n"} for n in range(51)],
        ):
            with self.assertRaises(ValueError, msg=bad):
                calendar_catalog(bad)

    def test_google_lists_calendars_only_on_the_fixed_read_only_url(self):
        # Phase 15.3: the list needs ``calendar.calendarlist.readonly`` (see test_calendar_sync).
        http = SecondaryHTTP("google")
        with self.assertRaises(ValueError):
            run("google", http, "calendars")  # this fake has no list: refused, never guessed
        self.assertEqual(len(http.calls), 1)
        self.assertTrue(http.calls[0][1].startswith("https://www.googleapis.com/calendar/v3/users/me/calendarList?"))


class SecondaryQueryTests(OfflineCase):
    def test_google_secondary_events_are_read_only_even_if_they_look_editable(self):
        http = SecondaryHTTP("google")
        http.secondary_raw = [raw_event("google"), invite("google")]
        result = run("google", http, "list", query=QUERY, calendar={"id": TEAM_GOOGLE, "name": "x"})
        url = http.calls[-1][1]
        self.assertTrue(
            urlsplit(url).path.endswith("/calendars/equipe%40group.calendar.google.com/events")
        )
        self.assertEqual(parse_qs(urlsplit(url).query)["timeMin"], [QUERY["start"]])
        self.assertEqual(len(result["events"]), 2)
        for shown in result["events"]:
            self.assertFalse(shown["editable"])
            self.assertIsNone(shown["rsvp"])
            self.assertEqual(shown["reason"], SECONDARY_REASON)

    def test_outlook_secondary_uses_the_calendar_view_of_that_calendar(self):
        http = SecondaryHTTP("outlook")
        http.secondary_raw = [raw_event("outlook"), invite("outlook")]
        result = run("outlook", http, "list", query=QUERY, calendar={"id": TEAM, "name": "Equipe"})
        path = urlsplit(http.calls[-1][1]).path
        self.assertEqual(unquote(path), "/v1.0/me/calendars/" + TEAM + "/calendarView")
        self.assertTrue(all(not e["editable"] and e["rsvp"] is None for e in result["events"]))

    def test_the_principal_calendar_query_is_unchanged(self):
        http = SecondaryHTTP("google")
        run("google", http, "list", query=QUERY, calendar=None)
        self.assertIn("/calendars/primary/events", http.calls[-1][1])
        run("google", http, "list", query=QUERY)
        self.assertIn("/calendars/primary/events", http.calls[-1][1])

    def test_ids_are_validated_before_any_request(self):
        for provider, bad in (
            ("google", "../etc"),
            ("google", "a b@c"),
            ("google", "x" * 201),
            ("google", "ab"),
            ("google", "a/b@c.d"),
            ("google", "a?x=1@b.c"),
            ("outlook", "a b"),
            ("outlook", "../x"),
            ("outlook", ""),
            ("outlook", "x" * 401),
            ("outlook", "a?b"),
        ):
            self.assertFalse(valid_calendar_id(provider, bad), (provider, bad))
            http = SecondaryHTTP(provider)
            with self.assertRaises(ValueError, msg=(provider, bad)):
                run(provider, http, "list", query=QUERY, calendar={"id": bad, "name": "x"})
            self.assertEqual(http.calls, [])
        self.assertTrue(valid_calendar_id("google", TEAM_GOOGLE))
        self.assertTrue(
            valid_calendar_id("google", "pt.brazilian#holiday@group.v.calendar.google.com")
        )
        self.assertTrue(valid_calendar_id("outlook", TEAM))

    def test_only_built_urls_pass_the_destination_allow_list(self):
        for provider, identifier in (("google", TEAM_GOOGLE), ("outlook", TEAM)):
            built = calendar_url(provider, {"id": identifier}, QUERY)
            self.assertTrue(any(p.fullmatch(built) for p in providers._SECONDARY_URLS), built)
        for evil in (
            "https://graph.microsoft.com/v1.0/users/outro/calendars?x=1",
            "https://graph.microsoft.com/v1.0/me/calendars/x/events?x=1",
            "https://graph.microsoft.com/v1.0/me/calendars/a/../../drive?x=1",
            "https://www.googleapis.com/calendar/v3/calendars/a%2F..%2Fb/events",
            "https://www.googleapis.com/calendar/v3/calendars/x/acl?a=b",
            "https://www.googleapis.com/calendar/v3/users/other/calendarList?x=1",
            "https://evil.example/calendar/v3/calendars/abc/events?x=1",
        ):
            with self.assertRaises(ValueError, msg=evil):
                request("GET", evil, token="t")


class ServiceTests(OfflineCase):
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
            self.worker.http[provider] = SecondaryHTTP(provider)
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

    def test_outlook_needs_a_confirmed_listing_first(self):
        with self.assertRaises(ValueError):
            self.service.prepare("outlook", "list", {**form(), "calendar": TEAM})
        self.perform("calendars", "outlook")
        catalog = self.account("outlook")["catalog"]
        self.assertEqual([c["name"] for c in catalog["calendars"]], ["Calendário", "Equipe"])
        self.assertIsNone(self.account("google")["catalog"])
        self.assertEqual(self.worker.calls[-1]["action"], "calendars")

    def test_choosing_a_listed_calendar_gives_a_read_only_snapshot(self):
        self.perform("calendars", "outlook")
        review = self.service.prepare("outlook", "list", {**form(), "calendar": TEAM})
        self.assertEqual(
            review["preview"]["calendar"], {"id": TEAM, "name": "Equipe", "can_edit": False}
        )
        self.assertIn("Equipe", self.service.summary(review))
        self.assertIn("não principais", self.service.summary(review))
        self.apply(review)
        self.join(self.service)
        snapshot = self.account("outlook")["snapshot"]
        self.assertEqual(snapshot["calendar"], {"id": TEAM, "name": "Equipe", "can_edit": False})
        self.assertEqual(
            self.worker.calls[-1]["calendar"], {"id": TEAM, "name": "Equipe", "can_edit": False}
        )
        event_id = snapshot["events"][0]["id"]
        self.assertIsNone(snapshot["events"][0]["rsvp"])
        for action, extra in (
            ("update", form()),
            ("delete", {}),
            ("respond", {"response": "declined", "notify": False}),
        ):
            with self.assertRaisesRegex(ValueError, "não principal", msg=action):
                self.service.prepare(
                    "outlook",
                    action,
                    {"snapshot_id": snapshot["snapshot_id"], "event_id": event_id, **extra},
                )

    def test_unknown_or_malformed_outlook_calendars_are_refused(self):
        self.perform("calendars", "outlook")
        for bad in ("AAMkOUTRO=", "../x", "a b", 5, ["x"]):
            with self.assertRaises(ValueError, msg=bad):
                self.service.prepare("outlook", "list", {**form(), "calendar": bad})

    def test_the_default_outlook_calendar_is_the_principal_one(self):
        self.perform("calendars", "outlook")
        review = self.service.prepare("outlook", "list", {**form(), "calendar": DEFAULT})
        self.assertIsNone(review["preview"]["calendar"])
        for empty in (None, "", "primary"):
            review = self.service.prepare("outlook", "list", {**form(), "calendar": empty})
            self.assertIsNone(review["preview"]["calendar"])
            self.service.discard()

    def test_google_takes_a_typed_calendar_id_and_validates_it(self):
        for bad in ("../x", "a b", "ab", "x" * 201, 7):
            with self.assertRaises(ValueError, msg=bad):
                self.service.prepare("google", "list", {**form(), "calendar": bad})
        self.perform("list", "google", **form(), calendar=TEAM_GOOGLE)
        snapshot = self.account("google")["snapshot"]
        self.assertEqual(snapshot["calendar"]["id"], TEAM_GOOGLE)
        self.assertTrue(all(not e["editable"] for e in snapshot["events"]))
        self.assertIn("equipe%40group", self.worker.http["google"].calls[-1][1])

    def test_principal_snapshots_stay_writable_for_invitations(self):
        self.perform("list", "google", **form())
        snapshot = self.account("google")["snapshot"]
        self.assertIsNone(snapshot["calendar"])

    def test_the_catalog_expires_and_is_forgotten_on_disconnect_and_discard(self):
        self.perform("calendars", "outlook")
        self.service._catalogs["outlook"]["expires"] = 0
        self.assertIsNone(self.account("outlook")["catalog"])
        with self.assertRaises(ValueError):
            self.service.prepare("outlook", "list", {**form(), "calendar": TEAM})
        self.perform("calendars", "outlook")
        self.service.discard()
        self.assertIsNone(self.account("outlook")["catalog"])
        self.perform("calendars", "outlook")
        self.perform("disconnect", "outlook")
        self.assertIsNone(self.account("outlook")["catalog"])

    def test_the_catalog_is_never_written_to_the_history_or_the_audit_trail(self):
        self.perform("calendars", "outlook")
        text = self.service.path.read_text()
        for private in ("Equipe", TEAM, DEFAULT):
            self.assertNotIn(private, text)
        receipts = []
        self.service.drain_audit(lambda summary, receipt: receipts.append((summary, receipt)))
        self.assertNotIn("Equipe", json.dumps([(s, r.message) for s, r in receipts]))
