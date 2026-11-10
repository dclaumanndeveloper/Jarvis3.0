import base64
import hashlib
from threading import Event, Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from jarvis_core.calendar_auth import CalendarVault, OAuthCallback, validate_connection
from regression_helpers import OfflineCase
from test_calendar_providers import connection


class MemoryBackend:
    def __init__(self):
        self.values, self.writes, self.fail_chunk = {}, [], False

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, value):
        if len(value.encode("utf-16-le")) > 2000:
            raise AssertionError("Windows credential limit exceeded")
        self.writes.append((service, username))
        if self.fail_chunk and not service.endswith("manifest"):
            raise OSError("Synthetic interrupted vault write")
        self.values[(service, username)] = value

    def delete_password(self, service, username):
        del self.values[(service, username)]


class CalendarVaultTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.backend = MemoryBackend()
        self.vault = CalendarVault(self.root)
        self.mock = patch.object(CalendarVault, "backend", return_value=self.backend)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def test_large_tokens_chunk_verify_roundtrip_and_rotation_cleans_previous_generation(self):
        value = connection()
        value.update(access_token="a" * 8000, refresh_token="r" * 8000)
        self.vault.save("google", value)
        self.assertEqual(self.vault.load("google"), value)
        first_keys = set(self.backend.values)
        value["access_token"] = "b" * 8000
        self.vault.save("google", value)
        self.assertEqual(self.vault.load("google"), value)
        self.assertEqual(len(first_keys & set(self.backend.values)), 1)  # Manifest only.
        self.assertEqual(list(self.root.iterdir()), [])

    def test_interrupted_chunk_write_is_not_activated_and_forget_removes_reserved_parts(self):
        self.vault.save("google", connection())
        old = self.vault.load("google")
        self.backend.fail_chunk = True
        with self.assertRaises(OSError):
            self.vault.save("google", {**old, "access_token": "different-token"})
        self.assertEqual(self.vault.load("google"), old)
        self.backend.fail_chunk = False
        self.vault.forget("google")
        self.assertEqual(self.backend.values, {})

    def test_corrupt_chunk_is_rejected_without_plaintext_fallback(self):
        self.vault.save("outlook", connection("outlook"))
        key = next(key for key in self.backend.values if not key[0].endswith("manifest"))
        self.backend.values[key] = "corrupt"
        with self.assertRaises(ValueError):
            self.vault.load("outlook")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_project_provider_isolation_and_strict_connection_validation(self):
        self.vault.save("google", connection())
        other = CalendarVault(self.root / "other")
        with self.assertRaises(ValueError):
            other.load("google")
        with self.assertRaises(ValueError):
            self.vault.load("outlook")
        with self.assertRaises(ValueError):
            validate_connection(connection(), "outlook")
        with self.assertRaises(ValueError):
            validate_connection({**connection(), "expires_at": float("nan")}, "google")


class CalendarCallbackTests(OfflineCase):
    allow_loopback = True

    def start_callback(self, provider):
        callback = OAuthCallback(provider, {"client_id": "synthetic-client", "writable": False})
        cancel, results = Event(), []

        def wait():
            try:
                results.append(callback.wait(cancel))
            except ValueError:
                results.append("cancelled")

        thread = Thread(target=wait)
        thread.start()

        def close():
            cancel.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())

        self.addCleanup(close)
        return callback, cancel, results, thread

    def call(self, callback, query, host=None):
        url = f"http://127.0.0.1:{callback.server.server_port}/oauth/callback?" + urlencode(
            query, doseq=True
        )
        request = Request(url, headers={"Host": host or callback.host})
        try:
            with urlopen(request, timeout=2) as response:
                return response.status, response.read().decode()
        except HTTPError as error:
            with error:
                return error.code, error.read().decode()

    def test_pkce_state_exact_redirect_and_callback_exchange_for_both(self):
        for provider in ("google", "outlook"):
            callback, _, results, thread = self.start_callback(provider)
            query = parse_qs(urlsplit(callback.url).query)
            expected = (
                base64.urlsafe_b64encode(hashlib.sha256(callback.verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            self.assertEqual(query["code_challenge"], [expected])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertEqual(query["redirect_uri"], [callback.redirect_uri])
            status, body = self.call(callback, {"state": callback.state, "code": "synthetic-code"})
            self.assertEqual(status, 200)
            self.assertNotIn("synthetic-code", body)
            thread.join(2)
            self.assertEqual(results, ["synthetic-code"])

    def test_wrong_state_duplicate_fields_and_foreign_host_cannot_complete_login(self):
        callback, cancel, results, thread = self.start_callback("google")
        for query, host in (
            ({"state": "wrong", "code": "code"}, None),
            ({"state": [callback.state, callback.state], "code": "code"}, None),
            ({"state": callback.state, "code": "code"}, "attacker.invalid"),
        ):
            self.assertEqual(self.call(callback, query, host)[0], 400)
            self.assertIsNone(callback.code)
        cancel.set()
        thread.join(2)
        self.assertEqual(results, ["cancelled"])

    def test_denied_login_and_cancel_close_listener_without_tokens(self):
        callback, _, results, thread = self.start_callback("outlook")
        self.assertEqual(
            self.call(callback, {"state": callback.state, "error": "access_denied"})[0], 200
        )
        thread.join(2)
        self.assertEqual(results, ["cancelled"])
        self.assertIsNone(callback.code)
