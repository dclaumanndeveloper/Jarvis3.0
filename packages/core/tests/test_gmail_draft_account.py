"""Conta Gmail para rascunhos: só no clique, só com gmail.compose, sem enviar, sem vazar."""

import json
import threading

from jarvis_core import gmail_draft as gd
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState
from jarvis_core.gmail_draft import DRAFT_SCOPE, GmailDraftError, GmailDraftStore
from jarvis_core.gmail_draft_account import (
    FORBIDDEN_SCOPES,
    REVOKE_URL,
    TOKEN_URL,
    GmailDraftAccount,
    GmailVault,
    post_form,
    validate_client,
)
from regression_helpers import OfflineCase, proposal

CLIENT = "123456-teste.apps.googleusercontent.com"
GOOD = {"to": ["ana@exemplo.com"], "subject": "Oi", "body": "Texto"}
SECRET_TOKEN = "ya29.token-de-teste-que-nunca-aparece"
REFRESH = "1//refresh-de-teste-que-nunca-aparece"


class FakeVault:
    def __init__(self):
        self.saved, self.forgotten, self.probed, self.fail_forget = None, 0, 0, False

    def backend(self):
        self.probed += 1

    def save(self, provider, value):
        assert provider == "google"
        self.saved = json.loads(json.dumps(value))

    def load(self, provider):
        if self.saved is None:
            raise ValueError("Conexão salva ausente; conecte a conta.")
        return json.loads(json.dumps(self.saved))

    def forget(self, provider):
        if self.fail_forget:
            raise ValueError("Remoção do cofre não confirmada.")
        self.saved, self.forgotten = None, self.forgotten + 1


class FakeCallback:
    def __init__(self, provider, config, *, scope=None, message=None, code="codigo", wait=None):
        self.provider, self.config, self.scope, self.message = provider, config, scope, message
        self.url = "https://accounts.google.com/o/oauth2/v2/auth?x=1"
        self.redirect_uri, self.verifier, self._code, self._wait = (
            "http://127.0.0.1:1/cb",
            "v" * 43,
            code,
            wait,
        )

    def wait(self, cancel):
        if self._wait:
            return self._wait(cancel)
        if cancel.is_set():
            raise ValueError("cancelado")
        return self._code


class Google:
    """Dublê do Google: responde por URL e guarda cada chamada."""

    def __init__(self, token=None, refresh=None, revoke=(200, {})):
        self.calls = []
        self.token = token or (
            200,
            {
                "access_token": SECRET_TOKEN,
                "refresh_token": REFRESH,
                "expires_in": 3600,
                "token_type": "Bearer",
                "scope": DRAFT_SCOPE,
            },
        )
        self.refresh, self.revoke = refresh, revoke

    def __call__(self, url, fields):
        self.calls.append((url, dict(fields)))
        if isinstance(self.revoke, Exception) and url == REVOKE_URL:
            raise self.revoke
        if url == REVOKE_URL:
            return self.revoke
        if fields.get("grant_type") == "refresh_token":
            if isinstance(self.refresh, Exception):
                raise self.refresh
            return self.refresh or (200, {"access_token": "novo-acesso", "expires_in": 3600})
        return self.token


class AccountCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.now = [1000.0]
        self.registry = CapabilityRegistry()
        self.vault = FakeVault()
        self.google = Google()
        self.factories = []
        self.drafts = []

    def build(self, **extra):
        def callback(provider, config, **options):
            item = FakeCallback(provider, config, **options, **extra.pop("callback", {}))
            self.factories.append(item)
            return item

        def store(source):
            http = extra.pop("draft_http", None) or self.draft_http
            return GmailDraftStore(token_source=source, http=http)

        return GmailDraftAccount(
            self.root,
            self.registry,
            store,
            vault=self.vault,
            http=extra.pop("http", self.google),
            oauth_factory=callback,
            clock=lambda: self.now[0],
        )

    def draft_http(self, method, url, *, token, body=None):
        self.drafts.append((method, url, token))
        return (200, {"id": "r1"})

    def connect(self, account, value=None):
        account.connect(value or {"client_id": CLIENT, "client_secret": "GOCSPX-abc"})
        self.join(account)
        return account.status()


class ConnectTests(AccountCase):
    def test_nothing_is_connected_or_requested_by_default(self):
        account = self.build()
        status = account.status()
        self.assertFalse(status["connected"])
        self.assertFalse(status["connecting"])
        self.assertEqual(self.google.calls, [])
        self.assertEqual(self.factories, [])
        self.assertEqual(self.vault.probed, 0)
        self.assertEqual(self.registry.status("gmail_draft").state, CapabilityState.DISABLED)
        self.assertIn("rascunho", status["connect_note"])

    def test_connect_asks_for_the_compose_scope_only_and_stores_in_the_vault(self):
        account = self.build()
        status = self.connect(account)
        self.assertTrue(status["connected"], status["message"])
        self.assertEqual(self.factories[0].scope, DRAFT_SCOPE)
        self.assertEqual(self.factories[0].config["client_id"], CLIENT)
        self.assertEqual(self.vault.probed, 1)
        self.assertEqual(self.vault.saved["refresh_token"], REFRESH)
        self.assertEqual(self.registry.status("gmail_draft").state, CapabilityState.READY)
        url, fields = self.google.calls[0]
        self.assertEqual(url, TOKEN_URL)
        self.assertEqual(fields["grant_type"], "authorization_code")
        self.assertEqual(fields["code_verifier"], "v" * 43)

    def test_status_and_messages_never_carry_tokens_or_the_client_secret(self):
        account = self.build()
        status = self.connect(account)
        text = json.dumps(status)
        for secret in (SECRET_TOKEN, REFRESH, "GOCSPX-abc"):
            self.assertNotIn(secret, text)

    def test_client_validation_is_strict_and_makes_no_call(self):
        account = self.build()
        for bad in (
            None,
            {},
            {"client_id": "x"},
            {"client_id": CLIENT, "extra": 1},
            {"client_id": CLIENT, "client_secret": "com espaço"},
            {"client_id": "a.apps.googleusercontent.com.evil.com"},
        ):
            with self.assertRaises(GmailDraftError):
                account.connect(bad)
        self.assertEqual((self.google.calls, self.factories), ([], []))
        self.assertEqual(validate_client({"client_id": CLIENT}), (CLIENT, ""))

    def test_a_missing_compose_grant_stores_nothing(self):
        self.google.token = (
            200,
            {
                "access_token": "a",
                "refresh_token": "r",
                "expires_in": 3600,
                "token_type": "Bearer",
                "scope": "openid",
            },
        )
        status = self.connect(self.build())
        self.assertFalse(status["connected"])
        self.assertIsNone(self.vault.saved)
        self.assertIn("não foi concedida", status["message"])

    def test_extra_gmail_permissions_are_refused_and_revoked(self):
        for scope in FORBIDDEN_SCOPES:
            self.google = Google(
                token=(
                    200,
                    {
                        "access_token": "a",
                        "refresh_token": "r",
                        "expires_in": 3600,
                        "token_type": "Bearer",
                        "scope": f"{DRAFT_SCOPE} {scope}",
                    },
                )
            )
            status = self.connect(self.build())
            self.assertFalse(status["connected"], scope)
            self.assertIsNone(self.vault.saved)
            self.assertEqual(self.google.calls[-1][0], REVOKE_URL)

    def test_a_missing_refresh_token_or_bad_response_stores_nothing(self):
        for reply in (
            (
                200,
                {
                    "access_token": "a",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": DRAFT_SCOPE,
                },
            ),
            (400, {}),
            (200, []),
        ):
            self.google = Google(token=reply)
            status = self.connect(self.build())
            self.assertFalse(status["connected"])
            self.assertIsNone(self.vault.saved)

    def test_network_errors_do_not_leak_their_text(self):
        def boom(url, fields):
            raise OSError("detalhe-secreto-da-rede")

        status = self.connect(self.build(http=boom))
        self.assertFalse(status["connected"])
        self.assertNotIn("detalhe-secreto", status["message"])
        self.assertIn("Nada foi guardado", status["message"])

    def test_a_locked_vault_stops_before_the_browser_opens(self):
        def locked():
            raise ValueError("Cofre indisponível/bloqueado.")

        self.vault.backend = locked
        status = self.connect(self.build())
        self.assertFalse(status["connected"])
        self.assertEqual(self.factories, [])
        self.assertEqual(self.google.calls, [])

    def test_cancel_stops_the_login_and_keeps_nothing(self):
        started = threading.Event()

        def wait(cancel):
            started.set()
            cancel.wait(5)
            raise ValueError("cancelado")

        account = self.build(callback={"wait": wait})
        account.connect({"client_id": CLIENT})
        self.assertTrue(started.wait(5))
        self.assertTrue(account.status()["auth_pending"])
        self.assertEqual(
            account.auth_url()["url"].split("?")[0], "https://accounts.google.com/o/oauth2/v2/auth"
        )
        with self.assertRaises(GmailDraftError):
            account.connect({"client_id": CLIENT})
        account.cancel()
        self.join(account)
        self.assertFalse(account.status()["connected"])
        self.assertIsNone(self.vault.saved)
        with self.assertRaises(GmailDraftError):
            account.auth_url()

    def test_cancelling_while_the_grant_is_being_saved_leaves_nothing_behind(self):
        """Cancelar na hora de gravar: o cofre é limpo, o Google revogado e a tela diz a verdade."""
        account = self.build()
        original = self.vault.save

        def save_then_cancel(provider, value):
            original(provider, value)
            account.cancel()  # o clique em Cancelar chega com o acesso já no cofre

        self.vault.save = save_then_cancel
        status = self.connect(account)
        self.assertFalse(status["connected"])
        self.assertIsNone(self.vault.saved)
        self.assertEqual(self.vault.forgotten, 1)
        self.assertEqual(self.google.calls[-1], (REVOKE_URL, {"token": REFRESH}))
        self.assertEqual(self.registry.status("gmail_draft").state, CapabilityState.DISABLED)
        self.assertIn("revogada no Google e nada ficou guardado", status["message"])
        self.assertNotIn("Nada foi guardado.", status["message"].replace("nada ficou guardado", ""))

    def test_cancelling_after_google_answered_but_before_saving_revokes_the_grant(self):
        account = self.build()

        def answer_then_cancel(url, fields):
            reply = self.google(url, fields)
            if url == TOKEN_URL:
                account.cancel()
            return reply

        account._http = answer_then_cancel
        status = self.connect(account)
        self.assertFalse(status["connected"])
        self.assertIsNone(self.vault.saved)
        self.assertEqual(self.google.calls[-1], (REVOKE_URL, {"token": REFRESH}))
        self.assertIn("revogada", status["message"])

    def test_the_message_admits_what_could_not_be_undone(self):
        account = self.build()
        original = self.vault.save

        def save_then_cancel(provider, value):
            original(provider, value)
            account.cancel()

        self.vault.save = save_then_cancel
        self.vault.fail_forget = True
        self.google.revoke = OSError("rede")
        status = self.connect(account)
        self.assertFalse(status["connected"])
        self.assertIn("myaccount.google.com/permissions", status["message"])
        self.assertIn("Desconectar a conta", status["message"])
        self.assertNotIn("nada ficou guardado", status["message"])

    def test_a_vault_that_fails_while_saving_is_cleaned_and_the_grant_revoked(self):
        def broken(provider, value):
            self.vault.saved = value  # meio gravado
            raise OSError("cofre travou")

        self.vault.save = broken
        status = self.connect(self.build())
        self.assertFalse(status["connected"])
        self.assertIsNone(self.vault.saved)
        self.assertEqual(self.google.calls[-1][0], REVOKE_URL)
        self.assertIn("revogada", status["message"])

    def test_the_callback_page_says_nothing_was_sent(self):
        self.connect(self.build())
        self.assertIn("Nenhum e-mail foi enviado", self.factories[0].message)


class SessionTests(AccountCase):
    def test_an_expired_access_token_is_refreshed_before_use(self):
        account = self.build()
        self.connect(account)
        self.now[0] += 4000
        self.assertEqual(account._token_source()["access_token"], "novo-acesso")
        self.assertEqual(self.google.calls[-1][1]["grant_type"], "refresh_token")

    def test_status_polling_never_refreshes_or_touches_the_network(self):
        account = self.build()
        self.connect(account)
        calls = len(self.google.calls)
        self.now[0] += 4000
        self.assertTrue(account.status()["connected"])
        self.assertEqual(len(self.google.calls), calls)

    def test_a_revoked_grant_drops_the_session_with_a_clear_message(self):
        account = self.build()
        self.connect(account)
        self.google.refresh = (400, {})
        self.now[0] += 4000
        with self.assertRaises(ValueError) as caught:
            account._token_source()
        self.assertIn("Conecte a conta de novo", str(caught.exception))
        self.assertFalse(account.status()["connected"])
        self.assertEqual(self.registry.status("gmail_draft").state, CapabilityState.DISABLED)

    def test_restore_loads_the_saved_connection_without_a_browser(self):
        self.connect(self.build())
        fresh = self.build()
        self.assertFalse(fresh.status()["connected"])
        fresh.restore()
        self.assertTrue(fresh.status()["connected"])
        self.assertEqual(len(self.factories), 1)  # nenhum login novo

    def test_restore_without_a_saved_connection_says_so(self):
        with self.assertRaises(GmailDraftError):
            self.build().restore()

    def test_reset_drops_the_session_from_memory_but_keeps_the_vault(self):
        account = self.build()
        self.connect(account)
        account.reset()
        self.assertFalse(account.status()["connected"])
        self.assertIsNotNone(self.vault.saved)

    def test_disconnect_forgets_the_vault_and_revokes(self):
        account = self.build()
        self.connect(account)
        result = account.disconnect()
        self.assertIsNone(self.vault.saved)
        self.assertEqual(self.google.calls[-1], (REVOKE_URL, {"token": REFRESH}))
        self.assertIn("revogada no Google", result["message"])
        self.assertFalse(account.status()["connected"])

    def test_disconnect_still_clears_locally_when_the_revocation_fails(self):
        account = self.build()
        self.connect(account)
        self.google.revoke = OSError("rede")
        result = account.disconnect()
        self.assertIsNone(self.vault.saved)
        self.assertIn("myaccount.google.com/permissions", result["message"])

    def test_a_vault_that_cannot_forget_is_reported(self):
        account = self.build()
        self.connect(account)
        self.vault.fail_forget = True
        with self.assertRaises(GmailDraftError):
            account.disconnect()


class DraftTests(AccountCase):
    def keys(self, review):
        return {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}

    def test_without_a_connection_confirming_is_refused_and_nothing_leaves(self):
        account = self.build()
        review = account.prepare("create", {"draft": GOOD})
        receipt = account(proposal("gmail_draft", "create", self.keys(review)))
        self.assertEqual(receipt.state.value, "failed")
        self.assertEqual(self.drafts, [])

    def test_a_connected_account_creates_a_draft_and_only_ever_calls_the_draft_urls(self):
        account = self.build()
        self.connect(account)
        review = account.prepare("create", {"draft": GOOD})
        receipt = account(proposal("gmail_draft", "create", self.keys(review)))
        self.assertEqual(receipt.state.value, "confirmed")
        self.assertEqual([call[0] for call in self.drafts], ["POST", "GET"])
        for _, url, token in self.drafts:
            self.assertTrue(url.startswith(gd.DRAFTS_URL))
            self.assertNotIn("send", url.replace("drafts", ""))
            self.assertEqual(token, SECRET_TOKEN)

    def test_a_review_is_single_use(self):
        account = self.build()
        self.connect(account)
        review = account.prepare("create", {"draft": GOOD})
        account(proposal("gmail_draft", "create", self.keys(review)))
        again = account(proposal("gmail_draft", "create", self.keys(review)))
        self.assertEqual(again.state.value, "failed")
        self.assertEqual(len(self.drafts), 2)


class TransportTests(OfflineCase):
    def test_only_the_two_google_urls_can_be_posted_to(self):
        for url in (
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts/send",
            "https://example.com/token",
            "http://oauth2.googleapis.com/token",
        ):
            with self.assertRaises(ValueError):
                post_form(url, {})

    def test_the_vault_uses_its_own_service_name(self):
        from jarvis_core.calendar_auth import CalendarVault

        self.assertNotEqual(GmailVault(self.root).service, CalendarVault(self.root).service)
        self.assertIn("GmailDraft", GmailVault(self.root).service)


class RealCallbackTests(OfflineCase):
    def test_the_real_login_url_asks_for_exactly_the_compose_scope(self):
        from urllib.parse import parse_qs, urlsplit

        from jarvis_core.calendar_auth import OAuthCallback

        callback = OAuthCallback(
            "google", {"client_id": CLIENT, "writable": True}, scope=DRAFT_SCOPE
        )
        self.addCleanup(callback.server.server_close)
        parts = urlsplit(callback.url)
        query = parse_qs(parts.query)
        self.assertEqual(
            (parts.scheme, parts.netloc, parts.path),
            ("https", "accounts.google.com", "/o/oauth2/v2/auth"),
        )
        self.assertEqual(query["scope"], [DRAFT_SCOPE])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["access_type"], ["offline"])
