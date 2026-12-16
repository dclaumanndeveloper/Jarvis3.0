"""Rascunho de e-mail no Gmail: uma escrita revisada, de uso único, que só CRIA o rascunho.

O rascunho fica na conta do usuário, na pasta Rascunhos; o usuário o revisa e envia
pelo próprio Gmail.
Este módulo não tem caminho de envio: só chama ``drafts.create`` e ``drafts.get``. O escopo OAuth
``gmail.compose`` que o Google exige para criar rascunhos também permite enviar, por isso
o código fixa a
URL de rascunhos e os testes garantem que nada mais é chamado.

Sem uma conexão que tenha concedido ``gmail.compose`` o executor se recusa (nada é enviado).
O leitor
``gmail_connector`` continua somente leitura e não é alterado.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from email.message import EmailMessage
from email.policy import SMTP
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import scan_secrets

DRAFT_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
DRAFTS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
REVIEW_TTL = 300
MAX_RECIPIENTS = 5
MAX_SUBJECT = 200
MAX_BODY = 20_000
MAX_RESPONSE = 256 * 1024
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
_DRAFT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_FIELDS = {"to", "subject", "body"}
EFFECT = (
    "Cria UM rascunho na sua conta do Gmail (pasta Rascunhos). "
    "Nada é enviado: você revisa e envia pelo Gmail. "
    "O destinatário, o assunto e o texto saem do computador para o Google."
)


class GmailDraftError(ValueError):
    """Mensagem segura para mostrar ao usuário."""


def validate(value):
    """Rascunho normalizado ou GmailDraftError. Campos exatos; nada é convertido."""
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise GmailDraftError("Rascunho inválido: use exatamente destinatários, assunto e texto.")
    recipients = value["to"]
    if not isinstance(recipients, list) or not 1 <= len(recipients) <= MAX_RECIPIENTS:
        raise GmailDraftError(f"Destinatários: de 1 a {MAX_RECIPIENTS} endereços.")
    cleaned = []
    for address in recipients:
        if (
            not isinstance(address, str)
            or not _ADDRESS.fullmatch(address.strip())
            or len(address.strip()) > 254
        ):
            raise GmailDraftError(
                "Destinatário inválido: use só endereços simples como nome@exemplo.com."
            )
        cleaned.append(address.strip())
    if len({address.casefold() for address in cleaned}) != len(cleaned):
        raise GmailDraftError("Destinatários repetidos.")
    subject, body = value["subject"], value["body"]
    if (
        not isinstance(subject, str)
        or not subject.strip()
        or len(subject.strip()) > MAX_SUBJECT
        or any(ord(c) < 32 or ord(c) == 127 for c in subject)
    ):
        raise GmailDraftError(f"Assunto: texto de 1 a {MAX_SUBJECT} caracteres, em uma linha só.")
    if (
        not isinstance(body, str)
        or not body.strip()
        or len(body) > MAX_BODY
        or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in body)
    ):
        raise GmailDraftError(f"Texto: de 1 a {MAX_BODY} caracteres, sem caracteres de controle.")
    kinds = sorted(
        {item["kind"] for item in scan_secrets(subject + "\n" + body, include_pii=False)}
    )
    if kinds:
        raise GmailDraftError(
            "O rascunho parece conter um segredo ("
            + ", ".join(kinds)
            + "). Remova-o antes de enviar ao Google."
        )
    return {"to": cleaned, "subject": subject.strip(), "body": body.strip("\n")}


def raw_message(draft):
    """Mensagem RFC 5322 em base64url, como a API de rascunhos espera (texto já validado)."""
    message = EmailMessage(policy=SMTP)
    message["To"] = ", ".join(draft["to"])
    message["Subject"] = draft["subject"]
    message.set_content(draft["body"])
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(method, url, *, token, body=None):
    """Só a URL fixa de rascunhos (e um id validado); sem redirecionamento nem corpo de erro."""
    # POST só na URL exata de criação. ``POST .../drafts/send`` é o envio do Gmail,
    # então um id nunca aceita POST.
    if method == "POST":
        allowed = url == DRAFTS_URL
    elif method == "GET":
        allowed = url.startswith(DRAFTS_URL + "/") and bool(
            _DRAFT_ID.fullmatch(url[len(DRAFTS_URL) + 1 :].split("?")[0])
        )
    else:
        allowed = False
    if not allowed:
        raise ValueError("Destino não permitido.")
    headers = {"Accept": "application/json", "Authorization": "Bearer " + token}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    try:
        with build_opener(_NoRedirect()).open(
            Request(url, data=data, headers=headers, method=method), timeout=10
        ) as reply:
            raw = reply.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError("Resposta excede o limite.")
            return reply.status, json.loads(raw) if raw else {}
    except HTTPError as error:
        with error:
            return error.code, {}


class GmailDraftStore:
    """Executor da capacidade ``gmail_draft``: uma criação revisada e de uso único.

    ``token_source()`` devolve ``{"access_token": str, "scopes": [str]}`` ou ``None``;
    ``http`` tem a forma de :func:`request`. Nenhum dos dois é iniciado por este módulo:
    sem conexão, a execução é recusada.
    """

    def __init__(self, *, token_source=None, http=request, clock=time.monotonic):
        self._token_source = token_source
        self._http = http
        self._clock = clock
        self._pending = {}

    def status(self):
        connected = False
        if self._token_source is not None:
            try:
                connected = DRAFT_SCOPE in ((self._token_source() or {}).get("scopes") or [])
            except Exception:  # noqa: BLE001 - o estado nunca deve quebrar por uma conexão ruim
                connected = False
        return {
            "connected": connected,
            "scope": DRAFT_SCOPE,
            "effect": EFFECT,
            "limits": {"recipients": MAX_RECIPIENTS, "subject": MAX_SUBJECT, "body": MAX_BODY},
            "statement": "Só cria rascunho. Enviar continua sendo um passo seu, no Gmail.",
        }

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if action != "create" or not isinstance(payload, dict):
            raise GmailDraftError("Ação inválida.")
        self._expire()
        if len(self._pending) >= 3:
            raise GmailDraftError("Descarte as revisões anteriores antes de preparar outra.")
        draft = validate(payload.get("draft"))
        request_id = secrets.token_hex(16)
        request_body = {"kind": "create", "draft": draft}
        signature = _digest({"id": request_id, "request": request_body})
        self._pending[request_id] = {
            "request": request_body,
            "hash": signature,
            "expires": self._clock() + REVIEW_TTL,
        }
        return {
            "request_id": request_id,
            "payload_hash": signature,
            "expires_in": REVIEW_TTL,
            "preview": {
                "to": draft["to"],
                "subject": draft["subject"],
                "body": draft["body"],
                "effect": EFFECT,
            },
        }

    def _item(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != _digest({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        self._item(parameters)
        return "create"

    def summary(self, parameters):
        draft = self._item(parameters)["request"]["draft"]
        subject, count = draft["subject"][:60], len(draft["to"])
        return f"Gmail: criar rascunho «{subject}» para {count} destinatário(s); não envia."

    def discard(self):
        self._pending.clear()

    def reset(self):
        self.discard()

    close = reset

    def _token(self):
        if self._token_source is None:
            raise ValueError("Nenhuma conta Gmail está conectada para criar rascunhos.")
        connection = self._token_source()
        if (
            not isinstance(connection, dict)
            or not isinstance(connection.get("access_token"), str)
            or not connection["access_token"]
            or DRAFT_SCOPE not in (connection.get("scopes") or [])
        ):
            raise ValueError("A conta Gmail conectada não concedeu a permissão de rascunho.")
        return connection["access_token"]

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "gmail_draft" or proposal.action != "create":
                raise ValueError("Ação inválida.")
            item = self._item(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
            draft = validate(item["request"]["draft"])
            token = self._token()
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        uncertain = (
            "Não foi possível confirmar a criação do rascunho. "
            "Confira a pasta Rascunhos do Gmail antes de repetir. "
            "Sem nova tentativa automática."
        )
        try:
            status, created = self._http(
                "POST", DRAFTS_URL, token=token, body={"message": {"raw": raw_message(draft)}}
            )
        except Exception:  # noqa: BLE001 - tempo esgotado ou queda: o efeito pode ter ocorrido
            return ExecutionReceipt(EffectState.UNCERTAIN, uncertain, {})
        if 400 <= status < 500:
            return ExecutionReceipt(
                EffectState.FAILED,
                f"O Gmail recusou o rascunho (código {status}). Nada foi criado.",
                {},
            )
        draft_id = created.get("id") if isinstance(created, dict) else None
        if status != 200 or not isinstance(draft_id, str) or not _DRAFT_ID.fullmatch(draft_id):
            return ExecutionReceipt(EffectState.UNCERTAIN, uncertain, {})
        try:
            check, found = self._http("GET", f"{DRAFTS_URL}/{draft_id}?format=minimal", token=token)
        except Exception:  # noqa: BLE001
            return ExecutionReceipt(EffectState.UNCERTAIN, uncertain, {})
        if check == 200 and isinstance(found, dict) and found.get("id") == draft_id:
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                "Rascunho criado no Gmail. Revise e envie pelo próprio Gmail.",
                {"state_verified": True, "draft_id": draft_id},
            )
        return ExecutionReceipt(EffectState.UNCERTAIN, uncertain, {})
