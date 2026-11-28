"""Phase 16.1: editing or cancelling a meeting you organize, which e-mails every guest."""

from jarvis_core.calendar_providers import event, execute
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

GUESTS = ["ana@example.invalid", "bruno@example.invalid"]


def hosted(provider):
    raw = raw_event(provider)
    if provider == "google":
        raw["attendees"] = [
            {"email": "synthetic@example.invalid", "self": True, "organizer": True},
            {"email": "Ana@example.invalid"},
            {"email": "bruno@example.invalid"},
        ]
    else:
        raw["attendees"] = [
            {"emailAddress": {"address": address}, "type": "required"} for address in GUESTS
        ]
    return raw


class GuestHTTP(FakeCalendarHTTP):
    def __init__(self, provider):
        super().__init__(provider)
        self.raw = hosted(provider)


def spec():
    return {
        "title": "Reunião remarcada",
        "body": "Texto sintético",
        "location": "Local sintético",
        "start": "2030-01-01T11:00:00Z",
        "end": "2030-01-01T12:00:00Z",
    }


class ProviderTests(OfflineCase):
    def test_only_your_own_single_meetings_with_guests_are_guest_editable(self):
        for provider in ("google", "outlook"):
            item = event(provider, hosted(provider))
            self.assertEqual(item["guests"], GUESTS)
            self.assertTrue(item["guest_editable"])
            self.assertFalse(item["editable"], "the plain path never touches a meeting")
        other = hosted("google")
        other["organizer"] = {"email": "chefe@example.invalid"}
        self.assertFalse(event("google", other)["guest_editable"])
        self.assertEqual(event("google", other)["guests"], [], "guests of others are not exposed")
        for change in ({"recurrence": ["RRULE:FREQ=DAILY"]}, {"conferenceData": {"x": 1}}):
            self.assertFalse(event("google", {**hosted("google"), **change})["guest_editable"])
        self.assertFalse(
            event("outlook", {**hosted("outlook"), "isOnlineMeeting": True})["guest_editable"]
        )
        self.assertFalse(
            event("outlook", {**hosted("outlook"), "isOrganizer": False})["guest_editable"]
        )
        self.assertEqual(event("google", raw_event("google"))["guests"], [])

    def run_action(self, provider, http, action, **extra):
        return execute(
            {
                "kind": "operation",
                "provider": provider,
                "connection": connection(provider),
                "action": action,
                "original": event(provider, http.raw),
                "scope": "guests",
                **extra,
            },
            http,
        )

    def test_google_is_told_to_notify_and_the_guest_list_never_changes(self):
        http = GuestHTTP("google")
        self.assertTrue(self.run_action("google", http, "update", spec=spec())["verified"])
        patch = next(call for call in http.calls if call[0] == "PATCH")
        self.assertTrue(patch[1].endswith("?sendUpdates=all"))
        self.assertNotIn("attendees", patch[2]["body"])
        http = GuestHTTP("google")
        self.run_action("google", http, "delete")
        delete = next(call for call in http.calls if call[0] == "DELETE")
        self.assertTrue(delete[1].endswith("?sendUpdates=all"))

    def test_without_the_guest_scope_a_meeting_is_never_written(self):
        http = GuestHTTP("outlook")
        with self.assertRaises(ValueError):
            execute(
                {
                    "kind": "operation",
                    "provider": "outlook",
                    "connection": connection("outlook"),
                    "action": "delete",
                    "original": event("outlook", http.raw),
                },
                http,
            )
        self.assertNotIn("DELETE", [call[0] for call in http.calls])

    def test_a_reread_with_other_guests_is_uncertain(self):
        http = GuestHTTP("outlook")
        original = http.__call__

        def drop(method, url, **parameters):
            code, response = original(method, url, **parameters)
            if method == "PATCH":
                http.raw["attendees"] = http.raw["attendees"][:1]
            return code, response

        with self.assertRaisesRegex(ValueError, "convidados"):
            execute(
                {
                    "kind": "operation",
                    "provider": "outlook",
                    "connection": connection("outlook"),
                    "action": "update",
                    "original": event("outlook", http.raw),
                    "scope": "guests",
                    "spec": spec(),
                },
                drop,
            )


class ServiceTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.worker = FakeVault(), FakeCalendarWorker()
        self.service = ExternalCalendars(
            self.root,
            CapabilityRegistry(),
            vault=self.vault,
            worker=self.worker,
            oauth_factory=FakeOAuth,
        )
        self.addCleanup(self.service.close)

    def apply(self, review):
        parameters = {key: review[key] for key in ("request_id", "payload_hash")}
        receipt = self.service(proposal(self.service.capability(parameters), "apply", parameters))
        self.join(self.service)
        return receipt

    def listing(self, provider):
        self.worker.http[provider] = GuestHTTP(provider)
        self.vault.items[provider] = connection(provider)
        self.apply(self.service.prepare(provider, "restore", {}))
        self.apply(self.service.prepare(provider, "list", form()))
        return self.service.status()["accounts"][provider]["snapshot"]

    def test_the_review_names_every_guest_and_needs_the_count_typed_again(self):
        for provider in ("google", "outlook"):
            snapshot = self.listing(provider)
            base = {"snapshot_id": snapshot["snapshot_id"], "event_id": snapshot["events"][0]["id"]}
            for extra in ({}, {"notify_guests": True}, {"notify_guests": True, "confirm_count": 1}):
                with (
                    self.subTest(provider=provider, extra=extra),
                    self.assertRaisesRegex(ValueError, "número exato"),
                ):
                    self.service.prepare(provider, "delete", {**base, **extra})
            review = self.service.prepare(
                provider, "delete", {**base, "notify_guests": True, "confirm_count": 2}
            )
            summary = self.service.summary(
                {key: review[key] for key in ("request_id", "payload_hash")}
            )
            self.assertIn("CANCELA A REUNIÃO E AVISA POR E-MAIL 2 PESSOA(S)", summary)
            for address in GUESTS:
                self.assertIn(address, summary)
            http = self.worker.http[provider]
            self.assertNotIn(
                "DELETE", [call[0] for call in http.calls], "nothing sent before confirming"
            )
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.assertIn("DELETE", [call[0] for call in http.calls])
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual((last["action"], last["state"]), ("delete", "confirmed"))

    def test_editing_a_meeting_is_reviewed_with_the_same_warning(self):
        snapshot = self.listing("google")
        review = self.service.prepare(
            "google",
            "update",
            {
                **form(),
                "snapshot_id": snapshot["snapshot_id"],
                "event_id": snapshot["events"][0]["id"],
                "notify_guests": True,
                "confirm_count": 2,
            },
        )
        self.assertIn(
            "ALTERA A REUNIÃO",
            self.service.summary({key: review[key] for key in ("request_id", "payload_hash")}),
        )
        self.assertEqual(self.apply(review).state.value, "dispatched")
