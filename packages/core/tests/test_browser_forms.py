"""Phase 15.10: a step-by-step browser for sign-ins and forms.

Every step is reviewed and no password is kept."""

import json

from jarvis_core import browser_worker
from jarvis_core.browser_forms import BrowserForms, parse_forms
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from regression_helpers import OfflineCase, proposal

SECRET = "s3nh@-muito-secreta"
LOGIN = """<html><head><title>Entrar</title></head><body><p>Bem-vindo à Biblioteca</p>
<form method="post" action="/login"><input type="hidden" name="csrf" value="tok123">
<label for="u">E-mail</label><input id="u" name="email" type="email">
<label>Senha <input name="senha" type="password"></label>
<label><input type="checkbox" name="lembrar"> Manter conectado</label>
<label><input type="checkbox" name="aceito_termos"> Aceito os termos</label>
<button type="submit" name="entrar" value="1">Entrar</button></form>
<form method="post" action="https://outro.example.com/x"><input name="q"></form>
<form method="post" action="/pagar"><label>Número do cartão <input name="numero"></label></form>
<form method="post" action="/upload" enctype="multipart/form-data">
<input type="file" name="f"></form>
</body></html>"""
HOME = "<html><title>Minha conta</title><body><p>Olá, Diego. Empréstimos: 2</p></body></html>"


class FakeHTTP:
    def __init__(self):
        self.calls, self.answers = [], []

    def __call__(self, value):
        self.calls.append(json.loads(json.dumps(value)))
        answer = self.answers.pop(0)
        return answer if "error" in answer else {"result": answer, "sent": True}


def page(body, status=200, headers=()):
    return {"status": status, "headers": list(headers), "body": body}


class ParseTests(OfflineCase):
    def test_forms_are_listed_with_labels_and_risky_ones_are_refused(self):
        forms = parse_forms(LOGIN, "https://biblioteca.example.org/entrar")
        login = forms[0]
        self.assertEqual(login["action"], "https://biblioteca.example.org/login")
        self.assertEqual(
            [(f["name"], f["type"], f["label"]) for f in login["fields"]],
            [
                ("csrf", "hidden", ""),
                ("email", "email", "E-mail"),
                ("senha", "password", "Senha"),
                ("lembrar", "checkbox", "Manter conectado"),
                ("aceito_termos", "checkbox", "Aceito os termos"),
                ("entrar", "submit", ""),
            ],
        )
        self.assertEqual(login["unsupported"], "")
        self.assertIn("outro site", forms[1]["unsupported"])
        self.assertIn("cartão", forms[2]["unsupported"])
        self.assertIn("arquivos", forms[3]["unsupported"])


class SessionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.http = FakeHTTP()
        self.clock = [0.0]
        self.browser = BrowserForms(http=self.http, clock=lambda: self.clock[0])

    def run_step(self, review, check=True):
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        if check:
            self.browser.summary(sealed)
        return self.browser(proposal("browser", "apply", sealed))

    def open_login(self):
        review = self.browser.prepare("open", {"url": "https://biblioteca.example.org/entrar"})
        self.assertEqual(self.http.calls, [], "reviewing opens nothing")
        self.http.answers.append(page(LOGIN, headers=[("set-cookie", "sid=abc; Path=/; HttpOnly")]))
        receipt = self.run_step(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        return review

    def test_a_sign_in_is_two_reviewed_steps_and_the_password_never_stays(self):
        self.open_login()
        status = self.browser.status()["session"]
        self.assertEqual(
            (status["host"], status["title"], status["cookies"]),
            ("biblioteca.example.org", "Entrar", 1),
        )
        review = self.browser.prepare(
            "submit",
            {"form": 0, "values": {"email": "d@example.org", "senha": SECRET, "lembrar": True}},
        )
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        summary = self.browser.summary(sealed)
        self.assertIn("ENVIA 1 SENHA(S) A biblioteca.example.org", summary)
        self.assertIn("não é guardada", summary)
        self.assertNotIn(SECRET, summary + json.dumps(review))
        self.assertEqual(len(self.http.calls), 1, "reviewing sends nothing")
        self.http.answers += [
            page("", 302, [("location", "/conta"), ("set-cookie", "sid=logado; Path=/")]),
            page(HOME),
        ]
        receipt = self.run_step(review)
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertNotIn(SECRET, receipt.message)
        post, follow = self.http.calls[1:]
        self.assertEqual(post["method"], "POST")
        self.assertEqual(post["headers"]["Cookie"], "sid=abc")
        self.assertEqual(
            post["body"],
            "csrf=tok123&email=d%40example.org&senha=s3nh%40-muito-secreta&lembrar=on&entrar=1",
        )
        self.assertEqual(
            (follow["method"], follow["url"], follow["body"]),
            ("GET", "https://biblioteca.example.org/conta", None),
        )
        self.assertEqual(follow["headers"]["Cookie"], "sid=logado")
        self.assertEqual(self.browser.status()["session"]["title"], "Minha conta")
        self.assertEqual(self.browser._pending, {})
        self.assertNotIn(SECRET, repr(vars(self.browser)), "no copy of the password is kept")

    def test_terms_are_called_out_and_wrong_fields_are_refused(self):
        self.open_login()
        review = self.browser.prepare(
            "submit",
            {"form": 0, "values": {"email": "a@b.org", "senha": "x", "aceito_termos": True}},
        )
        self.assertIn(
            "MARCA ACEITE OU CONSENTIMENTO: Aceito os termos", review["preview"]["warnings"]
        )
        self.browser._pending.clear()
        self.browser._session["page"]["forms"][0]["method"] = "GET"
        with self.assertRaisesRegex(ValueError, "endereço"):
            self.browser.prepare("submit", {"form": 0, "values": {"email": "a", "senha": "x"}})
        self.browser._session["page"]["forms"][0]["method"] = "POST"
        for parameters, message in (
            ({"form": 0, "values": {"email": "a"}}, "senha"),
            ({"form": 0, "values": {"senha": "x", "csrf": "forjado"}}, "não está no formulário"),
            ({"form": 0, "values": {"senha": "x", "admin": "1"}}, "não está no formulário"),
            ({"form": 1, "values": {}}, "outro site"),
            ({"form": 2, "values": {}}, "cartão"),
            ({"form": 9, "values": {}}, "não encontrado"),
        ):
            with self.subTest(parameters=parameters), self.assertRaisesRegex(ValueError, message):
                self.browser.prepare("submit", parameters)
        with self.assertRaisesRegex(ValueError, "encerre"):
            self.browser.prepare("open", {"url": "https://outro.example.com/"})
        for bad in (
            "http://biblioteca.example.org/",
            "https://127.0.0.1/",
            "https://intranet.local/",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.browser.end()
                self.browser.prepare("open", {"url": bad})

    def test_redirects_leave_neither_the_host_nor_resend_the_form(self):
        self.open_login()
        values = {"form": 0, "values": {"email": "a@b.org", "senha": SECRET}}
        self.http.answers.append(page("", 302, [("location", "https://evil.example.net/pegar")]))
        receipt = self.run_step(self.browser.prepare("submit", values))
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIn("outro site", receipt.message)
        self.assertEqual(len(self.http.calls), 2, "the other host is never contacted")
        self.http.answers.append(page(LOGIN))
        self.run_step(
            self.browser.prepare("open", {"url": "https://biblioteca.example.org/entrar"})
        )
        self.http.answers.append(page("", 307, [("location", "/login2")]))
        receipt = self.run_step(self.browser.prepare("submit", values))
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIn("não reenvio", receipt.message)

    def test_stale_tampered_and_expired_steps_send_nothing(self):
        self.open_login()
        review = self.browser.prepare(
            "submit", {"form": 0, "values": {"email": "a@b.org", "senha": "x"}}
        )
        tampered = self.browser(
            proposal(
                "browser", "apply", {"request_id": review["request_id"], "payload_hash": "0" * 64}
            )
        )
        self.assertEqual(tampered.state, EffectState.FAILED)
        review = self.browser.prepare(
            "submit", {"form": 0, "values": {"email": "a@b.org", "senha": "x"}}
        )
        self.http.answers.append(page(LOGIN))
        self.run_step(
            self.browser.prepare("open", {"url": "https://biblioteca.example.org/entrar"})
        )
        self.assertEqual(
            self.run_step(review, False).state, EffectState.FAILED, "a new page voids older reviews"
        )
        review = self.browser.prepare(
            "submit", {"form": 0, "values": {"email": "a@b.org", "senha": "x"}}
        )
        self.clock[0] += 16 * 60
        self.assertIsNone(self.browser.status()["session"], "idle sessions end")
        self.assertEqual(self.run_step(review, False).state, EffectState.FAILED)
        self.assertEqual(len(self.http.calls), 2)

    def test_a_network_failure_after_sending_is_uncertain_and_ending_forgets_everything(self):
        self.open_login()
        self.http.answers.append({"error": "Falha de DNS/TLS/rede.", "sent": True})
        receipt = self.run_step(
            self.browser.prepare(
                "submit", {"form": 0, "values": {"email": "a@b.org", "senha": "x"}}
            )
        )
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIn("não repito", receipt.message)
        self.assertIn("Sessão do navegador encerrada", self.browser.end()["message"])
        self.assertEqual(self.browser.status(), {"session": None, "pending": 0})


class WorkerTests(OfflineCase):
    def test_private_addresses_and_other_methods_are_refused_before_sending(self):
        sent = []
        resolve = lambda *a, **k: [(None, None, None, None, ("10.0.0.5", 443))]  # noqa: E731
        with self.assertRaisesRegex(ValueError, "não público"):
            browser_worker.request(
                {"method": "GET", "url": "https://a.example.org/"},
                lambda: sent.append(1),
                resolve=resolve,
            )
        with self.assertRaises(ValueError):
            browser_worker.request(
                {"method": "DELETE", "url": "https://a.example.org/"}, lambda: sent.append(1)
            )
        self.assertEqual(sent, [])


class ApiTests(OfflineCase):
    allow_loopback = True

    def test_steps_go_through_the_common_confirmation_and_the_journal_never_sees_the_password(self):
        capabilities = CapabilityRegistry(["browser"])
        capabilities.publish(CapabilityStatus("browser", CapabilityState.READY, "Teste."))
        http = FakeHTTP()
        browser = BrowserForms(capabilities, http=http)
        runtime = CoreRuntime(capabilities)
        runtime.register_executor("browser", browser)
        server = LocalApiServer(runtime, capabilities, browser=browser)
        server.start()
        self.addCleanup(server.stop)
        from urllib.request import Request, urlopen

        def call(path, payload=None):
            body = None if payload is None else json.dumps(payload).encode()
            headers = {
                "Authorization": f"Bearer {server.token}",
                "Content-Type": "application/json",
            }
            with urlopen(
                Request(
                    server.url + path, data=body, method="POST" if body else "GET", headers=headers
                ),
                timeout=5,
            ) as response:
                return json.loads(response.read())

        def step(review):
            approval = call(
                "/v1/browser/proposals",
                {key: review[key] for key in ("request_id", "payload_hash")},
            )
            self.assertNotIn(SECRET, json.dumps(approval))
            return call(
                f"/v1/note-proposals/{approval['approval_id']}/confirm",
                {"token": approval["token"]},
            )

        http.answers.append(page(LOGIN))
        self.assertEqual(
            step(
                call(
                    "/v1/browser/preview",
                    {"action": "open", "url": "https://biblioteca.example.org/entrar"},
                )
            )["state"],
            "confirmed",
        )
        http.answers.append(page(HOME))
        review = call(
            "/v1/browser/preview",
            {"action": "submit", "form": 0, "values": {"email": "a@b.org", "senha": SECRET}},
        )
        self.assertEqual(step(review)["state"], "dispatched")
        self.assertNotIn(
            SECRET,
            json.dumps(
                [
                    runtime.recent_messages(50),
                    runtime.recent_activity(100),
                    runtime.execution_history(1, "UTC"),
                ],
                default=str,
            ),
        )
        self.assertEqual(call("/v1/browser")["session"]["title"], "Minha conta")
        self.assertIn("encerrada", call("/v1/browser/end", {})["message"])
