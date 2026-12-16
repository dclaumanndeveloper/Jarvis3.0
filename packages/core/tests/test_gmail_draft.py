import base64
import email
from email import policy

from jarvis_core import gmail_draft as gd
from jarvis_core.gmail_draft import DRAFT_SCOPE, DRAFTS_URL, GmailDraftError, GmailDraftStore
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal

GOOD = {"to": ["ana@exemplo.com"], "subject": "Reunião", "body": "Podemos falar amanhã?\nObrigado."}


class Transport:
    """Dublê do Gmail: guarda cada chamada e responde como o teste mandar."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, method, url, *, token, body=None):
        self.calls.append((method, url, token, body))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def granted():
    return {"access_token": "token-de-teste", "scopes": [DRAFT_SCOPE]}


class ValidateTests(OfflineCase):
    def test_a_normal_draft_is_accepted_and_trimmed(self):
        result = gd.validate({"to": [" ana@exemplo.com "], "subject": " Oi ", "body": "\nTexto\n"})
        self.assertEqual(result, {"to": ["ana@exemplo.com"], "subject": "Oi", "body": "Texto"})

    def test_exact_keys_types_and_limits_are_enforced(self):
        bad = [
            {**GOOD, "cc": []},
            {k: v for k, v in GOOD.items() if k != "body"},
            "texto",
            None,
            [],
            {**GOOD, "to": []},
            {**GOOD, "to": "ana@exemplo.com"},
            {**GOOD, "to": [5]},
            {**GOOD, "to": ["a@exemplo.com"] * 2},
            {**GOOD, "to": [f"u{i}@exemplo.com" for i in range(6)]},
            {**GOOD, "to": ["sem-arroba"]},
            {**GOOD, "to": ["a@b"]},
            {**GOOD, "to": ["Ana <a@exemplo.com>"]},
            {**GOOD, "to": ["a@exemplo.com\r\nBcc: x@exemplo.com"]},
            {**GOOD, "subject": ""},
            {**GOOD, "subject": "x" * 201},
            {**GOOD, "subject": 3},
            {**GOOD, "subject": "linha1\r\nBcc: x@exemplo.com"},
            {**GOOD, "subject": "a\nb"},
            {**GOOD, "body": ""},
            {**GOOD, "body": "   "},
            {**GOOD, "body": "x" * 20_001},
            {**GOOD, "body": "a\x00b"},
            {**GOOD, "body": 7},
        ]
        for value in bad:
            with self.assertRaises(GmailDraftError, msg=str(value)[:80]):
                gd.validate(value)

    def test_a_secret_is_refused_without_echoing_it(self):
        secret = "sk-ant-" + "a1B2c3D4" * 4
        with self.assertRaises(GmailDraftError) as caught:
            gd.validate({**GOOD, "body": f"minha chave é {secret}"})
        self.assertNotIn(secret, str(caught.exception))
        self.assertIn("segredo", str(caught.exception))

    def test_header_injection_cannot_reach_the_message(self):
        raw = gd.raw_message(gd.validate(GOOD))
        parsed = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=policy.default)
        self.assertEqual(parsed["To"], "ana@exemplo.com")
        self.assertEqual(parsed["Subject"], "Reunião")
        self.assertIsNone(parsed["Bcc"])
        self.assertIn("Podemos falar amanhã?", parsed.get_content())


class StoreTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.ticks = [0.0]

    def store(self, *replies, source=granted):
        self.http = Transport(*replies)
        return GmailDraftStore(token_source=source, http=self.http, clock=lambda: self.ticks[0])

    def keys(self, review):
        return {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}

    def confirm(self, store, review):
        return store(proposal("gmail_draft", "create", self.keys(review)))

    def test_review_shows_the_exact_draft_and_calls_nothing(self):
        store = self.store()
        review = store.prepare("create", {"draft": GOOD})
        self.assertEqual(review["preview"]["to"], ["ana@exemplo.com"])
        self.assertEqual(review["preview"]["subject"], "Reunião")
        self.assertIn("Nada é enviado", review["preview"]["effect"])
        self.assertEqual(store.action(self.keys(review)), "create")
        self.assertIn("não envia", store.summary(self.keys(review)))
        self.assertEqual(self.http.calls, [])

    def test_confirming_creates_one_draft_and_verifies_it(self):
        store = self.store((200, {"id": "r123"}), (200, {"id": "r123"}))
        receipt = self.confirm(store, store.prepare("create", {"draft": GOOD}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIs(receipt.evidence["state_verified"], True)
        self.assertEqual(
            [(m, u) for m, u, _, _ in self.http.calls],
            [
                ("POST", DRAFTS_URL),
                ("GET", DRAFTS_URL + "/r123?format=minimal"),
            ],
        )
        self.assertEqual(self.http.calls[0][2], "token-de-teste")
        raw = self.http.calls[0][3]["message"]["raw"]
        self.assertIn(b"ana@exemplo.com", base64.urlsafe_b64decode(raw))

    def test_nothing_but_the_drafts_url_is_ever_called(self):
        store = self.store((200, {"id": "r1"}), (200, {"id": "r1"}))
        self.confirm(store, store.prepare("create", {"draft": GOOD}))
        for _, url, _, _ in self.http.calls:
            self.assertTrue(url.startswith(DRAFTS_URL))
            self.assertNotIn("send", url)
        for url in (
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts/send",
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts/abc?format=full&x=1",
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts/../messages/send",
            "https://exemplo.com/gmail/v1/users/me/drafts",
        ):
            with self.assertRaises(ValueError):
                gd.request("POST", url, token="x", body={})

    def test_a_confirmation_is_single_use(self):
        store = self.store((200, {"id": "r1"}), (200, {"id": "r1"}))
        review = store.prepare("create", {"draft": GOOD})
        self.assertEqual(self.confirm(store, review).state, EffectState.CONFIRMED)
        again = self.confirm(store, review)
        self.assertEqual(again.state, EffectState.FAILED)
        self.assertEqual(len(self.http.calls), 2)

    def test_without_the_permission_nothing_is_sent(self):
        for source in (
            None,
            lambda: None,
            lambda: {
                "access_token": "t",
                "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
            },
        ):
            store = self.store(source=source)
            receipt = self.confirm(store, store.prepare("create", {"draft": GOOD}))
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertIs(receipt.evidence["execution_skipped"], True)
            self.assertEqual(self.http.calls, [])
        self.assertFalse(self.store(source=None).status()["connected"])
        self.assertTrue(self.store().status()["connected"])

    def test_a_refusal_by_gmail_is_a_failure_with_no_retry(self):
        store = self.store((403, {}))
        receipt = self.confirm(store, store.prepare("create", {"draft": GOOD}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertNotIn("execution_skipped", receipt.evidence)
        self.assertEqual(len(self.http.calls), 1)

    def test_a_dropped_or_unverified_call_is_uncertain_and_never_repeated(self):
        cases = [
            (TimeoutError("tempo"),),
            ((500, {}),),
            ((200, {}),),
            ((200, {"id": "a b"}),),
            ((200, {"id": "r1"}), (404, {})),
            ((200, {"id": "r1"}), (200, {"id": "outro"})),
            ((200, {"id": "r1"}), OSError("queda")),
        ]
        for replies in cases:
            store = self.store(*replies)
            receipt = self.confirm(store, store.prepare("create", {"draft": GOOD}))
            self.assertEqual(receipt.state, EffectState.UNCERTAIN, msg=str(replies))
            self.assertLessEqual(len(self.http.calls), 2)
            self.assertEqual(sum(1 for m, *_ in self.http.calls if m == "POST"), 1)

    def test_reviews_expire_are_limited_and_can_be_discarded(self):
        store = self.store()
        review = store.prepare("create", {"draft": GOOD})
        self.ticks[0] = gd.REVIEW_TTL + 1
        self.assertEqual(self.confirm(store, review).state, EffectState.FAILED)
        for _ in range(3):
            store.prepare("create", {"draft": GOOD})
        with self.assertRaises(GmailDraftError):
            store.prepare("create", {"draft": GOOD})
        store.discard()
        review = store.prepare("create", {"draft": GOOD})
        store.reset()
        self.assertEqual(self.confirm(store, review).state, EffectState.FAILED)
        self.assertEqual(self.http.calls, [])

    def test_a_tampered_hash_or_other_action_is_refused(self):
        store = self.store()
        review = store.prepare("create", {"draft": GOOD})
        forged = store(
            proposal(
                "gmail_draft",
                "create",
                {"request_id": review["request_id"], "payload_hash": "0" * 64},
            )
        )
        self.assertEqual(forged.state, EffectState.FAILED)
        self.assertEqual(
            store(proposal("gmail_draft", "send", self.keys(review))).state, EffectState.FAILED
        )
        with self.assertRaises(GmailDraftError):
            store.prepare("send", {"draft": GOOD})
        self.assertEqual(self.http.calls, [])
