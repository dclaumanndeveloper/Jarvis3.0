"""Conexão da conta Gmail para criar rascunhos: OAuth no navegador, cofre do sistema e revogação.

Só o executor ``gmail_draft`` (``gmail_draft.py``) usa a conexão, e ele só cria rascunho. O escopo
``gmail.compose`` é pedido **somente** quando o usuário clica em Conectar na tela e informa o
próprio Client ID de app Desktop do Google Cloud; nada é pedido ao iniciar, nenhuma conta é
conectada por padrão e nenhum Client ID acompanha o projeto.

- O navegador do sistema abre a tela de consentimento do Google (PKCE, retorno em ``127.0.0.1``).
- O token fica só no cofre do sistema (``CalendarVault`` com outro serviço) e na RAM; nunca em
  arquivo, log, auditoria ou resposta da API. As respostas do Google nunca são repassadas.
- Só a URL de token e a de revogação do Google são chamadas, sem redirecionamento.
- Desconectar apaga o cofre e tenta revogar a autorização no Google; se não conseguir, diz onde
  revogar.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .calendar_auth import CalendarVault, OAuthCallback
from .capabilities import CapabilityState, CapabilityStatus
from .gmail_draft import DRAFT_SCOPE, MAX_RESPONSE, GmailDraftError, _NoRedirect

PROVIDER = "google"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CLIENT_ID = re.compile(r"[0-9A-Za-z._-]{6,150}\.apps\.googleusercontent\.com")
CLIENT_SECRET = re.compile(r"[0-9A-Za-z._~-]{0,200}")
# Escopos do Gmail que ampliariam o poder além de rascunhos: a conexão é recusada se concedidos.
FORBIDDEN_SCOPES = (
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.insert",
)
CALLBACK_TEXT = "Retorne ao Jarvis. Nenhum e-mail foi enviado por este login."
CONNECT_NOTE = (
    "Ao conectar, o Google mostra a permissão «gmail.compose». Ela serve para criar rascunhos, "
    "mas o "
    "Google a descreve como «gerenciar rascunhos e enviar e-mails»: o Jarvis só chama a criação de "
    "rascunho e nunca o envio, e cada rascunho ainda pede a sua confirmação."
)


class GmailVault(CalendarVault):
    """Mesmo cofre dos calendários, em outro serviço: as conexões nunca se misturam."""

    def __init__(self, workspace):
        super().__init__(workspace)
        self.service = (
            "Jarvis3.GmailDraft." + hashlib.sha256(str(workspace.resolve()).encode()).hexdigest()
        )


def post_form(url, fields):
    """POST de formulário só para as duas URLs do Google; sem redirecionamento nem corpo de erro."""
    if url not in {TOKEN_URL, REVOKE_URL}:
        raise ValueError("Destino não permitido.")
    request = Request(
        url,
        data=urlencode(fields).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=10) as reply:
            raw = reply.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError("Resposta excede o limite.")
            return reply.status, json.loads(raw) if raw else {}
    except HTTPError as error:
        with error:
            return error.code, {}


def _bounded(value, limit):
    return value if isinstance(value, str) and 0 < len(value) <= limit else ""


def validate_client(value):
    """Client ID (e segredo opcional) de app Desktop; só o formato, nada é consultado."""
    if not isinstance(value, dict) or set(value) - {"client_id", "client_secret"}:
        raise GmailDraftError("Informe o Client ID do app Desktop e, se houver, o segredo.")
    client_id = value.get("client_id")
    secret = value.get("client_secret", "")
    if not isinstance(client_id, str) or not CLIENT_ID.fullmatch(client_id.strip()):
        raise GmailDraftError("Client ID inválido: ele termina em .apps.googleusercontent.com.")
    if not isinstance(secret, str) or not CLIENT_SECRET.fullmatch(secret.strip()):
        raise GmailDraftError("Segredo do cliente inválido.")
    return client_id.strip(), secret.strip()


class GmailDraftAccount:
    """Executor ``gmail_draft`` com conta: contrato do ``GmailDraftStore`` mais a conexão."""

    capability = "gmail_draft"

    def __init__(
        self,
        workspace,
        capabilities,
        store_factory,
        *,
        vault=None,
        http=post_form,
        oauth_factory=OAuthCallback,
        clock=time.time,
    ):
        self.project_id = workspace.name
        self._capabilities = capabilities
        self._vault = vault if vault is not None else GmailVault(workspace)
        self._http, self._oauth_factory, self._clock = http, oauth_factory, clock
        self._lock = threading.RLock()
        self._session = None
        self._auth = None
        self._connecting = False
        self._peek = False
        self._cancel = threading.Event()
        self._thread = None
        self._message = ""
        self._closed = False
        self._store = store_factory(self._token_source)
        self.publish()

    # ---- estado ---------------------------------------------------------------------------
    def publish(self):
        connected = self._session is not None
        self._capabilities.publish(
            CapabilityStatus(
                self.capability,
                CapabilityState.READY if connected else CapabilityState.DISABLED,
                "Conta conectada; cada rascunho exige confirmação e nada é enviado."
                if connected
                else "Conecte a conta no painel; nenhuma conta é conectada por padrão.",
            )
        )

    def status(self):
        with self._lock:
            self._peek = True
            try:
                base = self._store.status()
            finally:
                self._peek = False
            return {
                **base,
                "project_id": self.project_id,
                "connected": self._session is not None,
                "connecting": self._connecting,
                "auth_pending": self._auth is not None,
                "message": self._message,
                "connect_note": CONNECT_NOTE,
            }

    # ---- token ----------------------------------------------------------------------------
    def _token_source(self):
        with self._lock:
            session = self._session
            if session is None:
                return None
            if not self._peek and session["expires_at"] - self._clock() < 60:
                session = self._refresh(session)
            return {"access_token": session["access_token"], "scopes": [DRAFT_SCOPE]}

    def _refresh(self, session):
        try:
            status, reply = self._http(
                TOKEN_URL,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": session["refresh_token"],
                    "client_id": session["client_id"],
                    **(
                        {"client_secret": session["client_secret"]}
                        if session["client_secret"]
                        else {}
                    ),
                },
            )
        except Exception:  # noqa: BLE001 - queda de rede: nada é criado, o usuário tenta de novo
            raise ValueError(
                "Não foi possível renovar o acesso ao Gmail agora. Nada foi criado."
            ) from None
        access = _bounded(reply.get("access_token") if isinstance(reply, dict) else None, 8192)
        lifetime = reply.get("expires_in") if isinstance(reply, dict) else None
        if status in (400, 401):
            self._session = None
            self.publish()
            raise ValueError(
                "A autorização do Gmail expirou ou foi revogada. Conecte a conta de novo."
            )
        if status != 200 or not access or type(lifetime) is not int or not 60 <= lifetime <= 86400:
            raise ValueError("Não foi possível renovar o acesso ao Gmail agora. Nada foi criado.")
        self._session = {**session, "access_token": access, "expires_at": self._clock() + lifetime}
        return self._session

    # ---- conexão --------------------------------------------------------------------------
    def connect(self, value):
        """Inicia o login no navegador. Só o clique em Conectar chega aqui."""
        client_id, secret = validate_client(value)
        with self._lock:
            if self._closed:
                raise GmailDraftError("Serviço encerrado.")
            if self._connecting:
                raise GmailDraftError("Já existe um login em andamento. Cancele-o antes de outro.")
            self._connecting, self._auth, self._message = True, None, ""
            self._cancel = threading.Event()
            cancel = self._cancel
            self._thread = threading.Thread(
                target=self._connect_work, args=(client_id, secret, cancel), daemon=True
            )
            self._thread.start()
        return {"message": "Abrindo o login do Google. Autorize no navegador e volte ao Jarvis."}

    def _connect_work(self, client_id, secret, cancel):
        message = "Conexão não concluída. Nada foi guardado."
        session, tried_save, kept = None, False, False
        try:
            self._vault.backend()  # o cofre do sistema precisa existir antes de abrir o navegador
            config = {"client_id": client_id, "writable": True}
            callback = self._oauth_factory(
                PROVIDER, config, scope=DRAFT_SCOPE, message=CALLBACK_TEXT
            )
            with self._lock:
                self._auth = {"url": callback.url}
            code = callback.wait(cancel)
            with self._lock:
                self._auth = None
            status, reply = self._http(
                TOKEN_URL,
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": client_id,
                    "redirect_uri": callback.redirect_uri,
                    "code_verifier": callback.verifier,
                    **({"client_secret": secret} if secret else {}),
                },
            )
            session = self._accept(status, reply, client_id, secret)
            if cancel.is_set() or self._closed:
                raise ValueError("Cancelado.")
            tried_save = True
            self._vault.save(PROVIDER, session)
            with self._lock:
                if cancel.is_set() or self._closed:
                    raise ValueError("Cancelado.")
                self._session = session
                kept = True
                self.publish()
            message = "Conta Gmail conectada para criar rascunhos. Nada é enviado."
        except GmailDraftError as error:
            message = str(error)
        except Exception:  # noqa: BLE001 - nunca repassa texto do Google, de rede ou do cofre
            pass
        finally:
            if session is not None and not kept:
                # O Google já concedeu o acesso (e o cofre pode ter recebido): desfaz os dois e
                # diz exatamente o que sobrou, em vez de afirmar que nada foi guardado.
                message = self._abandon(session, tried_save, cancel.is_set() or self._closed)
            with self._lock:
                self._connecting, self._auth, self._message = False, None, message

    def _abandon(self, session, tried_save, cancelled):
        """Revoga o acesso recém-concedido, apaga o que chegou ao cofre e relata o resultado."""
        revoked = self._revoke(session["refresh_token"])
        forgotten = True
        if tried_save:
            try:
                self._vault.forget(PROVIDER)
            except Exception:  # noqa: BLE001
                forgotten = False
        message = "Login cancelado." if cancelled else "Conexão não concluída."
        if revoked and forgotten:
            return message + " A autorização foi revogada no Google e nada ficou guardado."
        if not revoked:
            message += (
                " Não consegui revogar no Google: remova o Jarvis em "
                "myaccount.google.com/permissions."
            )
        if not forgotten:
            message += " O cofre não confirmou a remoção: use Desconectar a conta."
        return message

    def _accept(self, status, reply, client_id, secret):
        if status != 200 or not isinstance(reply, dict):
            raise GmailDraftError(
                "O Google recusou a conexão. Confira o Client ID e tente de novo."
            )
        access = _bounded(reply.get("access_token"), 8192)
        refresh = _bounded(reply.get("refresh_token"), 8192)
        lifetime = reply.get("expires_in")
        granted = _bounded(reply.get("scope"), 2000).split()
        if (
            not access
            or not refresh
            or str(reply.get("token_type", "")).lower() != "bearer"
            or type(lifetime) is not int
            or not 60 <= lifetime <= 86400
        ):
            raise GmailDraftError("Credencial recebida inválida. Nada foi guardado.")
        if DRAFT_SCOPE not in granted:
            raise GmailDraftError("A permissão de rascunho não foi concedida. Nada foi guardado.")
        if any(scope in FORBIDDEN_SCOPES for scope in granted):
            self._revoke(refresh)
            raise GmailDraftError(
                "O Google concedeu permissões além de rascunho. Conexão recusada."
            )
        return {
            "provider": PROVIDER,
            "writable": True,
            "expires_at": self._clock() + lifetime,
            "access_token": access,
            "refresh_token": refresh,
            "client_id": client_id,
            "client_secret": secret,
            "subject": "gmail-draft",
            "label": "Gmail (rascunhos)",
        }

    def auth_url(self, _value=None):
        with self._lock:
            if not self._auth or self._closed or self._cancel.is_set():
                raise GmailDraftError("Login ausente ou expirado. Clique em Conectar de novo.")
            return {"url": self._auth["url"]}

    def cancel(self, _value=None):
        with self._lock:
            self._cancel.set()
            self._auth = None
        return {"message": "Login cancelado. Nada foi guardado."}

    def restore(self, _value=None):
        """Carrega a conexão já guardada no cofre; não abre o navegador nem pede permissão nova."""
        with self._lock:
            if self._connecting:
                raise GmailDraftError("Há um login em andamento.")
        try:
            saved = self._vault.load(PROVIDER)
        except ValueError as error:
            raise GmailDraftError(str(error)[:200] or "Nenhuma conexão salva.") from None
        with self._lock:
            self._session = saved
            self._message = "Conexão salva carregada."
            self.publish()
        return {"message": self._message}

    def _revoke(self, token):
        try:
            status, _ = self._http(REVOKE_URL, {"token": token})
            return status == 200
        except Exception:  # noqa: BLE001
            return False

    def disconnect(self, _value=None):
        """Apaga o cofre e tenta revogar no Google. Sem confirmação extra: só remove um acesso."""
        with self._lock:
            session = self._session
            self._cancel.set()
            self._auth = None
            self._session = None
            self._store.discard()
            self.publish()
        try:
            saved = session or self._vault.load(PROVIDER)
        except ValueError:
            saved = None
        revoked = self._revoke(saved["refresh_token"]) if saved else False
        try:
            self._vault.forget(PROVIDER)
        except ValueError as error:
            raise GmailDraftError(
                "A conexão saiu da memória, mas o cofre não confirmou a remoção: "
                + str(error)[:150]
            ) from None
        return {
            "message": "Conta desconectada."
            + (
                " A autorização foi revogada no Google."
                if revoked
                else " Não consegui revogar no Google: remova o Jarvis em "
                "myaccount.google.com/permissions."
            )
        }

    # ---- contrato do executor (delegado ao store) --------------------------------------------
    def prepare(self, action, payload):
        return self._store.prepare(action, payload)

    def action(self, parameters):
        return self._store.action(parameters)

    def summary(self, parameters):
        return self._store.summary(parameters)

    def discard(self):
        self._store.discard()

    def reset(self):
        """Troca de projeto/restauração: descarta revisões, cancela o login, solta a sessão."""
        with self._lock:
            self._cancel.set()
            self._auth = None
            self._session = None
            self._store.reset()
            self.publish()

    def close(self):
        with self._lock:
            self._closed = True
        self.reset()

    def __call__(self, proposal):
        return self._store(proposal)
