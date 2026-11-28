"""Editing one occurrence of a recurring series: exact, versioned, never the series itself."""

from copy import deepcopy
from urllib.parse import unquote, urlsplit

from jarvis_core.calendar_providers import event, execute
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_calendar_secondary import SecondaryHTTP
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

MASTER = "mastersid"
INSTANCE = "inst-1"


def occurrence(provider, **change):
    raw = raw_event(provider, INSTANCE)
    if provider == "google":
        raw.update(recurringEventId=MASTER, originalStartTime={"dateTime": "2030-01-01T09:00:00Z"})
    else:
        raw.update(type="occurrence", seriesMasterId=MASTER)
    raw.update(change)
    return raw


class SeriesHTTP(FakeCalendarHTTP):
    def __init__(self, provider):
        super().__init__(provider)
        self.raw = occurrence(provider, id=INSTANCE)


def spec(**change):
    base = {
        "title": "Título só desta ocorrência",
        "body": "Texto sintético",
        "location": "Local sintético",
        "start": "2030-01-01T09:00:00Z",
        "end": "2030-01-01T10:00:00Z",
    }
    return {**base, **change}


def update(provider, http, new, original=None, writable=True):
    original = original or event(provider, http.raw)
    return execute(
        {
            "kind": "operation",
            "provider": provider,
            "connection": connection(provider, writable),
            "action": "update",
            "original": original,
            "spec": new,
            "operation_id": "op",
        },
        http,
    )


class ClassificationTests(OfflineCase):
    def test_an_occurrence_is_editable_as_an_occurrence_never_as_a_plain_event(self):
        for provider in ("google", "outlook"):
            shown = event(provider, occurrence(provider))
            self.assertFalse(shown["editable"], provider)
            self.assertTrue(shown["series_editable"], provider)
            self.assertEqual(shown["series"], {"master_id": MASTER})

    def test_a_plain_event_keeps_its_old_classification(self):
        for provider in ("google", "outlook"):
            shown = event(provider, raw_event(provider))
            self.assertTrue(shown["editable"])
            self.assertFalse(shown["series_editable"])
            self.assertIsNone(shown["series"])

    def test_masters_and_unsuitable_occurrences_are_not_editable_at_all(self):
        cases = {
            "google": [
                {"recurrence": ["RRULE:FREQ=DAILY"]},
                {"attendees": [{"email": "a@example.invalid"}]},
                {"conferenceData": {"x": 1}},
                {"organizer": {"self": False}},
                {"status": "cancelled"},
                {"eventType": "outOfOffice"},
                {"start": {"date": "2030-01-01"}, "end": {"date": "2030-01-02"}},
                {"etag": ""},
                {"summary": "x" * 201},
            ],
            "outlook": [
                {"type": "seriesMaster"},
                {"type": "occurrence", "seriesMasterId": ""},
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
                shown = event(provider, occurrence(provider, **change))
                self.assertFalse(shown["series_editable"], (provider, change))
                self.assertFalse(shown["editable"], (provider, change))

    def test_outlook_exceptions_count_as_occurrences(self):
        shown = event("outlook", occurrence("outlook", type="exception"))
        self.assertTrue(shown["series_editable"])


class UpdateTests(OfflineCase):
    def test_only_the_changed_fields_go_to_the_occurrence_with_its_own_version(self):
        for provider in ("google", "outlook"):
            http = SeriesHTTP(provider)
            result = update(provider, http, spec())
            self.assertTrue(result["verified"], provider)
            patch = next(c for c in http.calls if c[0] == "PATCH")
            self.assertEqual(unquote(urlsplit(patch[1]).path).rsplit("/", 1)[-1], INSTANCE)
            self.assertNotIn(MASTER, patch[1])
            body = patch[2]["body"]
            self.assertEqual(
                set(body), {"summary"} if provider == "google" else {"subject"}, provider
            )
            self.assertEqual(patch[2]["etag"], '"v1"' if provider == "google" else 'W/"v1"')
            self.assertTrue(all(MASTER not in c[1] for c in http.calls), "the series is never read")

    def test_an_occurrence_can_move_in_time_without_touching_the_series(self):
        http = SeriesHTTP("google")
        update(
            "google",
            http,
            spec(
                title="Evento sintético", start="2030-01-01T11:00:00Z", end="2030-01-01T12:00:00Z"
            ),
        )
        body = next(c for c in http.calls if c[0] == "PATCH")[2]["body"]
        self.assertEqual(set(body), {"start", "end"})

    def test_deleting_or_responding_to_an_occurrence_is_not_possible(self):
        for provider in ("google", "outlook"):
            http = SeriesHTTP(provider)
            original = event(provider, http.raw)
            for action, extra in (
                ("delete", {}),
                ("respond", {"response": "declined", "notify": False}),
            ):
                with self.assertRaises(ValueError, msg=(provider, action)):
                    execute(
                        {
                            "kind": "operation",
                            "provider": provider,
                            "connection": connection(provider),
                            "action": action,
                            "original": original,
                            **extra,
                        },
                        http,
                    )
            self.assertEqual([c[0] for c in http.calls].count("DELETE"), 0)
            self.assertEqual([c[0] for c in http.calls].count("PATCH"), 0)

    def test_a_change_since_the_review_blocks_the_write(self):
        http = SeriesHTTP("google")
        original = event("google", http.raw)
        http.raw["summary"] = "Alterado pelo provedor"
        with self.assertRaises(ValueError):
            update("google", http, spec(), original=original)
        self.assertNotIn("PATCH", [c[0] for c in http.calls])

    def test_a_master_that_is_not_an_occurrence_is_refused(self):
        http = SeriesHTTP("google")
        http.raw["recurrence"] = ["RRULE:FREQ=DAILY"]
        with self.assertRaises(ValueError):
            update("google", http, spec())
        self.assertNotIn("PATCH", [c[0] for c in http.calls])

    def test_a_lost_or_diverging_update_is_never_confirmed(self):
        http = SeriesHTTP("outlook")
        http.conflict = True
        with self.assertRaises(ValueError):
            update("outlook", http, spec())

    def test_read_only_accounts_cannot_edit_occurrences(self):
        with self.assertRaises(ValueError):
            update("google", SeriesHTTP("google"), spec(), writable=False)

    def test_occurrences_of_other_calendars_stay_read_only(self):
        http = SecondaryHTTP("google")
        http.secondary_raw = [occurrence("google")]
        result = execute(
            {
                "kind": "operation",
                "provider": "google",
                "connection": connection("google"),
                "action": "list",
                "query": {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"},
                "calendar": {"id": "equipe@group.calendar.google.com", "name": "x"},
            },
            http,
        )
        self.assertFalse(result["events"][0]["series_editable"])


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

    def listing(self, provider, http):
        self.worker.http[provider] = http
        self.vault.items[provider] = connection(provider)
        self.perform("restore", provider)
        self.perform("list", provider, **form())
        return self.service.status()["accounts"][provider]["snapshot"]

    def edit(self, provider, snapshot, action="update", **extra):
        parameters = {
            "snapshot_id": snapshot["snapshot_id"],
            "event_id": snapshot["events"][0]["id"],
            **extra,
        }
        return self.service.prepare(provider, action, parameters)

    def test_the_review_says_it_is_one_occurrence_and_confirming_updates_only_it(self):
        for provider in ("google", "outlook"):
            snapshot = self.listing(provider, SeriesHTTP(provider))
            self.assertTrue(snapshot["events"][0]["series_editable"])
            review = self.edit(provider, snapshot, **form())
            self.assertEqual(review["preview"]["scope"], "occurrence")
            self.assertIn("SOMENTE esta ocorrência", self.service.summary(review))
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual(
                (last["action"], last["state"], last["remote_id"]),
                ("update", "confirmed", INSTANCE),
            )
            self.assertIsNone(self.service.status()["accounts"][provider]["snapshot"])
            http = self.worker.http[provider]
            self.assertTrue(all(MASTER not in call[1] for call in http.calls))

    def test_confirming_an_occurrence_deletion_deletes_only_it(self):
        for provider in ("google", "outlook"):
            snapshot = self.listing(provider, SeriesHTTP(provider))
            review = self.edit(provider, snapshot, "delete")
            self.assertIn("SOMENTE esta ocorrência", self.service.summary(review))
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual((last["action"], last["state"], last["remote_id"]), ("delete", "confirmed", INSTANCE))
            http = self.worker.http[provider]
            deletes = [call for call in http.calls if call[0] == "DELETE"]
            self.assertEqual(len(deletes), 1)
            self.assertIn(INSTANCE, deletes[0][1])
            self.assertTrue(all(MASTER not in call[1] for call in http.calls))

    def test_answering_an_occurrence_cannot_be_reviewed_and_deleting_is_scoped_to_it(self):
        snapshot = self.listing("google", SeriesHTTP("google"))
        with self.assertRaises(ValueError):
            self.edit("google", snapshot, "respond", response="declined", notify=False)
        review = self.edit("google", snapshot, "delete")  # phase 15.3: only this occurrence
        self.assertEqual(review["preview"]["scope"], "occurrence")

    def test_plain_events_are_reviewed_as_before_without_a_scope(self):
        http = FakeCalendarHTTP("google")
        snapshot = self.listing("google", http)
        review = self.edit("google", snapshot, **form())
        self.assertNotIn("scope", review["preview"])
        self.assertNotIn("ocorrência", self.service.summary(review))
        self.edit("google", snapshot, "delete")

    def test_occurrences_from_another_calendar_cannot_be_edited(self):
        http = SecondaryHTTP("google")
        http.secondary_raw = [occurrence("google")]
        self.worker.http["google"] = http
        self.vault.items["google"] = connection("google")
        self.perform("restore", "google")
        self.perform("list", "google", **form(), calendar="equipe@group.calendar.google.com")
        snapshot = deepcopy(self.service.status()["accounts"]["google"]["snapshot"])
        with self.assertRaisesRegex(ValueError, "não principal"):
            self.edit("google", snapshot, **form())
