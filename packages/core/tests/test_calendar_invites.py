"""Phase 15.4: creating an event with attendees is the one reviewed path that e-mails others."""

from jarvis_core.calendar_providers import execute, invitees
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form

GUESTS = ["ana@example.invalid", "bruno@example.invalid"]


class InviteeTests(OfflineCase):
    def test_addresses_are_validated_deduplicated_and_never_the_account(self):
        self.assertEqual(invitees([" ana@example.invalid "]), ["ana@example.invalid"])
        for bad in (
            [],
            "ana@example.invalid",
            ["sem-arroba"],
            ["a@b"],
            ["ana@example.invalid", "ANA@example.invalid"],
            ["x@example.invalid"] * 21,
            ["ana@example.invalid\nBcc: outro@example.invalid"],
            [3],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                invitees(bad)
        with self.assertRaisesRegex(ValueError, "organizador"):
            invitees(["Synthetic@example.invalid"], "synthetic@example.invalid")


class ProviderTests(OfflineCase):
    def spec(self):
        return {
            "title": "Planejamento",
            "body": "Pauta",
            "location": "Sala 1",
            "start": "2030-01-01T12:00:00Z",
            "end": "2030-01-01T13:00:00Z",
        }

    def test_google_is_told_to_notify_and_the_reread_must_list_the_same_guests(self):
        http = FakeCalendarHTTP("google")
        value = {
            "kind": "operation",
            "provider": "google",
            "connection": connection("google"),
            "action": "invite",
            "spec": self.spec(),
            "attendees": GUESTS,
            "operation_id": "a" * 32,
        }
        self.assertTrue(execute(value, http)["verified"])
        post = next(call for call in http.calls if call[0] == "POST")
        self.assertTrue(post[1].endswith("?sendUpdates=all"))
        self.assertEqual([item["email"] for item in post[2]["body"]["attendees"]], GUESTS)

    def test_outlook_attendees_are_required_and_a_divergent_reread_is_uncertain(self):
        http = FakeCalendarHTTP("outlook")
        value = {
            "kind": "operation",
            "provider": "outlook",
            "connection": connection("outlook"),
            "action": "invite",
            "spec": self.spec(),
            "attendees": GUESTS,
            "operation_id": "b" * 32,
        }
        self.assertTrue(execute(value, http)["verified"])
        post = next(call for call in http.calls if call[0] == "POST")
        self.assertEqual(
            [item["emailAddress"]["address"] for item in post[2]["body"]["attendees"]], GUESTS
        )
        self.assertEqual({item["type"] for item in post[2]["body"]["attendees"]}, {"required"})
        http = FakeCalendarHTTP("outlook")
        original = http.__call__

        def drop_one(method, url, **parameters):
            code, response = original(method, url, **parameters)
            if method == "GET" and isinstance(response, dict) and response.get("attendees"):
                response["attendees"] = response["attendees"][:1]
            return code, response

        with self.assertRaisesRegex(ValueError, "incerto"):
            execute({**value, "operation_id": "c" * 32}, drop_one)

    def test_read_only_accounts_and_secondary_calendars_cannot_invite(self):
        value = {
            "kind": "operation",
            "provider": "google",
            "action": "invite",
            "spec": self.spec(),
            "attendees": GUESTS,
            "operation_id": "d" * 32,
        }
        with self.assertRaises(ValueError):
            execute(
                {**value, "connection": connection("google", writable=False)},
                FakeCalendarHTTP("google"),
            )
        with self.assertRaises(ValueError):
            execute(
                {
                    **value,
                    "connection": connection("google"),
                    "calendar": {"id": "x@group.calendar.google.com", "can_edit": True},
                },
                FakeCalendarHTTP("google"),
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

    def restore(self, provider, writable=True):
        self.vault.items[provider] = connection(provider, writable)
        review = self.service.prepare(provider, "restore", {})
        self.apply(review)

    def apply(self, review):
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        receipt = self.service(proposal(self.service.capability(sealed), "apply", sealed))
        self.join(self.service)
        return receipt

    def test_the_review_lists_every_address_and_needs_the_count_typed_again(self):
        self.restore("google")
        with self.assertRaisesRegex(ValueError, "número exato"):
            self.service.prepare("google", "invite", {**form(), "attendees": GUESTS})
        with self.assertRaisesRegex(ValueError, "número exato"):
            self.service.prepare(
                "google", "invite", {**form(), "attendees": GUESTS, "confirm_count": 1}
            )
        review = self.service.prepare(
            "google", "invite", {**form(), "attendees": GUESTS, "confirm_count": 2}
        )
        self.assertEqual(review["preview"]["attendees"], GUESTS)
        summary = self.service.summary({key: review[key] for key in ("request_id", "payload_hash")})
        self.assertIn("ENVIA CONVITE POR E-MAIL A 2 PESSOA(S)", summary)
        for address in GUESTS:
            self.assertIn(address, summary)
        self.assertEqual(
            [c for c in self.worker.calls if c.get("action") == "invite"],
            [],
            "nothing sent before confirming",
        )
        self.assertEqual(self.apply(review).state.value, "dispatched")
        last = list(self.service.journal()["operations"].values())[-1]
        self.assertEqual((last["action"], last["state"]), ("invite", "confirmed"))

    def test_read_only_accounts_secondary_calendars_and_oneself_are_refused(self):
        self.restore("outlook", writable=False)
        with self.assertRaisesRegex(ValueError, "somente para leitura"):
            self.service.prepare(
                "outlook", "invite", {**form(), "attendees": GUESTS, "confirm_count": 2}
            )
        self.restore("google")
        with self.assertRaisesRegex(ValueError, "principal"):
            self.service.prepare(
                "google",
                "invite",
                {
                    **form(),
                    "attendees": GUESTS,
                    "confirm_count": 2,
                    "calendar": "x@group.calendar.google.com",
                },
            )
        with self.assertRaisesRegex(ValueError, "organizador"):
            self.service.prepare(
                "google",
                "invite",
                {**form(), "attendees": ["synthetic@example.invalid"], "confirm_count": 1},
            )
