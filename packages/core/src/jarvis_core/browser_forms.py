"""A reviewed, step-by-step browser for sign-ins and forms on one site (phase 15.10).

- One session at a time, on one HTTPS host you open. Every network step (opening a page,
  sending a form) is its own review and confirmation; nothing runs on its own.
- The page is read as text and its forms are listed field by field. A form is sent only to the
  same host, with exactly the fields the review showed: hidden fields come from the page and are
  shown, unknown fields are refused, checkboxes that accept terms are called out.
- Passwords are typed for one step and kept only in RAM until that step runs. The review and the
  journal never see them: the proposal holds a request id and an HMAC with a per-run key. They are
  never written to disk, never kept for a second step and never filled automatically.
- Cookies live in RAM for this session only and go only to its host. Ending the session (or 15
  minutes without use, or changing project) forgets cookies, pages and pending steps.
- Forms that ask for card numbers, security codes or government ID numbers, or that upload
  files, are refused: those are for you to fill in your own browser.
- Redirects are followed only on the same host and only as GET; a site that asks to resend the
  form elsewhere (307/308) or to go to another host stops the step.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import subprocess
import sys
import time
from html.parser import HTMLParser
from threading import Lock
from urllib.parse import urlencode, urljoin, urlsplit

from .receipts import EffectState, ExecutionReceipt
from .web_fetch import html_text, public_url

IDLE_SECONDS = 15 * 60
MAX_STEPS = 30
MAX_PENDING = 3
MAX_FIELDS = 60
MAX_VALUE = 2000
MAX_REDIRECTS = 5
MAX_COOKIES = 50
TEXT_TYPES = {"text", "email", "search", "tel", "url", "number", "date", "time", "month", "week"}
BUTTON_TYPES = {"submit", "image"}
IGNORED_TYPES = {"button", "reset"}
FORBIDDEN = re.compile(
    r"cc-|card|cart[aã]o|cvv|cvc|csc|security.?code|c[oó]digo.?de.?seguran|validade|expir"
    r"|\bcpf\b|\bssn\b|social.?security|passport|passaporte|\brg\b|\bcnh\b|\biban\b|routing|ag[eê]ncia|conta.?corrente",
    re.IGNORECASE,
)
CONSENT = re.compile(
    r"termo|aceit|concord|agree|terms|consent|polític|privacy|newsletter|marketing", re.IGNORECASE
)


class FormParser(HTMLParser):
    """Forms and their fields; labels by ``for`` or by wrapping."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self.labels = [], {}
        self.form = self.select = self.textarea = None
        self.label_for, self.label_text, self.in_label = None, [], False
        self.wrapped = []

    def handle_starttag(self, tag, attrs):
        attributes = {key: (value or "") for key, value in attrs}
        if tag == "form":
            self.form = {
                "method": attributes.get("method", "get").upper(),
                "action": attributes.get("action", ""),
                "enctype": attributes.get("enctype", "application/x-www-form-urlencoded").lower(),
                "fields": [],
                "unsupported": "",
            }
            self.forms.append(self.form)
        elif tag == "label":
            self.in_label, self.label_for, self.label_text, self.wrapped = (
                True,
                attributes.get("for"),
                [],
                [],
            )
        if self.form is None:
            return
        if tag == "input":
            kind = attributes.get("type", "text").lower()
            field = {
                "name": attributes.get("name", ""),
                "id": attributes.get("id", ""),
                "type": kind,
                "value": attributes.get("value", "on" if kind in {"checkbox", "radio"} else ""),
                "checked": "checked" in attributes,
                "autocomplete": attributes.get("autocomplete", ""),
                "placeholder": attributes.get("placeholder", ""),
            }
            if kind == "file":
                self.form["unsupported"] = "envia arquivos"
            self.form["fields"].append(field)
            if self.in_label:
                self.wrapped.append(field)
        elif tag == "select":
            self.select = {
                "name": attributes.get("name", ""),
                "id": attributes.get("id", ""),
                "type": "select",
                "options": [],
                "value": "",
                "autocomplete": attributes.get("autocomplete", ""),
                "placeholder": "",
            }
            self.form["fields"].append(self.select)
            if self.in_label:
                self.wrapped.append(self.select)
        elif tag == "option" and self.select is not None:
            self.select["options"].append(attributes.get("value", ""))
            if "selected" in attributes or len(self.select["options"]) == 1:
                self.select["value"] = attributes.get("value", "")
        elif tag == "textarea":
            self.textarea = {
                "name": attributes.get("name", ""),
                "id": attributes.get("id", ""),
                "type": "textarea",
                "value": "",
                "autocomplete": "",
                "placeholder": attributes.get("placeholder", ""),
            }
            self.form["fields"].append(self.textarea)
        elif tag == "button":
            kind = attributes.get("type", "submit").lower()
            if kind == "submit" and attributes.get("name"):
                self.form["fields"].append(
                    {
                        "name": attributes["name"],
                        "id": attributes.get("id", ""),
                        "type": "submit",
                        "value": attributes.get("value", ""),
                        "autocomplete": "",
                        "placeholder": "",
                    }
                )

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None
        elif tag == "select":
            self.select = None
        elif tag == "textarea":
            self.textarea = None
        elif tag == "label":
            text = " ".join(" ".join(self.label_text).split())[:120]
            if self.label_for:
                self.labels[self.label_for] = text
            for field in self.wrapped:
                field.setdefault("label", text)
            self.in_label = False

    def handle_data(self, data):
        if self.in_label:
            self.label_text.append(data)
        if self.textarea is not None:
            self.textarea["value"] += data


def parse_forms(html, page_url):
    parser = FormParser()
    parser.feed(html)
    host = urlsplit(page_url).hostname
    forms = []
    for index, form in enumerate(parser.forms[:10]):
        fields = []
        for field in form["fields"][:MAX_FIELDS]:
            if field["type"] in IGNORED_TYPES or not field["name"]:
                continue
            label = (
                field.get("label")
                or parser.labels.get(field.get("id"), "")
                or field.get("placeholder", "")
            )
            fields.append(
                {
                    **field,
                    "label": " ".join(label.split())[:120],
                    "value": str(field.get("value", ""))[:MAX_VALUE],
                }
            )
        unsupported = form["unsupported"]
        try:
            action = public_url(urljoin(page_url, form["action"] or page_url).split("#", 1)[0])
        except ValueError:
            action, unsupported = "", unsupported or "o endereço de envio não é HTTPS público"
        if not unsupported and urlsplit(action).hostname != host:
            unsupported = f"envia para outro site ({urlsplit(action).hostname})"
        if not unsupported and form["method"] not in {"GET", "POST"}:
            unsupported = "método de envio não suportado"
        if not unsupported and form["enctype"] != "application/x-www-form-urlencoded":
            unsupported = "formato de envio não suportado"
        if not unsupported and any(
            FORBIDDEN.search(
                " ".join(
                    (item["name"], item["label"], item["autocomplete"], item.get("placeholder", ""))
                )
            )
            for item in fields
            if item["type"] != "hidden"
        ):
            unsupported = (
                "pede cartão, código de segurança, conta bancária ou documento; preencha você mesmo"
            )
        forms.append(
            {
                "index": index,
                "method": form["method"],
                "action": action,
                "fields": fields,
                "unsupported": unsupported,
            }
        )
    return forms


def run_request(value):
    """The worker process, with a hard deadline. Returns its JSON answer."""
    process = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.browser_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        output, _ = process.communicate(json.dumps(value).encode(), timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return {"error": "Tempo esgotado.", "sent": True}
    if process.returncode != 0 or len(output) > 3 * 1024 * 1024:
        return {"error": "Worker do navegador indisponível.", "sent": True}
    return json.loads(output)


class BrowserForms:
    """Executor of capability ``browser``: one reviewed step per confirmation."""

    def __init__(self, capabilities=None, *, http=run_request, clock=time.monotonic):
        self.capabilities = capabilities
        self._http = http
        self._clock = clock
        self._lock = Lock()
        self._key = secrets.token_bytes(32)
        self._session = None
        self._pending = {}

    # --- state ---

    def _expire(self):
        if self._session is not None and self._clock() - self._session["used"] > IDLE_SECONDS:
            self.end()

    def end(self):
        with self._lock:
            self._session, self._pending = None, {}
            self._key = secrets.token_bytes(32)
        return {
            "message": "Sessão do navegador encerrada: cookies, páginas e passos pendentes "
            "apagados."
        }

    def status(self):
        self._expire()
        session = self._session
        if session is None:
            return {"session": None, "pending": 0}
        page = session["page"]
        forms = [
            {
                **form,
                "fields": [
                    {key: item[key] for key in ("name", "type", "label")}
                    | {
                        "value": "" if item["type"] == "password" else item["value"][:200],
                        "options": item.get("options", [])[:50],
                        "checked": item.get("checked", False),
                    }
                    for item in form["fields"]
                ],
            }
            for form in page["forms"]
        ]
        return {
            "session": {
                "host": session["host"],
                "url": page["url"],
                "title": page["title"],
                "text": page["text"][:4000],
                "status": page["status"],
                "forms": forms,
                "steps": session["steps"],
                "max_steps": MAX_STEPS,
                "cookies": len(session["cookies"]),
                "expires_in": max(0, int(IDLE_SECONDS - (self._clock() - session["used"]))),
            },
            "pending": len(self._pending),
        }

    # --- review ---

    def _seal(self, payload, preview):
        if len(self._pending) >= MAX_PENDING:
            raise ValueError("Confirme ou descarte os passos abertos do navegador antes.")
        request_id = secrets.token_hex(16)
        mac = hmac.new(
            self._key, json.dumps(payload, sort_keys=True).encode(), hashlib.sha256
        ).hexdigest()
        self._pending[request_id] = {"payload": payload, "hash": mac, "preview": preview}
        return {"request_id": request_id, "payload_hash": mac, "preview": preview}

    def prepare(self, action, parameters):
        self._expire()
        if not isinstance(parameters, dict):
            raise ValueError("Passo inválido.")
        with self._lock:
            if action == "open":
                url = public_url(parameters.get("url"))
                host = urlsplit(url).hostname
                session = self._session
                if session is not None and host != session["host"]:
                    raise ValueError(
                        f"A sessão está em {session['host']}; encerre-a antes de abrir outro site."
                    )
                if session is not None and session["steps"] >= MAX_STEPS:
                    raise ValueError("Limite de passos desta sessão; encerre e comece outra.")
                preview = {
                    "kind": "open",
                    "url": url,
                    "host": host,
                    "effect": "Abre esta página e lê o texto e os formulários. "
                    + (
                        "Usa os cookies desta sessão, só em RAM."
                        if session
                        else "Começa uma sessão nova neste site; cookies ficam só em RAM."
                    ),
                }
                return self._seal(
                    {"kind": "open", "url": url, "version": session["version"] if session else 0},
                    preview,
                )
            if action != "submit":
                raise ValueError("Passo do navegador inválido.")
            session = self._session
            if session is None:
                raise ValueError("Abra uma página antes de enviar um formulário.")
            if session["steps"] >= MAX_STEPS:
                raise ValueError("Limite de passos desta sessão; encerre e comece outra.")
            forms = session["page"]["forms"]
            index = parameters.get("form")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(forms):
                raise ValueError("Formulário não encontrado nesta página.")
            form = forms[index]
            if form["unsupported"]:
                raise ValueError(
                    f"Este formulário não pode ser enviado daqui: {form['unsupported']}."
                )
            values = parameters.get("values") or {}
            button = parameters.get("button")
            if not isinstance(values, dict) or len(values) > MAX_FIELDS:
                raise ValueError("Valores inválidos.")
            known = {item["name"] for item in form["fields"] if item["type"] != "hidden"}
            unknown = sorted(set(values) - known)
            if unknown:
                raise ValueError(f"Campo que não está no formulário: {unknown[0][:60]}.")
            fields, shown, warnings, secrets_sent = [], [], [], 0
            used_button = False
            radio_done = set()
            for item in form["fields"]:
                name, kind = item["name"], item["type"]
                given = values.get(name)
                if given is not None and (
                    not isinstance(given, (str, bool))
                    or (isinstance(given, str) and len(given) > MAX_VALUE)
                ):
                    raise ValueError(f"Valor inválido em {name[:60]}.")
                if kind == "hidden":
                    fields.append((name, item["value"]))
                    shown.append(
                        {
                            "name": name,
                            "label": "(oculto, vem da página)",
                            "value": item["value"][:200],
                        }
                    )
                elif kind in BUTTON_TYPES:
                    if not used_button and (button is None or button == name):
                        fields.append((name, item["value"]))
                        used_button = True
                elif kind == "password":
                    if not isinstance(given, str) or not given:
                        raise ValueError(
                            f"Digite a senha de {item['label'] or name} para este passo."
                        )
                    fields.append((name, given))
                    secrets_sent += 1
                    shown.append(
                        {
                            "name": name,
                            "label": item["label"],
                            "value": f"•••••• ({len(given)} caracteres; não é guardada)",
                        }
                    )
                elif kind == "checkbox":
                    if (
                        given is True
                        or given == item["value"]
                        or (given is None and item.get("checked"))
                    ):
                        fields.append((name, item["value"]))
                        shown.append({"name": name, "label": item["label"], "value": "marcado"})
                        if CONSENT.search(f"{name} {item['label']}"):
                            warnings.append(
                                f"MARCA ACEITE OU CONSENTIMENTO: {item['label'] or name}"
                            )
                elif kind == "radio":
                    if name in radio_done:
                        continue
                    options = [
                        field["value"]
                        for field in form["fields"]
                        if field["name"] == name and field["type"] == "radio"
                    ]
                    chosen = (
                        given
                        if given is not None
                        else next(
                            (
                                field["value"]
                                for field in form["fields"]
                                if field["name"] == name
                                and field["type"] == "radio"
                                and field.get("checked")
                            ),
                            None,
                        )
                    )
                    if chosen is not None:
                        if chosen not in options:
                            raise ValueError(f"Opção inválida em {name[:60]}.")
                        fields.append((name, chosen))
                        shown.append({"name": name, "label": item["label"], "value": chosen[:200]})
                    radio_done.add(name)
                elif kind == "select":
                    chosen = given if given is not None else item["value"]
                    if chosen not in item["options"]:
                        raise ValueError(f"Opção inválida em {name[:60]}.")
                    fields.append((name, chosen))
                    shown.append({"name": name, "label": item["label"], "value": chosen[:200]})
                elif kind in TEXT_TYPES or kind == "textarea":
                    text = given if isinstance(given, str) else item["value"]
                    fields.append((name, text))
                    shown.append({"name": name, "label": item["label"], "value": text[:200]})
                else:
                    raise ValueError(f"Tipo de campo não suportado: {kind[:30]}.")
            if secrets_sent and form["method"] == "GET":
                raise ValueError("Este formulário poria a senha no endereço da página; não envio.")
            if secrets_sent:
                warnings.insert(0, f"ENVIA {secrets_sent} SENHA(S) A {session['host']}")
            preview = {
                "kind": "submit",
                "method": form["method"],
                "action": form["action"],
                "host": session["host"],
                "fields": shown,
                "warnings": warnings,
                "effect": f"Envia este formulário a {session['host']}. O que o site fizer com ele "
                "(entrar, salvar, inscrever, enviar) não pode ser desfeito daqui, e eu não repito "
                "o envio.",
            }
            payload = {
                "kind": "submit",
                "method": form["method"],
                "action": form["action"],
                "fields": fields,
                "version": session["version"],
            }
            return self._seal(payload, preview)

    def summary(self, parameters):
        entry = self._pending.get(parameters.get("request_id"))
        if entry is None or not hmac.compare_digest(
            entry["hash"], str(parameters.get("payload_hash"))
        ):
            raise ValueError("Passo do navegador ausente ou alterado.")
        preview = entry["preview"]
        if preview["kind"] == "open":
            return f"Navegador: abrir {preview['url']}. {preview['effect']}"
        fields = "; ".join(
            f"{item['label'] or item['name']}: {item['value']}" for item in preview["fields"]
        )
        alerts = " ".join(f"ATENÇÃO — {item}." for item in preview["warnings"])
        target = f"({preview['method']}) para {preview['action']}"
        text = f"{alerts} Navegador: enviar formulário {target}. Campos: {fields}."
        return f"{text} {preview['effect']}".strip()

    # --- execution ---

    def _cookie_header(self):
        cookies = self._session["cookies"] if self._session else {}
        return "; ".join(f"{name}={value}" for name, value in cookies.items())

    def _store_cookies(self, cookies, headers):
        for key, value in headers:
            if key != "set-cookie":
                continue
            first, *attributes = value.split(";")
            name, _, item = first.strip().partition("=")
            if not name or len(name) > 128 or len(item) > 4096 or re.search(r"[\s,;]", name):
                continue
            lowered = [part.strip().lower() for part in attributes]
            if "max-age=0" in lowered or any(
                part.startswith("expires=thu, 01 jan 1970") for part in lowered
            ):
                cookies.pop(name, None)
            elif name in cookies or len(cookies) < MAX_COOKIES:
                cookies[name] = item.strip()

    def _fetch(self, method, url, body, host, cookies):
        """Request and redirects on the same host; returns (status, url, html) or raises."""
        sent_any = False
        for _ in range(MAX_REDIRECTS + 1):
            headers = (
                {"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())} if cookies else {}
            )
            if body is not None:
                headers |= {
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": f"https://{host}",
                }
            answer = self._http({"method": method, "url": url, "headers": headers, "body": body})
            sent_any = sent_any or bool(answer.get("sent"))
            if "error" in answer:
                raise _StepError(answer["error"], sent_any)
            result = answer["result"]
            self._store_cookies(cookies, result.get("headers", []))
            status = result["status"]
            if 300 <= status < 400:
                location = next((v for k, v in result.get("headers", []) if k == "location"), "")
                if status in {307, 308} and method == "POST":
                    raise _StepError(
                        "O site pediu para reenviar o formulário em outro endereço; não reenvio.",
                        True,
                    )
                try:
                    target = public_url(urljoin(url, location).split("#", 1)[0])
                except ValueError as error:
                    raise _StepError(
                        f"O site redirecionou para um endereço não permitido ({error}).", sent_any
                    ) from error
                if urlsplit(target).hostname != host:
                    raise _StepError(
                        f"O site quis levar para outro site ({urlsplit(target).hostname}); parei. "
                        "Abra-o numa sessão nova se quiser.",
                        sent_any,
                    )
                method, url, body = "GET", target, None
                continue
            if result.get("binary"):
                raise _StepError(
                    "A resposta não é uma página de texto (talvez um download); nada foi salvo.",
                    sent_any,
                )
            return status, url, result.get("body", "")
        raise _StepError("Redirecionamentos demais; parei.", sent_any)

    def __call__(self, proposal):
        if proposal.capability != "browser" or proposal.action != "apply":
            return ExecutionReceipt(
                EffectState.FAILED, "Passo do navegador inválido.", {"execution_skipped": True}
            )
        self._expire()
        with self._lock:
            entry = self._pending.pop(proposal.parameters.get("request_id"), None)
            if entry is None or not hmac.compare_digest(
                entry["hash"], str(proposal.parameters.get("payload_hash"))
            ):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Passo ausente, expirado ou alterado; nada foi enviado.",
                    {"execution_skipped": True},
                )
            payload = entry.pop("payload")
            session = self._session
            if payload["kind"] == "submit" and session is None:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "A sessão terminou; nada foi enviado.",
                    {"execution_skipped": True},
                )
            if session is not None and payload["version"] != session["version"]:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "A página mudou depois da revisão; revise de novo. Nada foi enviado.",
                    {"execution_skipped": True},
                )
            host = urlsplit(payload.get("url") or payload["action"]).hostname
            cookies = dict(session["cookies"]) if session else {}
            if payload["kind"] == "open":
                method, url, body = "GET", payload["url"], None
            elif payload["method"] == "GET":
                split = urlsplit(payload["action"])
                method, url, body = (
                    "GET",
                    f"https://{split.hostname}{split.path}?{urlencode(payload['fields'])}",
                    None,
                )
            else:
                method, url, body = "POST", payload["action"], urlencode(payload["fields"])
            payload = None  # the only copy of a password goes with this step, then is dropped
            try:
                status, final, html = self._fetch(method, public_url(url), body, host, cookies)
            except _StepError as error:
                body = None
                if session is not None:
                    session["cookies"], session["used"] = cookies, self._clock()
                    session["steps"] += 1
                    session["version"] += 1  # never send the same page's form twice
                state = (
                    EffectState.UNCERTAIN if error.sent and method == "POST" else EffectState.FAILED
                )
                hint = (
                    " Confira no site; não repito o envio."
                    if state is EffectState.UNCERTAIN
                    else ""
                )
                return ExecutionReceipt(
                    state, f"{error.message}{hint}", {"execution_skipped": not error.sent}
                )
            body = None
            title, text = html_text(html)
            page = {
                "url": final,
                "title": title or final,
                "text": text,
                "status": status,
                "forms": parse_forms(html, final),
            }
            if session is None:
                session = self._session = {
                    "host": host,
                    "cookies": {},
                    "steps": 0,
                    "version": 0,
                    "used": 0.0,
                }
            session.update(cookies=cookies, page=page, used=self._clock())
            session["steps"] += 1
            session["version"] += 1
            # Any review made for the previous page is now stale.
            self._pending.clear()
        if method == "POST":
            return ExecutionReceipt(
                EffectState.DISPATCHED,
                f"Formulário enviado a {host}; o site respondeu HTTP {status}. "
                "Confira a página nova antes do próximo passo.",
                {"host": host, "http_status": status},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Página aberta em {host} (HTTP {status}).",
            {"state_verified": True, "host": host, "http_status": status},
        )


class _StepError(Exception):
    def __init__(self, message, sent):
        super().__init__(message)
        self.message, self.sent = message, sent
