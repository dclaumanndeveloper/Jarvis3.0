"""Answering invitations: only the user's own response changes, reviewed, versioned, verified."""

import json
from copy import deepcopy

from jarvis_core.calendar_providers import MAX_ATTENDEES, event, execute, invitation
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection, raw_event
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

ORGANIZER = "chefe@example.invalid"
GUEST = "colega@example.invalid"
SELF = "synthetic@example.invalid"


def invite(provider, status="needsAction"):
    raw = raw_event(provider)
    if provider == "google":
        raw.update(
            organizer={"email": ORGANIZER, "self": False},
            attendees=[
                {"email": GUEST, "responseStatus": "accepted", "optional": True},
                {"email": SELF, "self": True, "responseStatus": status, "comment": "ok"},
            ],
        )
    else:
        answer = {"needsAction": "notResponded", "tentative": "tentativelyAccepted"}.get(
            status, status
        )
        raw.update(
            isOrganizer=False,
            attendees=[{"emailAddress": {"address": GUEST}}],
            responseStatus={"response": answer, "time": "2030-01-01T00:00:00Z"},
        )
    return raw


class InviteHTTP(FakeCalendarHTTP):
    VERBS = {
        "accept": "accepted",
        "decline": "declined",
        "tentativelyAccept": "tentativelyAccepted",
    }

    def __init__(self, provider, status="needsAction"):
        super().__init__(provider)
        self.raw = invite(provider, status)
        self.refuse = self.ignore = False

    def __call__(self, method, url, **parameters):
        verb = url.rsplit("/", 1)[-1]
        if method == "POST" and verb in self.VERBS:
            self.calls.append((method, url, deepcopy(parameters)))
            if self.refuse:
                return 400, {}
            if not self.ignore:
                self.raw["responseStatus"] = {"response": self.VERBS[verb]}
            return 202, {}
        if method == "PATCH" and self.ignore:
            self.calls.append((method, url, deepcopy(parameters)))
            return 200, {}
        if method == "PATCH" and self.refuse:
            return 403, {}
        return super().__call__(method, url, **parameters)


def respond(provider, http, answer="accepted", notify=False, writable=True, original=None):
    original = original or event(provider, http.raw)
    return execute(
        {
            "kind": "operation",
            "provider": provider,
            "connection": connection(provider, writable),
            "action": "respond",
            "original": original,
            "response": answer,
            "notify": notify,
        },
        http,
    )


class ClassificationTests(OfflineCase):
    def test_each_provider_status_maps_to_the_same_three_answers(self):
        for status in ("needsAction", "accepted", "declined", "tentative"):
            for provider in ("google", "outlook"):
                found = invitation(provider, invite(provider, status))
                self.assertEqual(found, {"status": status, "can_respond": True}, (provider, status))

    def test_only_a_received_invitation_can_be_answered(self):
        mine = raw_event("google")
        self.assertIsNone(invitation("google", mine))
        for change in (
            {"organizer": {"self": True}},
            {"status": "cancelled"},
            {"attendees": []},
            {"attendees": [{"email": GUEST, "responseStatus": "accepted"}]},
            {"attendees": [{"self": True, "responseStatus": "x"}]},
            {"attendees": [{"self": True, "responseStatus": "accepted"}] * 2},
            {
                "attendees": [{"email": "a@example.invalid"}] * MAX_ATTENDEES
                + [{"email": SELF, "self": True, "responseStatus": "needsAction"}]
            },
            {"attendees": "texto"},
        ):
            self.assertIsNone(invitation("google", {**invite("google"), **change}), change)
        for change in (
            {"isOrganizer": True},
            {"isCancelled": True},
            {"isDraft": True},
            {"responseStatus": {"response": "organizer"}},
            {"responseStatus": {"response": "outra"}},
            {"responseStatus": "texto"},
            {"responseStatus": None},
        ):
            self.assertIsNone(invitation("outlook", {**invite("outlook"), **change}), change)

    def test_the_event_exposes_only_the_users_own_answer_never_people(self):
        for provider in ("google", "outlook"):
            shown = event(provider, invite(provider))
            self.assertEqual(shown["rsvp"], {"status": "needsAction", "can_respond": True})
            self.assertFalse(shown["editable"], "an invitation is not an editable event")
            blob = json.dumps(shown)
            for person in (ORGANIZER, GUEST):
                self.assertNotIn(person, blob)


class GoogleRespondTests(OfflineCase):
    def test_only_the_users_attendee_entry_changes_and_the_version_is_enforced(self):
        http = InviteHTTP("google")
        result = respond("google", http, "declined")
        self.assertTrue(result["verified"])
        patch = next(call for call in http.calls if call[0] == "PATCH")
        self.assertIn("sendUpdates=none", patch[1])
        self.assertEqual(patch[2]["etag"], '"v1"')
        sent = patch[2]["body"]
        self.assertEqual(set(sent), {"attendees"}, "nothing but the attendee list is written")
        guest, me = sent["attendees"]
        self.assertEqual(guest, invite("google")["attendees"][0], "other guests are untouched")
        self.assertEqual(
            (me["responseStatus"], me["comment"], me["email"]), ("declined", "ok", SELF)
        )

    def test_notifying_the_organizer_is_an_explicit_choice(self):
        for notify, expected in ((False, "sendUpdates=none"), (True, "sendUpdates=all")):
            http = InviteHTTP("google")
            respond("google", http, "declined", notify)
            patch = next(call for call in http.calls if call[0] == "PATCH")
            self.assertIn(expected, patch[1])

    def test_the_event_is_read_again_and_a_change_since_the_review_blocks_the_write(self):
        http = InviteHTTP("google")
        original = event("google", http.raw)
        http.raw["summary"] = "Reunião movida pelo organizador"
        with self.assertRaises(ValueError):
            respond("google", http, original=original)
        self.assertEqual([c[0] for c in http.calls], ["GET"], "no write was sent")

    def test_refusal_a_lost_effect_and_bad_input_are_failures_never_retried(self):
        http = InviteHTTP("google")
        http.refuse = True
        with self.assertRaises(ValueError):
            respond("google", http)
        self.assertEqual([c[0] for c in http.calls].count("PATCH"), 0)
        http = InviteHTTP("google")
        http.ignore = True
        with self.assertRaises(ValueError) as caught:
            respond("google", http)
        self.assertIn("incerto", str(caught.exception))
        self.assertEqual([c[0] for c in http.calls].count("PATCH"), 1)
        for answer, notify in (("maybe", False), ("accepted", "yes"), ("needsAction", False)):
            with self.assertRaises(ValueError, msg=(answer, notify)):
                respond("google", InviteHTTP("google"), answer, notify)
        with self.assertRaises(ValueError):
            respond("google", InviteHTTP("google", "accepted"), "accepted")

    def test_read_only_connections_and_plain_events_cannot_respond(self):
        with self.assertRaises(ValueError):
            respond("google", InviteHTTP("google"), writable=False)
        plain = FakeCalendarHTTP("google")
        with self.assertRaises(ValueError):
            respond("google", plain)
        self.assertNotIn("PATCH", [c[0] for c in plain.calls])


class OutlookRespondTests(OfflineCase):
    def test_each_answer_uses_its_own_graph_action_and_the_notify_flag(self):
        for answer, verb in (
            ("accepted", "accept"),
            ("declined", "decline"),
            ("tentative", "tentativelyAccept"),
        ):
            for notify in (False, True):
                http = InviteHTTP("outlook")
                self.assertTrue(respond("outlook", http, answer, notify)["verified"])
                post = next(call for call in http.calls if call[0] == "POST")
                self.assertTrue(post[1].endswith("/event-1/" + verb))
                self.assertEqual(post[2]["body"], {"comment": "", "sendResponse": notify})
                self.assertNotIn("etag", post[2])

    def test_refusal_and_lost_effect_are_not_confirmed(self):
        http = InviteHTTP("outlook")
        http.refuse = True
        with self.assertRaises(ValueError):
            respond("outlook", http)
        http = InviteHTTP("outlook")
        http.ignore = True
        with self.assertRaises(ValueError) as caught:
            respond("outlook", http)
        self.assertIn("incerto", str(caught.exception))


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
        receipt = self.apply(self.service.prepare(provider, action, parameters))
        self.assertEqual(receipt.state.value, "dispatched")
        self.join(self.service)

    def open(self, provider="google", status="needsAction", writable=True):
        if provider not in self.service._sessions:
            self.vault.items[provider] = connection(provider, writable)
            self.perform("restore", provider)
        self.worker.http[provider] = InviteHTTP(provider, status)
        self.perform("list", provider, **form())
        return self.service.status()["accounts"][provider]["snapshot"]

    def ask(self, snapshot, provider="google", **extra):
        parameters = {
            "snapshot_id": snapshot["snapshot_id"],
            "event_id": snapshot["events"][0]["id"],
            "response": "accepted",
            "notify": False,
            **extra,
        }
        return self.service.prepare(provider, "respond", parameters)

    def test_the_review_shows_the_exact_answer_and_whether_the_organizer_is_told(self):
        snapshot = self.open()
        self.assertEqual(snapshot["events"][0]["rsvp"]["status"], "needsAction")
        review = self.ask(snapshot, notify=True)
        preview = review["preview"]
        self.assertEqual((preview["response"], preview["notify"]), ("accepted", True))
        self.assertEqual(preview["original"]["title"], "Evento sintético")
        self.assertIn("avisando", self.service.summary(review))
        self.assertNotIn("synthetic-access", json.dumps(review))
        self.assertEqual(self.ask(snapshot)["preview"]["notify"], False)

    def test_confirming_answers_once_records_it_and_invalidates_the_snapshot(self):
        for provider in ("google", "outlook"):
            snapshot = self.open(provider)
            review = self.ask(snapshot, provider, response="tentative")
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            last = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual(
                (last["action"], last["state"], last["remote_id"]),
                ("respond", "confirmed", "event-1"),
            )
            self.assertIsNone(self.service.status()["accounts"][provider]["snapshot"])
            self.assertEqual(self.worker.calls[-1]["response"], "tentative")
            with self.assertRaises(ValueError):
                self.apply(review)

    def test_only_a_listed_invitation_with_a_new_answer_can_be_reviewed(self):
        snapshot = self.open()
        for bad in (
            {"event_id": "outro-id"},
            {"event_id": "../x"},
            {"response": "maybe"},
            {"response": None},
            {"notify": "sim"},
            {"notify": None},
            {"snapshot_id": "expirado"},
        ):
            with self.assertRaises(ValueError, msg=bad):
                self.ask(snapshot, **bad)
        accepted = self.open(status="accepted")
        with self.assertRaises(ValueError):
            self.ask(accepted)  # already accepted
        self.ask(accepted, response="declined")

    def test_plain_events_and_read_only_accounts_are_not_answerable(self):
        self.vault.items["google"] = connection("google", True)
        self.perform("restore")
        self.perform("list", **form())
        plain = self.service.status()["accounts"]["google"]["snapshot"]
        with self.assertRaises(ValueError):
            self.ask(plain)
        readonly = ExternalCalendars(
            self.root / "ro",
            self.registry,
            vault=FakeVault(),
            worker=FakeCalendarWorker(),
            oauth_factory=FakeOAuth,
        )
        self.addCleanup(readonly.close)
        readonly.vault.items["google"] = connection("google", False)
        readonly.worker.http["google"] = InviteHTTP("google")
        for action, extra in (("restore", {}), ("list", form())):
            review = readonly.prepare("google", action, extra)
            readonly(
                proposal(
                    readonly.capability(review),
                    "apply",
                    {k: review[k] for k in ("request_id", "payload_hash")},
                )
            )
            self.join(readonly)
        snapshot = readonly.status()["accounts"]["google"]["snapshot"]
        with self.assertRaises(ValueError):
            readonly.prepare(
                "google",
                "respond",
                {
                    "snapshot_id": snapshot["snapshot_id"],
                    "event_id": "event-1",
                    "response": "declined",
                    "notify": False,
                },
            )

    def test_a_lost_answer_is_uncertain_and_never_repeated(self):
        snapshot = self.open()
        self.worker.http["google"].ignore = True
        self.assertEqual(self.apply(self.ask(snapshot)).state.value, "dispatched")
        self.join(self.service)
        last = list(self.service.journal()["operations"].values())[-1]
        self.assertEqual(last["state"], "uncertain")
        self.assertEqual(sum(c[0] == "PATCH" for c in self.worker.http["google"].calls), 1)
