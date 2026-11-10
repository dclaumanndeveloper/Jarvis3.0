import time
from copy import deepcopy
from urllib.parse import urlsplit

from jarvis_core.calendar_providers import BASES, TOKEN_URLS, event, execute
from regression_helpers import OfflineCase


def connection(provider="google", writable=True):
    return {
        "provider": provider,
        "client_id": "synthetic-client",
        "client_secret": "",
        "writable": writable,
        "access_token": "synthetic-access",
        "refresh_token": "synthetic-refresh",
        "subject": "synthetic-subject",
        "label": "synthetic@example.invalid",
        "expires_at": time.time() + 3600,
    }


def raw_event(provider, identifier="event-1"):
    if provider == "google":
        return {
            "id": identifier,
            "summary": "Evento sintético",
            "description": "Texto sintético",
            "location": "Local sintético",
            "start": {"dateTime": "2030-01-01T09:00:00Z"},
            "end": {"dateTime": "2030-01-01T10:00:00Z"},
            "etag": '"v1"',
            "organizer": {"self": True},
            "status": "confirmed",
        }
    return {
        "id": identifier,
        "subject": "Evento sintético",
        "body": {"contentType": "text", "content": "Texto sintético"},
        "location": {"displayName": "Local sintético"},
        "start": {"dateTime": "2030-01-01T09:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2030-01-01T10:00:00", "timeZone": "UTC"},
        "@odata.etag": 'W/"v1"',
        "isOrganizer": True,
        "type": "singleInstance",
    }


class FakeCalendarHTTP:
    def __init__(self, provider):
        self.provider, self.raw = provider, raw_event(provider)
        self.calls, self.partial, self.conflict = [], False, False
        self.after_send_error, self.refresh_scope, self.token_error = False, None, False

    def __call__(self, method, url, **parameters):
        self.calls.append((method, url, deepcopy(parameters)))
        if url == TOKEN_URLS[self.provider]:
            if self.token_error:
                return 400, {}
            response = {
                "access_token": "synthetic-new-access",
                "refresh_token": "synthetic-new-refresh",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
            if self.refresh_scope is not None:
                response["scope"] = self.refresh_scope
            return 200, response
        if "userinfo" in url:
            return 200, {"sub": "synthetic-subject", "email": "synthetic@example.invalid"}
        if url.startswith("https://graph.microsoft.com/v1.0/me?"):
            return 200, {"id": "synthetic-subject", "mail": "synthetic@example.invalid"}
        if method == "GET" and (
            "calendarView?" in url
            or (urlsplit(url).path == urlsplit(BASES[self.provider]).path and "?" in url)
        ):
            key = "items" if self.provider == "google" else "value"
            response = {key: [deepcopy(self.raw)] if self.raw else []}
            if self.partial:
                response["nextPageToken" if self.provider == "google" else "@odata.nextLink"] = (
                    "never-follow-this"
                )
            return 200, response
        if method == "GET":
            return (200, deepcopy(self.raw)) if self.raw else (404, {})
        if method == "POST":
            body = parameters["body"]
            identifier = body.get("id", "new-outlook-id")
            self.raw = {**raw_event(self.provider, identifier), **body}
            if self.after_send_error:
                raise OSError("Synthetic reply loss")
            return 201, deepcopy(self.raw)
        if method in {"PATCH", "DELETE"}:
            if self.conflict:
                return 412, {}
            expected = self.raw["etag" if self.provider == "google" else "@odata.etag"]
            if parameters.get("etag") != expected:
                raise AssertionError("Conditional mutation required")
            if method == "DELETE":
                self.raw = None
                return 204, {}
            self.raw.update(parameters["body"])
            self.raw["etag" if self.provider == "google" else "@odata.etag"] = '"v2"'
            return 200, deepcopy(self.raw)
        raise AssertionError("Unexpected provider request")


class CalendarProviderTests(OfflineCase):
    def test_read_only_mode_keeps_write_blocked_even_with_prior_broader_grant(self):
        fake = FakeCalendarHTTP("outlook")
        config = connection("outlook", writable=False)
        config["expires_at"] = 0
        fake.refresh_scope = "https://graph.microsoft.com/Calendars.ReadWrite User.Read"
        result = execute(
            {
                "kind": "operation",
                "provider": "outlook",
                "connection": config,
                "action": "list",
                "query": {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"},
            },
            fake,
        )
        self.assertFalse(result["connection"]["writable"])
        with self.assertRaises(ValueError):
            execute(
                {
                    "kind": "operation",
                    "provider": "outlook",
                    "connection": result["connection"],
                    "action": "create",
                },
                fake,
            )

    def test_google_deleted_tombstone_is_verified_without_retry(self):
        fake = FakeCalendarHTTP("google")
        original = event("google", fake.raw)

        def http(method, url, **parameters):
            code, response = fake(method, url, **parameters)
            if code == 404:
                return 200, {"id": original["id"], "status": "cancelled"}
            return code, response

        result = execute(
            {
                "kind": "operation",
                "provider": "google",
                "connection": connection(),
                "action": "delete",
                "original": original,
            },
            http,
        )
        self.assertTrue(result["verified"])
        self.assertEqual([call[0] for call in fake.calls], ["GET", "DELETE", "GET"])

    def test_exchange_uses_pkce_fixed_endpoints_and_verifies_identity_for_both(self):
        for provider in ("google", "outlook"):
            fake = FakeCalendarHTTP(provider)
            result = execute(
                {
                    "kind": "exchange",
                    "provider": provider,
                    "connection": connection(provider),
                    "code": "synthetic-code",
                    "verifier": "synthetic-verifier",
                    "redirect_uri": "http://127.0.0.1:1234/oauth/callback",
                },
                fake,
            )
            self.assertEqual(fake.calls[0][0:2], ("POST", TOKEN_URLS[provider]))
            self.assertEqual(fake.calls[0][2]["form"]["code_verifier"], "synthetic-verifier")
            self.assertEqual(result["connection"]["subject"], "synthetic-subject")
            self.assertEqual(len(fake.calls), 2)

    def test_list_bounds_and_does_not_follow_pagination(self):
        for provider in ("google", "outlook"):
            fake = FakeCalendarHTTP(provider)
            fake.partial = True
            result = execute(
                {
                    "kind": "operation",
                    "provider": provider,
                    "connection": connection(provider),
                    "action": "list",
                    "query": {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"},
                },
                fake,
            )
            self.assertTrue(result["partial"])
            self.assertTrue(result["events"][0]["editable"])
            self.assertEqual(len(fake.calls), 1)
            self.assertNotIn("never-follow", fake.calls[0][1])

    def test_create_verify_and_stable_id_transaction_id_without_attendees(self):
        for provider in ("google", "outlook"):
            fake = FakeCalendarHTTP(provider)
            spec = {
                key: event(provider, fake.raw)[key]
                for key in ("title", "body", "location", "start", "end")
            }
            spec["body"] = "Dados <script>literais</script>"
            result = execute(
                {
                    "kind": "operation",
                    "provider": provider,
                    "connection": connection(provider),
                    "action": "create",
                    "spec": spec,
                    "operation_id": "a" * 32,
                },
                fake,
            )
            self.assertTrue(result["verified"])
            sent = fake.calls[0][2]["body"]
            self.assertEqual(sent["id" if provider == "google" else "transactionId"], "a" * 32)
            self.assertNotIn("attendees", sent)
            self.assertEqual([call[0] for call in fake.calls], ["POST", "GET"])

    def test_update_and_delete_use_read_etag_then_verification(self):
        for provider in ("google", "outlook"):
            fake = FakeCalendarHTTP(provider)
            original = event(provider, fake.raw)
            spec = {key: original[key] for key in ("title", "body", "location", "start", "end")}
            spec["title"] = "Título alterado"
            result = execute(
                {
                    "kind": "operation",
                    "provider": provider,
                    "connection": connection(provider),
                    "action": "update",
                    "spec": spec,
                    "original": original,
                },
                fake,
            )
            self.assertTrue(result["verified"])
            self.assertEqual([call[0] for call in fake.calls], ["GET", "PATCH", "GET"])
            self.assertNotIn(
                "description" if provider == "google" else "body", fake.calls[1][2]["body"]
            )
            original = event(provider, fake.raw)
            fake.calls.clear()
            result = execute(
                {
                    "kind": "operation",
                    "provider": provider,
                    "connection": connection(provider),
                    "action": "delete",
                    "original": original,
                },
                fake,
            )
            self.assertTrue(result["verified"])
            self.assertEqual([call[0] for call in fake.calls], ["GET", "DELETE", "GET"])

    def test_stale_etag_or_provider_conflict_never_retries_mutation(self):
        for provider in ("google", "outlook"):
            fake = FakeCalendarHTTP(provider)
            original = event(provider, fake.raw)
            original["title"] = "Versão obsoleta"
            value = {
                "kind": "operation",
                "provider": provider,
                "connection": connection(provider),
                "action": "delete",
                "original": original,
            }
            with self.assertRaises(ValueError):
                execute(value, fake)
            self.assertEqual(len(fake.calls), 1)
            fake.calls.clear()
            value["original"] = event(provider, fake.raw)
            fake.conflict = True
            with self.assertRaises(ValueError):
                execute(value, fake)
            self.assertEqual([call[0] for call in fake.calls], ["GET", "DELETE"])

    def test_guest_series_online_or_unowned_events_are_readonly(self):
        for provider in ("google", "outlook"):
            base = raw_event(provider)
            variants = [{"attendees": [{"email": "guest@example.invalid"}]}]
            variants += (
                [
                    {"recurringEventId": "series"},
                    {"organizer": {"self": False}},
                    {"conferenceData": {"id": "call"}},
                ]
                if provider == "google"
                else [{"type": "occurrence"}, {"isOrganizer": False}, {"isOnlineMeeting": True}]
            )
            for fields in variants:
                self.assertFalse(event(provider, {**base, **fields})["editable"])

    def test_expired_token_refreshes_once_only_inside_an_operation(self):
        for provider in ("google", "outlook"):
            fake, config = FakeCalendarHTTP(provider), connection(provider)
            config["expires_at"] = 0
            result = execute(
                {
                    "kind": "operation",
                    "provider": provider,
                    "connection": config,
                    "action": "list",
                    "query": {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"},
                },
                fake,
            )
            self.assertEqual(fake.calls[0][2]["form"]["grant_type"], "refresh_token")
            self.assertEqual(result["connection"]["refresh_token"], "synthetic-new-refresh")
            self.assertEqual(len(fake.calls), 2)

    def test_denied_refresh_scope_or_readonly_account_blocks_writes(self):
        fake = FakeCalendarHTTP("outlook")
        config = connection("outlook", writable=False)
        with self.assertRaises(ValueError):
            execute(
                {
                    "kind": "operation",
                    "provider": "outlook",
                    "connection": config,
                    "action": "create",
                },
                fake,
            )
        self.assertEqual(fake.calls, [])
        config["expires_at"], fake.refresh_scope = 0, "User.Read"
        with self.assertRaises(ValueError):
            execute(
                {
                    "kind": "operation",
                    "provider": "outlook",
                    "connection": config,
                    "action": "list",
                },
                fake,
            )
        self.assertEqual(len(fake.calls), 1)
