"""Reviewed Google/Outlook operations, OS vault, finite workers and durable receipts."""

import json
import re
import secrets
import subprocess
import sys
import time
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, RLock, Thread

from .agenda import wall_stamp
from .calendar_auth import OAuthCallback, validate_connection
from .calendar_providers import PROVIDERS, RESPONSES, invitees, scopes, valid_calendar_id
from .calendar_reconcile import reconcile_events
from . import calendar_sync
from .calendar_background import CalendarBackgroundMixin, plan as background_plan
from .capabilities import CapabilityState, CapabilityStatus
from .receipts import EffectState, ExecutionReceipt
from .web_research import digest

ACCOUNT_ACTIONS = {"connect", "restore", "disconnect", "clear_history"}
REMOTE_ACTIONS = {
    "list", "calendars", "series", "create", "invite", "update", "delete", "respond", "sync", "auto_sync",
}


def run_calendar_worker(value, cancel):
    raw = json.dumps(value).encode()
    if len(raw) > 65536 or cancel.is_set():
        raise ValueError("Operação cancelada/excessiva.")
    child = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.calendar_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    deadline, first = time.monotonic() + 25, True
    try:
        while not cancel.is_set() and time.monotonic() < deadline:
            try:
                output, _ = child.communicate(input=raw if first else None, timeout=0.1)
                if child.returncode or len(output) > 2 * 1024 * 1024:
                    break
                result = json.loads(output)
                if not isinstance(result, dict) or result.get("ok") is not True:
                    break
                return result
            except subprocess.TimeoutExpired:
                first = False
        raise ValueError("Operação externa interrompida/não confirmada. Sem repetição automática.")
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)


def event_spec(parameters):
    if not isinstance(parameters, dict):
        raise ValueError("Evento inválido.")
    result = {}
    for key, limit in (("title", 200), ("body", 2000), ("location", 300)):
        value = parameters.get(key, "")
        if (
            not isinstance(value, str)
            or len(value) > limit
            or (key == "title" and not value.strip())
        ):
            raise ValueError("Título 1–200, descrição até 2000 e local até 300 caracteres.")
        result[key] = value
    zone, fold = parameters.get("zone"), parameters.get("fold", 0)
    start = wall_stamp(parameters.get("start"), zone, fold)
    end = wall_stamp(parameters.get("end"), zone, parameters.get("end_fold", 0))
    if not 0 < end - start <= 7 * 86400:
        raise ValueError("Fim deve ser posterior ao início, duração máxima de sete dias.")
    result.update(
        start=datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z"),
        end=datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z"),
    )
    return result


class CalendarVaultProcess:
    """OS dialogs/vault I/O also run within the cancellable subprocess deadline."""

    def __init__(self, workspace):
        self.workspace, self.cancel = str(workspace), Event()

    def call(self, action, provider, connection=None):
        result = run_calendar_worker(
            {
                "kind": "vault",
                "workspace": self.workspace,
                "action": action,
                "provider": provider,
                "connection": connection,
            },
            self.cancel,
        )
        if action != "load" and result.get("verified") is not True:
            raise ValueError("Cofre não confirmado.")
        return result

    def probe(self, provider):
        self.call("probe", provider)

    def load(self, provider):
        return validate_connection(self.call("load", provider)["connection"], provider)

    def save(self, provider, value):
        self.call("save", provider, value)

    def forget(self, provider):
        self.call("forget", provider)


def query_spec(parameters):
    zone = parameters.get("zone")
    start = wall_stamp(parameters.get("start"), zone, parameters.get("fold", 0))
    end = wall_stamp(parameters.get("end"), zone, parameters.get("end_fold", 0))
    if not 0 < end - start <= 31 * 86400:
        raise ValueError("Consulta deve cobrir entre um instante e 31 dias.")
    return {
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z"),
        "end": datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z"),
    }


class ExternalCalendars(CalendarBackgroundMixin):
    def __init__(
        self,
        workspace,
        capabilities,
        *,
        vault=None,
        worker=run_calendar_worker,
        oauth_factory=OAuthCallback,
    ):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve ser absoluto.")
        self.path, self.project_id = workspace / "external-calendars.json", workspace.name
        self.capabilities, self.vault = capabilities, vault or CalendarVaultProcess(workspace)
        self.worker, self.oauth_factory = worker, oauth_factory
        self._lock, self._cancel = RLock(), Event()
        self._sessions, self._snapshots, self._drafts = {}, {}, {}
        self._catalogs = {}  # RAM only: calendars listed by a confirmed query
        self._series = {}  # RAM only: a series master read by a confirmed query
        self._sync = {}  # RAM only (phase 15.3): sync token and mirror of the principal calendar
        self._changes = {}  # RAM only (phase 16.2): what the last incremental sync changed
        self._sync_message = None
        self._background_init()
        self._snapshot_path = workspace / "calendar-snapshots.json"
        self._restore_snapshots()
        self._receipts, self._thread, self._auth = deque(), None, None
        self._busy, self._closed = False, False
        self._message = "Contas desativadas nesta sessão. Nenhum acesso externo ao iniciar."
        self.recover()
        self.publish()

    def journal(self):
        if self.path.is_symlink():
            raise ValueError("Histórico inválido; original preservado.")
        if not self.path.exists():
            return {"version": 1, "operations": {}}
        with self.path.open("rb") as stream:
            content = stream.read(524289)
        if len(content) > 524288:
            raise ValueError("Histórico excede 512 KiB.")
        data = json.loads(content)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "operations"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or not isinstance(data["operations"], dict)
            or len(data["operations"]) > 100
        ):
            raise ValueError("Histórico de calendários incompatível.")
        for key, item in data["operations"].items():
            if (
                not isinstance(key, str)
                or not re.fullmatch(r"[0-9a-f]{32}", key)
                or not isinstance(item, dict)
                or set(item) != {"provider", "action", "state", "at", "remote_id"}
                or item["provider"] not in PROVIDERS
                or item["action"] not in ACCOUNT_ACTIONS | REMOTE_ACTIONS
                or item["state"] not in {"claimed", "confirmed", "uncertain"}
                or not isinstance(item["at"], str)
                or len(item["at"]) > 40
                or not isinstance(item["remote_id"], str)
                or len(item["remote_id"]) > 2048
            ):
                raise ValueError("Registro de operação inválido.")
        return data

    def _write(self, data, expected):
        content = json.dumps(data).encode()
        if len(content) > 524288:
            raise ValueError("Histórico excede limite.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                dir=self.path.parent, prefix=".calendars-", suffix=".tmp", delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            if self.path.is_symlink() or digest(self.journal()) != expected:
                raise ValueError("Histórico mudou; confira operações antes de repetir.")
            temporary.replace(self.path)
            if self.journal() != data:
                raise ValueError("Gravação não confirmada.")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _persist_snapshots(self):
        path = getattr(self, "_snapshot_path", None)
        if path is None:
            return
        payload = {"version": 1, "providers": {}}
        for provider, snapshot in self._snapshots.items():
            session = self._sessions.get(provider)
            payload["providers"][provider] = {
                "label": session["connection"]["label"] if session else snapshot.get("label", provider),
                "public": deepcopy(snapshot["public"]),
                "saved_at": time.time(),
            }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _restore_snapshots(self):
        path = getattr(self, "_snapshot_path", None)
        if path is None or not path.exists() or path.is_symlink():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get("version") != 1:
            return
        providers = raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
        now = time.monotonic()
        for provider, item in providers.items():
            if not isinstance(item, dict) or not isinstance(item.get("public"), dict):
                continue
            self._snapshots[provider] = {
                "expires": now + 300,
                "label": str(item.get("label") or provider)[:120],
                "public": deepcopy(item["public"]),
            }

    def recover(self):
        try:
            data = self.journal()
            expected, changed = digest(data), False
            for item in data["operations"].values():
                if item["state"] == "claimed":
                    item["state"], changed = "uncertain", True
            if changed:
                self._write(data, expected)
                self._receipts.append(
                    (
                        "Calendários: operação interrompida",
                        ExecutionReceipt(
                            EffectState.UNCERTAIN,
                            "Operação interrompida; confira provedor/histórico. Sem reenvio.",
                            {},
                        ),
                    )
                )
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            self._message = "Histórico inválido; arquivo preservado e calendários indisponíveis."

    def publish(self):
        self.capabilities.publish(
            CapabilityStatus(
                "calendar_accounts",
                CapabilityState.READY,
                "Contas Google/Outlook opt-in com cofre do sistema e revisão.",
            )
        )
        for provider in PROVIDERS:
            connected = provider in self._sessions
            self.capabilities.publish(
                CapabilityStatus(
                    provider + "_calendar",
                    CapabilityState.READY if connected else CapabilityState.DISABLED,
                    "Conexão carregada; cada envio exige confirmação."
                    if connected
                    else "Conecte/carregue explicitamente a conta.",
                )
            )

    def _expire(self):
        now = time.monotonic()
        self._drafts = {k: v for k, v in self._drafts.items() if v["expires"] > now}
        kept = {}
        for key, value in self._snapshots.items():
            if value["expires"] > now or key in self._background:
                kept[key] = value
        self._snapshots = kept
        self._catalogs = {k: v for k, v in self._catalogs.items() if v["expires"] > now}
        self._series = {k: v for k, v in self._series.items() if v["expires"] > now}

    def status(self):
        with self._lock:
            self._expire()
            try:
                operations, error = self.journal()["operations"], None
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                operations, error = (
                    {},
                    "Histórico inválido; preserve o arquivo. Calendários não executam.",
                )
            accounts = {}
            for provider in sorted(PROVIDERS):
                session = self._sessions.get(provider)
                connection = session["connection"] if session else None
                snapshot = self._snapshots.get(provider)
                catalog = self._catalogs.get(provider)
                series = self._series.get(provider)
                accounts[provider] = {
                    "connected": session is not None,
                    "label": connection["label"] if connection else "Nenhuma conta carregada",
                    "writable": connection["writable"] if connection else False,
                    "client_id": connection["client_id"] if connection else "",
                    "snapshot": deepcopy(snapshot["public"]) if snapshot else None,
                    "catalog": deepcopy(catalog["public"]) if catalog else None,
                    "series": deepcopy(series["public"]) if series else None,
                    "background": self._background_public(provider),
                }
            return {
                "busy": self._busy,
                "message": self._message,
                "accounts": accounts,
                "operations": [{"id": key, **value} for key, value in operations.items()],
                "configuration_error": error,
                "auth_provider": self._auth["provider"] if self._auth else None,
            }

    def prepare(self, provider, action, parameters):
        with self._lock:
            self._expire()
            if provider not in PROVIDERS or action not in ACCOUNT_ACTIONS | REMOTE_ACTIONS:
                raise ValueError("Provedor/ação inválidos.")
            if self._closed or self._busy or len(self._drafts) >= 2:
                raise ValueError("Aguarde ou descarte a revisão anterior.")
            journal = self.journal()
            if len(journal["operations"]) >= 100 and action != "clear_history":
                raise ValueError(
                    "Limite de 100 operações. Revise/exclua histórico após conferir provedor."
                )
            session = self._sessions.get(provider)
            value = {
                "provider": provider,
                "action": action,
                "journal_hash": digest(journal),
                "session_id": session["id"] if session else None,
            }
            if session:
                value["account"] = session["connection"]["label"]
            if action == "connect":
                client_id, secret = parameters.get("client_id"), parameters.get("client_secret", "")
                if (
                    not isinstance(client_id, str)
                    or not re.fullmatch(r"[A-Za-z0-9_.-]{1,300}", client_id)
                    or not isinstance(secret, str)
                    or len(secret) > 500
                    or type(parameters.get("writable")) is not bool
                    or (provider == "outlook" and secret)
                ):
                    raise ValueError(
                        "Informe Client ID desktop público; secret opcional só no Google."
                    )
                if session:
                    raise ValueError("Desconecte a conta carregada antes de substituí-la.")
                value["config"] = {
                    "provider": provider,
                    "client_id": client_id,
                    "client_secret": secret,
                    "writable": parameters["writable"],
                }
            elif action in REMOTE_ACTIONS:
                if session is None:
                    raise ValueError("Conecte/carregue a conta antes de consultar.")
                value["account"] = session["connection"]["label"]
                if (
                    action not in {"list", "calendars", "sync", "auto_sync"}
                    and not session["connection"]["writable"]
                ):
                    raise ValueError("Conta autorizada somente para leitura.")
                if action == "auto_sync":
                    if parameters.get("calendar") not in (None, "", "primary"):
                        raise ValueError("A sincronização em segundo plano cobre só o principal.")
                    value.update(background_plan(parameters, self._background_wall()))
                if action == "sync":
                    if parameters.get("calendar") not in (None, "", "primary"):
                        raise ValueError("A sincronização incremental cobre só o calendário principal.")
                    value["query"] = query_spec(parameters)
                    state = self._sync.get(provider)
                    incremental = bool(
                        state
                        and state["session_id"] == session["id"]
                        and state["query"] == value["query"]
                        and state["token"]
                    )
                    value["incremental"] = incremental
                    if incremental:
                        value["sync_token"] = state["token"]
                if action == "list":
                    value["query"] = query_spec(parameters)
                    value["calendar"] = self._calendar(provider, parameters.get("calendar"))
                if action == "invite":
                    # Phase 15.4: the one path that e-mails other people. Principal calendar only,
                    # every address listed in the review, and the count typed again to confirm.
                    if parameters.get("calendar") not in (None, "", "primary"):
                        raise ValueError("Convites só pelo calendário principal.")
                    value["attendees"] = invitees(
                        parameters.get("attendees"), session["connection"]["label"]
                    )
                    count = parameters.get("confirm_count")
                    if type(count) is not int or count != len(value["attendees"]):
                        raise ValueError(
                            "Para revisar o envio, digite o número exato de convidados "
                            f"({len(value['attendees'])})."
                        )
                    value["spec"] = event_spec(parameters)
                    value["zone"] = parameters["zone"]
                if action == "create" or (action == "update" and parameters.get("series_id") is None):
                    value["spec"] = event_spec(parameters)
                    value["zone"] = parameters["zone"]
                if action == "create":
                    value["calendar"] = self._calendar(
                        provider, parameters.get("calendar"), for_write=True
                    )
                if action == "respond":
                    answer, notify = parameters.get("response"), parameters.get("notify")
                    if answer not in RESPONSES or type(notify) is not bool:
                        raise ValueError(
                            "Escolha aceitar, recusar ou talvez e se o organizador será avisado."
                        )
                    value["response"], value["notify"] = answer, notify
                if action == "series":
                    snapshot = self._snapshots.get(provider)
                    if not snapshot or snapshot["public"]["snapshot_id"] != parameters.get(
                        "snapshot_id"
                    ):
                        raise ValueError("Consulta expirada; confirme nova consulta.")
                    if snapshot["public"].get("calendar") is not None:
                        raise ValueError(
                            "Evento de calendário não principal: somente consulta nesta versão."
                        )
                    chosen = next(
                        (
                            item
                            for item in snapshot["public"]["events"]
                            if item["id"] == parameters.get("event_id")
                        ),
                        None,
                    )
                    if not chosen or not chosen.get("series_editable") or not chosen.get("series"):
                        raise ValueError("Escolha uma ocorrência de série própria e simples.")
                    value["original"] = deepcopy(chosen)
                    value["master_id"] = chosen["series"]["master_id"]
                    value["snapshot_id"] = parameters["snapshot_id"]
                elif action == "delete" and parameters.get("series_id") is not None:
                    series = self._series.get(provider)
                    if not series or series["public"]["series_id"] != parameters.get("series_id"):
                        raise ValueError("Leitura da série expirada; revise a leitura novamente.")
                    master = series["public"]["master"]
                    if not master.get("master_editable"):
                        raise ValueError("Esta série não pode ser excluída por aqui.")
                    value.update(
                        scope="series",
                        original=deepcopy(master),
                        series_id=parameters["series_id"],
                    )
                elif action == "update" and parameters.get("series_id") is not None:
                    series = self._series.get(provider)
                    if not series or series["public"]["series_id"] != parameters.get("series_id"):
                        raise ValueError("Leitura da série expirada; revise a leitura novamente.")
                    master = series["public"]["master"]
                    if not master.get("master_editable"):
                        raise ValueError("Esta série não pode ser editada por aqui.")
                    spec = {key: master[key] for key in ("start", "end")}
                    for key, limit in (("title", 200), ("body", 2000), ("location", 300)):
                        text = parameters.get(key, "")
                        if (
                            not isinstance(text, str)
                            or len(text) > limit
                            or (key == "title" and not text.strip())
                        ):
                            raise ValueError("Título 1–200, descrição até 2000 e local até 300.")
                        spec[key] = text
                    if all(spec[key] == master[key] for key in ("title", "body", "location")):
                        raise ValueError("Nenhum campo mudou; nada a enviar.")
                    value.update(
                        spec=spec,
                        scope="series",
                        original=deepcopy(master),
                        series_id=parameters["series_id"],
                        zone="UTC",
                    )
                elif action in {"update", "delete", "respond"}:
                    snapshot = self._snapshots.get(provider)
                    if not snapshot or snapshot["public"]["snapshot_id"] != parameters.get(
                        "snapshot_id"
                    ):
                        raise ValueError("Consulta expirada; confirme nova consulta.")
                    cal = snapshot["public"].get("calendar")
                    if cal is not None:
                        if action == "respond":
                            raise ValueError(
                                "Evento de calendário não principal: somente consulta nesta versão."
                            )
                        if cal.get("can_edit") is not True:
                            raise ValueError(
                                "Calendário não principal sem permissão de edição."
                            )
                    original = next(
                        (
                            item
                            for item in snapshot["public"]["events"]
                            if item["id"] == parameters.get("event_id")
                        ),
                        None,
                    )
                    if action == "respond":
                        invited = (original or {}).get("rsvp") or {}
                        if not invited.get("can_respond"):
                            raise ValueError("Este evento não é um convite que você possa responder.")
                        if invited["status"] == value["response"]:
                            raise ValueError("Você já está com essa resposta; nada a enviar.")
                    elif original is None or not (
                        original["editable"]
                        or (
                            cal is None
                            and action in {"update", "delete"}
                            and (
                                original.get("series_editable") is True
                                or original.get("guest_editable") is True
                            )
                        )
                    ):
                        raise ValueError(
                            "Evento somente para consulta: série/convite/reunião/sem ETag."
                        )
                    elif original.get("guest_editable") is True and not original["editable"]:
                        # Phase 16.1: a meeting you organize; the provider e-mails every guest.
                        count = parameters.get("confirm_count")
                        if parameters.get("notify_guests") is not True or type(count) is not int or count != len(original["guests"]):
                            raise ValueError(
                                "Este evento tem convidados e eles serão avisados por e-mail. Para revisar, "
                                f"marque avisar os convidados e digite o número exato deles ({len(original['guests'])})."
                            )
                        value["scope"] = "guests"
                    elif action in {"update", "delete"} and not original["editable"]:
                        value["scope"] = "occurrence"  # one occurrence, never the series itself
                    if cal is not None:
                        value["calendar"] = deepcopy(cal)
                    value["original"], value["snapshot_id"] = (
                        deepcopy(original),
                        parameters["snapshot_id"],
                    )
            elif action == "restore" and session:
                raise ValueError("Conta já carregada nesta sessão.")
            signature, identifier = digest(value), secrets.token_hex(16)
            expires = time.monotonic() + 300
            if "snapshot_id" in value:
                expires = min(expires, self._snapshots[provider]["expires"])
            if "series_id" in value:
                expires = min(expires, self._series[provider]["expires"])
            if action == "create" and value.get("calendar") is not None:
                source = (
                    self._catalogs[provider]
                    if provider == "outlook" or provider in self._catalogs
                    else self._snapshots[provider]
                )
                expires = min(expires, source["expires"])
            self._drafts[identifier] = {"value": value, "hash": signature, "expires": expires}
            public = deepcopy(value)
            if "config" in public:
                public["config"].pop("client_secret")
                public["scopes"] = scopes(provider, value["config"]["writable"])
            public.pop("journal_hash")
            public.pop("session_id")
            public.pop("sync_token", None)  # opaque provider cursor: stays in the core
            return {
                "request_id": identifier,
                "payload_hash": signature,
                "preview": public,
                "expires_in": max(0, int(expires - time.monotonic())),
            }

    def _calendar(self, provider, selected, *, for_write=False):
        """The queried or target calendar: ``None`` is the principal one."""
        if selected in (None, "", "primary"):
            return None
        if not valid_calendar_id(provider, selected):
            raise ValueError("ID de calendário inválido.")
        if provider == "google" and self._catalogs.get("google"):
            listed = next(
                (c for c in self._catalogs["google"]["public"]["calendars"] if c["id"] == selected),
                None,
            )
            if listed is not None:
                if listed["default"]:
                    return None
                if for_write and listed["can_edit"] is not True:
                    raise ValueError("Calendário não principal sem permissão de edição.")
                return {"id": listed["id"], "name": listed["name"], "can_edit": bool(listed["can_edit"])}
        if provider == "google":
            if not for_write:
                return {"id": selected, "name": selected}
            snapshot = self._snapshots.get("google")
            cal = snapshot["public"].get("calendar") if snapshot else None
            if not cal or cal.get("id") != selected or cal.get("can_edit") is not True:
                raise ValueError(
                    "Consulte este calendário do Google antes para confirmar permissão de "
                    "escrita (writer/owner)."
                )
            return {"id": selected, "name": selected, "can_edit": True}
        catalog = self._catalogs.get(provider)
        found = next(
            (c for c in (catalog["public"]["calendars"] if catalog else []) if c["id"] == selected),
            None,
        )
        if found is None:
            raise ValueError("Escolha um calendário da lista confirmada; liste os calendários antes.")
        if found["default"]:
            return None
        if for_write and found["can_edit"] is not True:
            raise ValueError("Calendário não principal sem permissão de edição.")
        return {"id": found["id"], "name": found["name"], "can_edit": bool(found["can_edit"])}

    def _draft(self, parameters):
        self._expire()
        draft = self._drafts.get(parameters.get("request_id"))
        if (
            not draft
            or draft["hash"] != parameters.get("payload_hash")
            or digest(draft["value"]) != draft["hash"]
            or draft["value"]["journal_hash"] != digest(self.journal())
        ):
            raise ValueError("Revisão expirada/alterada; confira histórico e prepare novamente.")
        value = draft["value"]
        session = self._sessions.get(value["provider"])
        if value["session_id"] != (session["id"] if session else None):
            raise ValueError("A conta mudou; revise novamente.")
        return value

    def review_action(self, parameters):
        """The reviewed operation (``create``, ``invite``...), for the autonomy policy."""
        with self._lock:
            return self._draft(parameters)["action"]

    def capability(self, parameters):
        with self._lock:
            value = self._draft(parameters)
            return (
                "calendar_accounts"
                if value["action"] in ACCOUNT_ACTIONS
                else value["provider"] + "_calendar"
            )

    def summary(self, parameters):
        with self._lock:
            value = self._draft(parameters)
            if value["action"] in ACCOUNT_ACTIONS:
                return (
                    f"Calendário {value['provider']}: {value['action']}. "
                    "Conectar autoriza OAuth/identidade e cofre do sistema, não eventos. "
                    "Carregar usa cofre local; esquecer não revoga consentimento no provedor. "
                    "Excluir histórico não desfaz efeitos e remove registros de incertezas."
                )
            if value["action"] == "series":
                return (
                    f"Calendário {value['provider']}: ler o evento-mestre da série da ocorrência "
                    "escolhida (título, texto, local e regra de repetição). Só leitura; o resultado "
                    "fica em memória por cinco minutos."
                )
            if value["action"] == "update" and value.get("scope") == "series":
                return (
                    f"Calendário {value['provider']}: alterar TODA a série recorrente, somente "
                    "título, descrição e local, sobre a versão do mestre lida e revisada. Horários e "
                    "regra de repetição não são alterados; releitura com ETag, verificação posterior "
                    "e recibo incerto sem retry. Ocorrências já alteradas à parte podem manter os "
                    "seus próprios valores, conforme o provedor."
                )
            if value["action"] == "auto_sync":
                return self._background_summary(value)
            if value["action"] == "invite":
                names = ", ".join(value["attendees"])
                return (
                    f"ATENÇÃO — ENVIA CONVITE POR E-MAIL A {len(value['attendees'])} PESSOA(S): "
                    f"{names}. Calendário {value['provider']}: criar o evento revisado no calendário "
                    "principal com esses convidados; o provedor manda o convite a cada um e eles "
                    "veem título, horário, local e descrição. Sem retry; resposta perdida é incerta "
                    "e pode já ter sido enviada."
                )
            if value["action"] == "sync":
                kind = (
                    "só as mudanças desde a última sincronização desta sessão"
                    if value.get("incremental")
                    else "uma leitura completa do período (até 500 eventos), que inicia a "
                    "sincronização incremental"
                )
                return (
                    f"Calendário {value['provider']}: sincronizar o calendário principal, {kind}. "
                    "Só leitura; o token de sincronização e a cópia dos eventos ficam só na memória "
                    "desta sessão. Nada é escrito no provedor nem na agenda local."
                )
            if value.get("scope") == "guests":
                guests = value["original"]["guests"]
                what = "CANCELA A REUNIÃO" if value["action"] == "delete" else "ALTERA A REUNIÃO"
                return (
                    f"ATENÇÃO — {what} E AVISA POR E-MAIL {len(guests)} PESSOA(S): {', '.join(guests)}. "
                    f"Calendário {value['provider']}: "
                    + ("excluir" if value["action"] == "delete" else "alterar título, descrição, local ou horário de")
                    + " um evento que você organiza no calendário principal, sobre a versão lida e revisada. "
                    "A lista de convidados não muda; com ETag, releitura e verificação posterior. Sem retry; "
                    "resposta perdida é incerta e o aviso pode já ter saído."
                )
            if value["action"] == "delete" and value.get("scope") == "series":
                return (
                    f"Calendário {value['provider']}: EXCLUIR A SÉRIE INTEIRA, com todas as "
                    "ocorrências passadas e futuras, sobre a versão do evento-mestre lida e "
                    "revisada. Com ETag, releitura e verificação posterior; sem convidados "
                    "avisados e sem retry."
                )
            if value["action"] == "delete" and value.get("scope") == "occurrence":
                return (
                    f"Calendário {value['provider']}: excluir SOMENTE esta ocorrência de uma série "
                    "recorrente. A série e as outras ocorrências não são tocadas; com ETag da "
                    "ocorrência, releitura e verificação posterior. Sem retry."
                )
            if value["action"] == "update" and value.get("scope") == "occurrence":
                return (
                    f"Calendário {value['provider']}: alterar SOMENTE esta ocorrência de uma série "
                    "recorrente. A série e as outras ocorrências não são tocadas; com ETag da "
                    "ocorrência, releitura e verificação posterior. Sem retry."
                )
            if value["action"] == "respond":
                return (
                    f"Calendário {value['provider']}: responder ao convite como "
                    f"{value['response']} ({'avisando' if value['notify'] else 'sem avisar'} o "
                    "organizador). Só a sua resposta é alterada; com ETag, releitura e verificação "
                    "posterior. Sem retry; resposta perdida é incerta."
                )
            if value["action"] == "calendars":
                return (
                    f"Calendário {value['provider']}: listar os calendários da conta (nomes e IDs, "
                    "até 50). Só leitura; o resultado fica em memória por cinco minutos."
                )
            if value["action"] == "list" and value.get("calendar"):
                return (
                    f"Calendário {value['provider']}: consultar eventos do calendário "
                    f"{value['calendar']['name']!r} (até 50 eventos/31 dias). A consulta é só "
                    "leitura; escrita em calendários não principais só abre para eventos simples "
                    "próprios se o provedor confirmar permissão de edição, sempre com revisão."
                )
            if value["action"] in {"create", "update", "delete"} and value.get("calendar"):
                return (
                    f"Calendário {value['provider']}: {value['action']} no calendário não "
                    f"principal {value['calendar']['name']!r} (ID: {value['calendar']['id']}). "
                    "Autoriza renovação OAuth se necessária e somente esta operação sobre evento "
                    "simples próprio. Inclui releitura prévia/ETag e verificação posterior; "
                    "erro/timeout é incerto e sem retry."
                )
            return (
                f"Calendário {value['provider']}: {value['action']} no calendário principal. "
                "Autorizar renovação OAuth se necessária e somente essa operação. "
                "Consulta até 50 eventos/31 dias; "
                "alteração inclui releitura prévia/ETag e verificação posterior. "
                "Sem convidados, séries, repetição automática ou sincronização com a agenda local."
            )

    def __call__(self, proposal):
        writing = False
        try:
            with self._lock:
                if (
                    self._closed
                    or self._busy
                    or len(self._receipts) >= 20
                    or proposal.action != "apply"
                ):
                    raise ValueError("Calendário indisponível.")
                value = deepcopy(self._draft(proposal.parameters))
                if proposal.capability != self.capability(proposal.parameters):
                    raise ValueError("Capacidade incorreta.")
                self._drafts.pop(proposal.parameters["request_id"])
                if value["action"] == "auto_sync":
                    return self._arm_background(value)  # no network, no journal entry
                data, identifier = self.journal(), secrets.token_hex(16)
                if value["action"] == "clear_history":
                    data["operations"] = {
                        k: v
                        for k, v in data["operations"].items()
                        if v["provider"] != value["provider"]
                    }
                    writing = True
                    self._write(data, value["journal_hash"])
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Histórico desse provedor excluído; efeitos externos não foram desfeitos.",
                        {"state_verified": True},
                    )
                data["operations"][identifier] = {
                    "provider": value["provider"],
                    "action": value["action"],
                    "state": "claimed",
                    "at": datetime.now(timezone.utc).isoformat(),
                    "remote_id": identifier
                    if value["action"] in {"create", "invite"}
                    else value.get("original", {}).get("id", ""),
                }
                writing = True
                self._write(data, value["journal_hash"])
                value["operation_id"] = identifier
                value["claim_hash"] = digest(data["operations"][identifier])
                self._busy, self._cancel = True, Event()
                self._message = "Operação autorizada em andamento; aguarde recibo final."
                self._thread = Thread(
                    target=self._work,
                    args=(value, self._cancel),
                    daemon=True,
                    name="jarvis-calendar",
                )
                try:
                    self._thread.start()
                except Exception:
                    self._busy = False
                    raise
                return ExecutionReceipt(
                    EffectState.DISPATCHED,
                    "Operação de calendário iniciada; ainda não confirmada.",
                    {},
                )
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
            return ExecutionReceipt(
                EffectState.UNCERTAIN if writing else EffectState.FAILED,
                "Operação não iniciada/confirmada; confira histórico antes de repetir.",
                {} if writing else {"execution_skipped": True},
            )

    def _work(self, value, cancel):
        provider, action = value["provider"], value["action"]
        result, connection = {}, None
        stage = "reserva local"
        try:
            if isinstance(self.vault, CalendarVaultProcess):
                self.vault.cancel = cancel
            if cancel.is_set() or self._closed:
                raise ValueError("Cancelado.")
            if digest(self.journal()["operations"][value["operation_id"]]) != value["claim_hash"]:
                raise ValueError("Reserva alterada.")
            if action == "connect":
                stage = "cofre do sistema"
                # Probe secure vault before starting OAuth, not at application startup.
                if isinstance(self.vault, CalendarVaultProcess):
                    self.vault.probe(provider)
                callback = self.oauth_factory(provider, value["config"])
                stage = "login OAuth no navegador"
                with self._lock:
                    self._auth = {"provider": provider, "url": callback.url}
                code = callback.wait(cancel)
                with self._lock:
                    self._auth = None
                result = self.worker(
                    {
                        "kind": "exchange",
                        "provider": provider,
                        "connection": value["config"],
                        "code": code,
                        "verifier": callback.verifier,
                        "redirect_uri": callback.redirect_uri,
                    },
                    cancel,
                )
                connection = validate_connection(result["connection"], provider)
                if cancel.is_set() or self._closed:
                    raise ValueError("Cancelado.")
                self.vault.save(provider, connection)
            elif action == "restore":
                stage = "carregamento do cofre do sistema"
                connection = self.vault.load(provider)
            elif action == "disconnect":
                stage = "remoção da conexão no cofre"
                with self._lock:
                    self._sessions.pop(provider, None)
                    self._snapshots.pop(provider, None)
                    self._catalogs.pop(provider, None)
                    self._series.pop(provider, None)
                    self._sync.pop(provider, None)
                    self._background.pop(provider, None)
                    self.publish()
                self.vault.forget(provider)
            else:
                stage = "envio/releitura do calendário externo"
                with self._lock:
                    connection = deepcopy(self._sessions[provider]["connection"])
                result = self.worker(
                    {"kind": "operation", **value, "connection": connection}, cancel
                )
                updated = validate_connection(result["connection"], provider)
                if (
                    updated["subject"] != connection["subject"]
                    or updated["writable"] != connection["writable"]
                ):
                    raise ValueError("Conta/permissão mudou.")
                if updated != connection:
                    self.vault.save(provider, updated)
                connection = updated
            with self._lock:
                if cancel.is_set() or self._closed:
                    raise ValueError("Cancelado; envio pode ter ocorrido.")
                if connection:
                    validate_connection(connection, provider)
                    session_id = self._sessions.get(provider, {}).get("id", secrets.token_hex(16))
                    self._sessions[provider] = {"id": session_id, "connection": connection}
                if action == "series":
                    master = result.get("master")
                    if (
                        not isinstance(master, dict)
                        or master.get("master_editable") is not True
                        or master.get("id") != value["master_id"]
                    ):
                        raise ValueError("Série inválida.")
                    self._series[provider] = {
                        "expires": time.monotonic() + 300,
                        "public": {
                            "series_id": secrets.token_hex(16),
                            "occurrence_id": value["original"]["id"],
                            "master": deepcopy(master),
                        },
                    }
                if action == "sync":
                    self._apply_sync(provider, value, result)
                if action == "calendars":
                    found = result.get("calendars")
                    if not isinstance(found, list) or len(found) > 50:
                        raise ValueError("Lista de calendários inválida.")
                    self._catalogs[provider] = {
                        "expires": time.monotonic() + 300,
                        "public": {
                            "catalog_id": secrets.token_hex(16),
                            "calendars": deepcopy(found),
                            "partial": result.get("partial") is True,
                        },
                    }
                if action == "list":
                    if not isinstance(result.get("events"), list) or len(result["events"]) > 50:
                        raise ValueError("Consulta inválida.")
                    cal = deepcopy(value.get("calendar"))
                    if cal is not None:
                        cal["can_edit"] = result.get("can_edit") is True
                    self._snapshots[provider] = {
                        "expires": time.monotonic() + 300,
                        "public": {
                            "snapshot_id": secrets.token_hex(16),
                            "events": deepcopy(result["events"]),
                            "query": value["query"],
                            "calendar": cal,
                            "partial": result.get("partial") is True,
                        },
                    }
                    self._persist_snapshots()
                elif action in {"create", "invite", "update", "delete", "respond", "disconnect"}:
                    self._snapshots.pop(provider, None)
                    self._sync.pop(provider, None)  # our own write: resync from scratch
                    if action in {"update", "delete"} and value.get("scope") == "series":
                        self._series.pop(provider, None)
                if (
                    action in {"create", "invite", "update", "delete", "respond"}
                    and result.get("verified") is not True
                ):
                    raise ValueError("Efeito externo não verificado.")
                data = self.journal()
                expected = digest(data)
                operation = data["operations"][value["operation_id"]]
                if operation["state"] != "claimed" or digest(operation) != value["claim_hash"]:
                    raise ValueError("Reserva alterada.")
                operation["state"] = "confirmed"
                if "remote_id" in result:
                    operation["remote_id"] = result["remote_id"]
                self._write(data, expected)
                self._message = (
                    self._sync_message
                    if action == "sync" and self._sync_message
                    else "Calendário: operação verificada; sem sincronização automática."
                )
                self._receipts.append(
                    (
                        "Calendário externo: operação concluída",
                        ExecutionReceipt(
                            EffectState.CONFIRMED, self._message, {"state_verified": True}
                        ),
                    )
                )
        except Exception:
            with self._lock:
                if action in {"create", "invite", "update", "delete", "respond", "disconnect"}:
                    self._snapshots.pop(provider, None)
                    self._sync.pop(provider, None)
                    if action in {"update", "delete"} and value.get("scope") == "series":
                        self._series.pop(provider, None)
                try:
                    data = self.journal()
                    expected = digest(data)
                    data["operations"][value["operation_id"]]["state"] = "uncertain"
                    self._write(data, expected)
                except (OSError, ValueError, TypeError, KeyError, RecursionError):
                    pass
                self._message = (
                    f"Resultado não confirmado na etapa: {stage}. "
                    "Confira conta, provedor, cofre e histórico antes de repetir. Sem reenvio."
                )
                self._receipts.append(
                    (
                        "Calendário externo: operação não confirmada",
                        ExecutionReceipt(EffectState.UNCERTAIN, self._message, {}),
                    )
                )
        finally:
            with self._lock:
                self._busy, self._auth = False, None
                self.publish()

    def auth_url(self, provider):
        with self._lock:
            if (
                not self._auth
                or self._auth["provider"] != provider
                or self._closed
                or self._cancel.is_set()
            ):
                raise ValueError(
                    "Login ausente/expirado. Revise uma conexão antes de abrir o navegador."
                )
            return {"url": self._auth["url"]}

    def discard(self):
        with self._lock:
            self._cancel.set()
            self._drafts.clear()
            self._snapshots.clear()
            self._catalogs.clear()
            self._series.clear()
            self._sync.clear()
            self._background.clear()
            self._auth = None

    def reset(self):
        self.discard()
        with self._lock:
            self._sessions.clear()
            self.publish()
            self.recover()

    def drain_audit(self, callback):
        with self._lock:
            self._expire()
            while self._receipts:
                callback(*self._receipts[0])
                self._receipts.popleft()

    def _apply_sync(self, provider, value, result):
        """Called with the lock held: update the RAM mirror and the five-minute snapshot."""
        self._sync_message = None
        if result.get("expired") is True:
            self._sync.pop(provider, None)
            self._snapshots.pop(provider, None)
            self._sync_message = (
                "Calendário: a sincronização expirou no provedor; a próxima será completa. "
                "Nada foi alterado."
            )
            return
        changes = result.get("changes")
        if not isinstance(changes, list) or len(changes) > calendar_sync.MAX_ITEMS:
            raise ValueError("Sincronização inválida.")
        state = self._sync.get(provider)
        session_id = self._sessions[provider]["id"]
        if not value.get("incremental") or not state or state["session_id"] != session_id:
            state = {"session_id": session_id, "query": value["query"], "token": None, "events": {}}
        before = dict(state["events"])
        counts = calendar_sync.apply(state["events"], changes, value["query"])
        if value.get("incremental"):
            # Phase 16.2: what an incremental sync changed, as rule inputs only (RAM, untrusted).
            changed = []
            for identifier in sorted(set(before) | set(state["events"])):
                old, new = before.get(identifier), state["events"].get(identifier)
                if old != new:
                    item = new or old
                    kind = "novo" if old is None else "removido" if new is None else "alterado"
                    changed.append({"id": identifier, "title": str(item.get("title", ""))[:200], "change": kind})
            self._changes[provider] = changed[:20]
        token = result.get("sync_token")
        state["token"] = token if calendar_sync.valid_token(token) else None
        if result.get("partial") or state["token"] is None:
            self._sync.pop(provider, None)  # incomplete: the next sync starts over
        else:
            self._sync[provider] = state
        events, more = calendar_sync.window(state["events"])
        self._snapshots[provider] = {
            "expires": time.monotonic() + 300,
            "public": {
                "snapshot_id": secrets.token_hex(16),
                "events": deepcopy(events),
                "query": value["query"],
                "calendar": None,
                "partial": bool(result.get("partial")) or more,
                "sync": {
                    "incremental": bool(value.get("incremental")),
                    **counts,
                    "total": len(state["events"]),
                    "resumable": provider in self._sync,
                },
            },
        }
        kind = "incremental" if value.get("incremental") else "completa"
        self._sync_message = (
            f"Calendário: sincronização {kind} verificada; {counts['added']} novo(s), "
            f"{counts['updated']} alterado(s), {counts['removed']} removido(s). "
            "Nada foi escrito no provedor."
        )
        self._persist_snapshots()

    def rule_items(self):
        """Phase 16.2: events the last incremental sync changed, as rule inputs only."""
        with self._lock:
            return [
                {
                    "id": f"calendar:{provider}:{item['id']}"[:120],
                    "kind": "calendar_change",
                    "title": f"Calendário: evento {item['change']}",
                    "body": item["title"],
                }
                for provider, items in self._changes.items()
                if provider in self._sessions
                for item in items
            ]

    def briefing_sources(self):
        """Última consulta confirmada; o instantâneo persistido vale para o briefing após reinício."""
        with self._lock:
            self._expire()
            sources = {}
            for provider, snapshot in self._snapshots.items():
                session = self._sessions.get(provider)
                label = (
                    session["connection"]["label"]
                    if session
                    else str(snapshot.get("label") or provider)
                )
                sources[provider] = {
                    "account": label,
                    "snapshot": deepcopy(snapshot["public"]),
                }
            return sources

    def reconcile(self, provider, snapshot_id, local_items, *, clock=time.time):
        with self._lock:
            self._expire()
            if provider not in PROVIDERS:
                raise ValueError("Provedor inválido.")
            session = self._sessions.get(provider)
            snapshot = self._snapshots.get(provider)
            if (
                not session
                or not snapshot
                or not isinstance(snapshot_id, str)
                or snapshot["public"]["snapshot_id"] != snapshot_id
            ):
                raise ValueError(
                    "Consulta expirada; confirme nova consulta antes de reconciliar."
                )
            if not isinstance(local_items, list):
                raise ValueError("Agenda local inválida.")
            public = snapshot["public"]
            report = reconcile_events(
                public["events"],
                local_items,
                public["query"],
                now=clock(),
                writable=session["connection"]["writable"],
                calendar=public.get("calendar"),
            )
            return {
                **report,
                "provider": provider,
                "snapshot_id": snapshot_id,
                "partial": public["partial"],
                "read_only": True,
            }

    def close(self):
        self._closed = True
        self.discard()
        if self._thread:
            self._thread.join(timeout=2)
        with self._lock:
            self._sessions.clear()
            self.publish()
