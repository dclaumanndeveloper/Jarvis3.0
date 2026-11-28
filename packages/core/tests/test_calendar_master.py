"""Editing a whole series: a reviewed read of the master first, then text fields only."""

import json
import time
from copy import deepcopy
from urllib.parse import unquote, urlsplit

from jarvis_core.calendar_providers import event, execute
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_calendar_secondary import SecondaryHTTP
from test_calendar_series import INSTANCE, MASTER, occurrence
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

GOOGLE_RULE = ["RRULE:FREQ=WEEKLY;BYDAY=MO"]
OUTLOOK_RULE = {
    "pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["monday"]},
    "range": {"type": "noEnd", "startDate": "2030-01-01"},
}


def master_raw(provider, **change):
    raw = raw_event(provider, MASTER)
    if provider == "google":
        raw["recurrence"] = list(GOOGLE_RULE)
    else:
        raw.update(type="seriesMaster", recurrence=deepcopy(OUTLOOK_RULE))
    raw.update(change)
    return raw


class MasterHTTP(FakeCalendarHTTP):
    """One occurrence in the listing and its master behind its own id."""

    def __init__(self, provider):
        super().__init__(provider)
        self.raw = occurrence(provider, id=INSTANCE)
        self.master = master_raw(provider)
        self.drift_rule = self.refuse_master = False

    def key(self):
        return "etag" if self.provider == "google" else "@odata.etag"

    def __call__(self, method, url, **parameters):
        last = unquote(urlsplit(url).path).rsplit("/", 1)[-1]
        if last == MASTER and method == "GET":
            self.calls.append((method, url, deepcopy(parameters)))
            return (404, {}) if self.master is None else (200, deepcopy(self.master))
        if last == MASTER and method == "DELETE":
            self.calls.append((method, url, deepcopy(parameters)))
            if parameters.get("etag") != self.master[self.key()]:
                raise AssertionError("Conditional mutation required")
            self.master = None
            return 204, {}
        if last == MASTER and method == "PATCH":
            self.calls.append((method, url, deepcopy(parameters)))
            if parameters.get("etag") != self.master[self.key()]:
                raise AssertionError("Conditional mutation required")
            self.master.update(parameters["body"])
            self.master[self.key()] = '"v2"'
            if self.drift_rule:
                self.master["recurrence"] = (
                    ["RRULE:FREQ=DAILY"] if self.provider == "google" else {"pattern": {}}
                )
            return 200, deepcopy(self.master)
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


def series_update(provider, http, **text):
    original = event(provider, http.master)
    spec = {
        "title": original["title"],
        "body": original["body"],
        "location": original["location"],
        "start": original["start"],
        "end": original["end"],
        **text,
    }
    return run(
        provider,
        http,
        "update",
        original=original,
        spec=spec,
        scope="series",
        operation_id="op",
    )


class ClassificationTests(OfflineCase):
    def test_a_master_is_editable_only_as_a_series_never_as_an_event_or_occurrence(self):
        for provider in ("google", "outlook"):
            shown = event(provider, master_raw(provider))
            self.assertTrue(shown["master_editable"], provider)
            self.assertFalse(shown["editable"])
            self.assertFalse(shown["series_editable"])
            self.assertIsNone(shown["series"])
            self.assertTrue(shown["recurrence"])
            self.assertLessEqual(len(shown["recurrence"]), 1000)
        self.assertEqual(event("google", master_raw("google"))["recurrence"], GOOGLE_RULE[0])
        text = event("outlook", master_raw("outlook"))["recurrence"]
        self.assertIn("type=weekly", text)
        self.assertIn("range.type=noEnd", text)

    def test_other_events_are_never_masters(self):
        for provider in ("google", "outlook"):
            for raw in (raw_event(provider), occurrence(provider)):
                shown = event(provider, raw)
                self.assertFalse(shown["master_editable"], provider)
                self.assertEqual(shown["recurrence"], "")

    def test_unsuitable_masters_are_refused(self):
        cases = {
            "google": [
                {"attendees": [{"email": "a@example.invalid"}]},
                {"conferenceData": {"x": 1}},
                {"organizer": {"self": False}},
                {"status": "cancelled"},
                {"recurrence": []},
                {"recurringEventId": "outra"},
                {"start": {"date": "2030-01-01"}, "end": {"date": "2030-01-02"}},
                {"etag": ""},
                {"summary": "x" * 201},
            ],
            "outlook": [
                {"type": "singleInstance"},
                {"attendees": [{"emailAddress": {}}]},
                {"isOnlineMeeting": True},
                {"isOrganizer": False},
                {"isCancelled": True},
                {"isAllDay": True},
                {"@odata.etag": ""},
                {"subject": "x" * 201},
            ],
        }
        for provider, changes in cases.items():
            for change in changes:
                shown = event(provider, master_raw(provider, **change))
                self.assertFalse(shown["master_editable"], (provider, change))

    def test_the_rule_text_is_bounded(self):
        with self.assertRaises(ValueError):
            event("google", master_raw("google", recurrence=["x" * 301]))
        many = event("google", master_raw("google", recurrence=["RRULE:A"] * 20))
        self.assertEqual(many["recurrence"].count("RRULE:A"), 5)


class ReadTests(OfflineCase):
    def test_the_master_is_read_by_its_own_id_and_nothing_is_written(self):
        for provider in ("google", "outlook"):
            http = MasterHTTP(provider)
            result = run(provider, http, "series", master_id=MASTER)
            self.assertEqual(result["master"]["id"], MASTER)
            self.assertTrue(result["master"]["master_editable"])
            self.assertEqual([c[0] for c in http.calls], ["GET"])
            self.assertTrue(unquote(http.calls[0][1]).endswith("/" + MASTER))

    def test_missing_foreign_or_unsuitable_masters_are_refused(self):
        http = MasterHTTP("google")
        http.master = None
        with self.assertRaises(ValueError):
            run("google", http, "series", master_id=MASTER)
        http = MasterHTTP("google")
        http.master["organizer"] = {"self": False}
        with self.assertRaises(ValueError):
            run("google", http, "series", master_id=MASTER)
        http = MasterHTTP("google")
        http.master["id"] = "outro"  # the provider answered with another event
        with self.assertRaises(ValueError):
            run("google", http, "series", master_id=MASTER)
        for bad in (None, "", 5, "x" * 3000):
            with self.assertRaises(ValueError, msg=bad):
                run("google", MasterHTTP("google"), "series", master_id=bad)


class UpdateTests(OfflineCase):
    def test_only_text_fields_go_to_the_master_with_its_own_version(self):
        for provider in ("google", "outlook"):
            http = MasterHTTP(provider)
            result = series_update(provider, http, title="Novo título da série")
            self.assertTrue(result["verified"], provider)
            patch = next(c for c in http.calls if c[0] == "PATCH")
            self.assertEqual(unquote(urlsplit(patch[1]).path).rsplit("/", 1)[-1], MASTER)
            self.assertEqual(
                set(patch[2]["body"]), {"summary"} if provider == "google" else {"subject"}
            )
            self.assertEqual(patch[2]["etag"], '"v1"' if provider == "google" else 'W/"v1"')
            self.assertNotIn(INSTANCE, patch[1])

    def test_description_and_location_changes_never_include_times_or_the_rule(self):
        http = MasterHTTP("google")
        series_update("google", http, body="Nova descrição", location="Sala 3")
        body = next(c for c in http.calls if c[0] == "PATCH")[2]["body"]
        self.assertEqual(set(body), {"description", "location"})
        self.assertNotIn("recurrence", body)

    def test_times_are_never_sent_even_if_the_spec_carries_other_ones(self):
        http = MasterHTTP("google")
        original = event("google", http.master)
        with self.assertRaises(ValueError):  # the re-read shows the times did not move
            series_update(
                "google",
                http,
                title="Novo",
                start="2031-02-02T10:00:00Z",
                end="2031-02-02T11:00:00Z",
            )
        sent = next(c for c in http.calls if c[0] == "PATCH")[2]["body"]
        self.assertFalse({"start", "end"} & set(sent))
        self.assertEqual(http.master["start"], raw_event("google")["start"])
        self.assertEqual(event("google", http.master)["start"], original["start"])

    def test_a_master_changed_since_the_read_blocks_the_write(self):
        http = MasterHTTP("google")
        original = event("google", http.master)
        http.master["summary"] = "Alterado pelo provedor"
        with self.assertRaises(ValueError):
            run(
                "google",
                http,
                "update",
                original=original,
                spec={**original, "title": "Novo"},
                scope="series",
                operation_id="op",
            )
        self.assertNotIn("PATCH", [c[0] for c in http.calls])

    def test_a_rule_that_changed_is_never_confirmed(self):
        for provider in ("google", "outlook"):
            http = MasterHTTP(provider)
            http.drift_rule = True
            with self.assertRaises(ValueError, msg=provider) as caught:
                series_update(provider, http, title="Novo título")
            self.assertIn("incerto", str(caught.exception))

    def test_only_masters_can_be_edited_with_the_series_scope(self):
        http = MasterHTTP("google")
        original = event("google", http.raw)  # an occurrence, not the master
        with self.assertRaises(ValueError):
            run(
                "google",
                http,
                "update",
                original=original,
                spec={**original, "title": "Novo"},
                scope="series",
                operation_id="op",
            )
        self.assertNotIn("PATCH", [c[0] for c in http.calls])

    def test_read_only_accounts_cannot_edit_a_series(self):
        http = MasterHTTP("outlook")
        original = event("outlook", http.master)
        with self.assertRaises(ValueError):
            run(
                "outlook",
                http,
                "update",
                original=original,
                spec={**original, "title": "Novo"},
                scope="series",
                operation_id="op",
                writable=False,
            )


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

    def apply(self, review):
        parameters = {key: review[key] for key in ("request_id", "payload_hash")}
        return self.service(proposal(self.service.capability(parameters), "apply", parameters))

    def perform(self, action, provider="google", **parameters):
        review = self.service.prepare(provider, action, parameters)
        self.assertEqual(self.apply(review).state.value, "dispatched")
        self.join(self.service)
        return review

    def listing(self, provider="google", http=None, writable=True):
        self.worker.http[provider] = http or MasterHTTP(provider)
        if provider not in self.service._sessions:
            self.vault.items[provider] = connection(provider, writable)
            self.perform("restore", provider)
        self.perform("list", provider, **form())
        return self.service.status()["accounts"][provider]["snapshot"]

    def read_series(self, provider="google", **kwargs):
        snapshot = self.listing(provider, **kwargs)
        self.perform("series", provider, snapshot_id=snapshot["snapshot_id"], event_id=INSTANCE)
        return self.service.status()["accounts"][provider]["series"]

    def test_reading_the_master_is_a_reviewed_read_that_shows_title_text_and_rule(self):
        for provider in ("google", "outlook"):
            snapshot = self.listing(provider)
            review = self.service.prepare(
                provider, "series", {"snapshot_id": snapshot["snapshot_id"], "event_id": INSTANCE}
            )
            self.assertIn("só leitura", self.service.summary(review).lower())
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            series = self.service.status()["accounts"][provider]["series"]
            self.assertEqual(series["master"]["id"], MASTER)
            self.assertTrue(series["master"]["recurrence"])
            self.assertEqual(self.worker.calls[-1]["master_id"], MASTER)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual((last["action"], last["state"]), ("series", "confirmed"))

    def test_only_a_listed_own_occurrence_of_the_principal_calendar_can_be_read(self):
        snapshot = self.listing()
        for bad in ("outra", "../x", None, 5):
            with self.assertRaises(ValueError, msg=bad):
                self.service.prepare(
                    "google", "series", {"snapshot_id": snapshot["snapshot_id"], "event_id": bad}
                )
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google", "series", {"snapshot_id": "expirado", "event_id": INSTANCE}
            )
        plain = FakeCalendarHTTP("outlook")
        snapshot = self.listing("outlook", http=plain)
        with self.assertRaises(ValueError):
            self.service.prepare(
                "outlook",
                "series",
                {"snapshot_id": snapshot["snapshot_id"], "event_id": snapshot["events"][0]["id"]},
            )

    def test_a_series_from_another_calendar_cannot_be_read(self):
        http = SecondaryHTTP("google")
        http.secondary_raw = [occurrence("google")]
        self.worker.http["google"] = http
        self.vault.items["google"] = connection("google")
        self.perform("restore", "google")
        self.perform("list", "google", **form(), calendar="equipe@group.calendar.google.com")
        snapshot = deepcopy(self.service.status()["accounts"]["google"]["snapshot"])
        with self.assertRaisesRegex(ValueError, "não principal"):
            self.service.prepare(
                "google", "series", {"snapshot_id": snapshot["snapshot_id"], "event_id": INSTANCE}
            )

    def test_the_series_edit_is_bound_to_the_read_version_and_changes_text_only(self):
        for provider in ("google", "outlook"):
            series = self.read_series(provider)
            review = self.service.prepare(
                provider,
                "update",
                {
                    "series_id": series["series_id"],
                    "title": "Série renomeada",
                    "body": "",
                    "location": "Sala 9",
                },
            )
            preview = review["preview"]
            self.assertEqual(preview["scope"], "series")
            self.assertEqual(preview["original"]["id"], MASTER)
            self.assertEqual(preview["spec"]["start"], series["master"]["start"])
            self.assertIn("TODA a série", self.service.summary(review))
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual(
                (last["action"], last["state"], last["remote_id"]), ("update", "confirmed", MASTER)
            )
            account = self.service.status()["accounts"][provider]
            self.assertIsNone(account["series"])
            self.assertIsNone(account["snapshot"])
            http = self.worker.http[provider]
            patch = [c for c in http.calls if c[0] == "PATCH"][-1]
            self.assertEqual(unquote(urlsplit(patch[1]).path).rsplit("/", 1)[-1], MASTER)
            self.assertFalse({"start", "end"} & set(patch[2]["body"]))

    def test_deleting_the_whole_series_is_bound_to_the_read_master(self):
        # Phase 15.3.
        for provider in ("google", "outlook"):
            series = self.read_series(provider)
            review = self.service.prepare(provider, "delete", {"series_id": series["series_id"]})
            self.assertEqual((review["preview"]["scope"], review["preview"]["original"]["id"]), ("series", MASTER))
            self.assertIn("SÉRIE INTEIRA", self.service.summary(review))
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual((last["action"], last["state"], last["remote_id"]), ("delete", "confirmed", MASTER), self.service.status()["message"])
            self.assertIsNone(self.service.status()["accounts"][provider]["series"])
            deletes = [c for c in self.worker.http[provider].calls if c[0] == "DELETE"]
            self.assertEqual(unquote(urlsplit(deletes[-1][1]).path).rsplit("/", 1)[-1], MASTER)
        with self.assertRaises(ValueError):
            self.service.prepare("google", "delete", {"series_id": "expirado"})

    def test_unchanged_invalid_or_stale_series_edits_cannot_be_reviewed(self):
        series = self.read_series()
        master = series["master"]
        base = {
            "series_id": series["series_id"],
            "title": master["title"],
            "body": master["body"],
            "location": master["location"],
        }
        for bad in (
            base,
            {**base, "title": ""},
            {**base, "title": "x" * 201},
            {**base, "body": "x" * 2001},
            {**base, "location": "x" * 301},
            {**base, "title": 5},
            {**base, "title": "Novo", "series_id": "expirado"},
        ):
            with self.assertRaises(ValueError, msg=bad):
                self.service.prepare("google", "update", bad)
        self.service._series["google"]["expires"] = 0
        with self.assertRaises(ValueError):
            self.service.prepare("google", "update", {**base, "title": "Novo"})

    def test_extra_fields_cannot_move_the_series_and_the_review_expires_with_the_read(self):
        series = self.read_series()
        review = self.service.prepare(
            "google",
            "update",
            {
                "series_id": series["series_id"],
                "title": "Novo",
                "body": "",
                "location": "",
                "start": "2031-05-05T10:00:00Z",
                "end": "2031-05-05T11:00:00Z",
                "recurrence": ["RRULE:FREQ=DAILY"],
            },
        )
        spec = review["preview"]["spec"]
        self.assertEqual(
            (spec["start"], spec["end"]), (series["master"]["start"], series["master"]["end"])
        )
        self.assertNotIn("recurrence", json.dumps(review["preview"]["spec"]))
        self.service._drafts.clear()
        self.service._series["google"]["expires"] = time.monotonic() + 20
        short = self.service.prepare(
            "google",
            "update",
            {"series_id": series["series_id"], "title": "Novo", "body": "", "location": ""},
        )
        self.assertLessEqual(short["expires_in"], 20)

    def test_a_tampered_stored_read_is_not_enough_to_review_an_edit(self):
        series = self.read_series()
        self.service._series["google"]["public"]["master"]["master_editable"] = False
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google",
                "update",
                {"series_id": series["series_id"], "title": "Novo", "body": "", "location": ""},
            )

    def test_an_implausible_worker_answer_is_never_stored_as_a_series(self):
        snapshot = self.listing()
        for answer in (
            {"id": "outro", "master_editable": True},
            {"id": MASTER, "master_editable": False},
            "texto",
        ):
            self.service.worker = lambda value, cancel, a=answer: {
                "connection": connection("google"),
                "master": a,
            }
            review = self.service.prepare(
                "google", "series", {"snapshot_id": snapshot["snapshot_id"], "event_id": INSTANCE}
            )
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            self.assertIsNone(self.service.status()["accounts"]["google"]["series"], answer)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual(last["state"], "uncertain")

    def test_a_read_only_account_cannot_read_or_edit_a_series(self):
        snapshot = self.listing(writable=False)
        with self.assertRaises(ValueError):
            self.service.prepare(
                "google", "series", {"snapshot_id": snapshot["snapshot_id"], "event_id": INSTANCE}
            )

    def test_the_series_read_is_forgotten_on_discard_disconnect_and_not_persisted(self):
        self.read_series()
        text = self.service.path.read_text()
        for private in ("Evento sintético", GOOGLE_RULE[0]):
            self.assertNotIn(private, text)
        self.service.discard()
        self.assertIsNone(self.service.status()["accounts"]["google"]["series"])
        self.read_series()
        self.perform("disconnect", "google")
        self.assertIsNone(self.service.status()["accounts"]["google"]["series"])

    def test_the_occurrence_edit_still_works_independently(self):
        snapshot = self.listing()
        review = self.service.prepare(
            "google",
            "update",
            {"snapshot_id": snapshot["snapshot_id"], "event_id": INSTANCE, **form()},
        )
        self.assertEqual(review["preview"]["scope"], "occurrence")
