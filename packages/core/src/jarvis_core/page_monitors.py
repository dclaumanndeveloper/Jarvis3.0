"""Manual page comparisons. External reads never silently replace a baseline."""

import difflib
import json
import re
import secrets
import textwrap
import time
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
from tempfile import NamedTemporaryFile
from threading import Event, RLock, Thread
from urllib.parse import urlsplit

from .capabilities import CapabilityState, CapabilityStatus
from .page_monitor_schedules import PageMonitorSchedules
from .receipts import EffectState, ExecutionReceipt
from .web_fetch import TEXT_EXTRACTION_VERSION, public_url
from .web_research import digest, run_worker

MAX_FILE = 1024 * 1024


def timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Data de leitura inválida.")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Data exige fuso.")
    return value


def snapshot_hash(snapshot):
    return digest(
        {key: snapshot[key] for key in ("title", "text", "truncated", "extractor_version")}
    )


def validate_snapshot(value):
    if not isinstance(value, dict) or set(value) != {
        "title",
        "text",
        "truncated",
        "extractor_version",
        "checked_at",
        "sha256",
    }:
        raise ValueError("Referência inválida.")
    if (
        not isinstance(value["title"], str)
        or len(value["title"]) > 300
        or not isinstance(value["text"], str)
        or not 1 <= len(value["text"]) <= 12000
        or type(value["truncated"]) is not bool
        or type(value["extractor_version"]) is not int
        or not 1 <= value["extractor_version"] <= 1000
        or value["sha256"] != snapshot_hash(value)
    ):
        raise ValueError("Conteúdo/hash de referência inválido.")
    timestamp(value["checked_at"])
    return value


def snapshot_from_result(result, url):
    if (
        not isinstance(result, dict)
        or result.get("kind") != "read"
        or not isinstance(result.get("sources"), list)
        or len(result["sources"]) != 1
    ):
        raise ValueError("Worker não retornou uma página textual.")
    source = result["sources"][0]
    if not isinstance(source, dict) or source.get("url") != url:
        raise ValueError("O destino retornado não é o revisado.")
    value = {
        "title": source.get("title"),
        "text": source.get("text"),
        "truncated": source.get("truncated"),
        "extractor_version": TEXT_EXTRACTION_VERSION,
        "checked_at": source.get("retrieved_at"),
    }
    value["sha256"] = snapshot_hash(value)
    return validate_snapshot(value)


def comparison(before, after):
    if before is None:
        return {"kind": "first", "diff": "", "diff_truncated": False}
    kind = "same" if before["sha256"] == after["sha256"] else "changed"
    if before["extractor_version"] != after["extractor_version"]:
        kind = "extractor_changed"
    # Bounded lines, not a quadratic word diff over thousands of repeated tokens.
    old = textwrap.wrap(before["text"], width=100, break_long_words=True)
    new = textwrap.wrap(after["text"], width=100, break_long_words=True)
    diff = "\n".join(
        difflib.unified_diff(
            old, new, fromfile="Referência", tofile="Leitura atual", lineterm="", n=2
        )
    )
    return {"kind": kind, "diff": diff[:16000], "diff_truncated": len(diff) > 16000}


class PageMonitors:
    def __init__(self, workspace, capabilities, research, *, worker=run_worker, clock=time.time):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve usar caminho absoluto.")
        self.path, self.project_id = workspace / "page-monitors.json", workspace.name
        self.capabilities, self.research, self.worker = capabilities, research, worker
        self._lock, self._cancel, self._drafts, self._receipts = RLock(), Event(), {}, deque()
        self._busy, self._closed, self._thread, self._candidate = False, False, None, None
        self._state = {
            "state": "idle",
            "message": "Nenhuma leitura nesta sessão. Programações exigem autorização limitada.",
        }
        self.schedules = PageMonitorSchedules(self, clock)
        self.publish()

    def read(self):
        if self.path.is_symlink():
            raise ValueError("Arquivo de monitoramento inválido; original preservado.")
        if not self.path.exists():
            return {"version": 1, "monitors": {}}
        with self.path.open("rb") as stream:
            content = stream.read(MAX_FILE + 1)
        if len(content) > MAX_FILE:
            raise ValueError("Monitoramento excede 1 MiB.")
        data = json.loads(content)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "monitors"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or not isinstance(data["monitors"], dict)
            or len(data["monitors"]) > 10
        ):
            raise ValueError("Formato de monitoramento incompatível.")
        urls = set()
        for identifier, item in data["monitors"].items():
            if (
                not isinstance(identifier, str)
                or not re.fullmatch(r"[0-9a-f]{32}", identifier)
                or not isinstance(item, dict)
                or set(item)
                != {"id", "title", "url", "enabled", "revision", "created_at", "baseline"}
            ):
                raise ValueError("Monitor inválido.")
            if (
                item["id"] != identifier
                or not isinstance(item["title"], str)
                or not item["title"].strip()
                or len(item["title"]) > 100
                or item["url"] != public_url(item["url"])
                or item["url"] in urls
                or type(item["enabled"]) is not bool
                or type(item["revision"]) is not int
                or not 1 <= item["revision"] <= 1000000000
            ):
                raise ValueError("Monitor duplicado, endereço ou revisão inválida.")
            timestamp(item["created_at"])
            if item["baseline"] is not None:
                validate_snapshot(item["baseline"])
            urls.add(item["url"])
        return data

    def publish(self):
        try:
            self.read()
            state, message = (
                CapabilityState.READY,
                "Comparação de páginas; leitura manual ou programação limitada autorizada. "
                "Referência exige confirmação separada.",
            )
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            state, message = (
                CapabilityState.DEGRADED,
                "Monitoramento corrompido/indisponível; arquivo preservado.",
            )
        self.capabilities.publish(CapabilityStatus("page_monitors", state, message))

    def _expire(self):
        self._drafts = {
            key: item for key, item in self._drafts.items() if item["expires"] > time.monotonic()
        }
        if self._candidate and self._candidate["expires"] <= time.monotonic():
            self._candidate = None

    def status(self):
        with self._lock:
            self._expire()
            try:
                data, error = self.read(), None
                monitors = []
                for item in data["monitors"].values():
                    baseline = item["baseline"]
                    monitors.append(
                        {
                            **item,
                            "baseline": None
                            if baseline is None
                            else {
                                key: baseline[key]
                                for key in (
                                    "title",
                                    "truncated",
                                    "checked_at",
                                    "extractor_version",
                                    "sha256",
                                )
                            },
                        }
                    )
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                monitors, error = [], "Arquivo de monitoramento inválido; original preservado."
                self.publish()
            candidate = None
            if self._candidate:
                candidate = {
                    **deepcopy(self._candidate["value"]),
                    "candidate_id": self._candidate["id"],
                    "candidate_hash": self._candidate["hash"],
                    "expires_in": max(0, int(self._candidate["expires"] - time.monotonic())),
                }
            return {
                **self._state,
                "busy": self._busy,
                "monitors": monitors,
                "configuration_error": error,
                "candidate": candidate,
                "schedules": self.schedules.snapshot(),
            }

    @staticmethod
    def _record(data, identifier):
        if not isinstance(identifier, str) or identifier not in data["monitors"]:
            raise ValueError("Monitor não encontrado.")
        return data["monitors"][identifier]

    def reference(self, identifier):
        with self._lock:
            item = self._record(self.read(), identifier)
            return deepcopy(item)

    def _current_candidate(self, parameters, data):
        self._expire()
        item = self._candidate
        if (
            not item
            or item["id"] != parameters.get("candidate_id")
            or item["hash"] != parameters.get("candidate_hash")
            or digest(item["value"]) != item["hash"]
            or item["value"]["state_hash"] != digest(data)
        ):
            raise ValueError("Leitura expirada, alterada ou descartada. Verifique novamente.")
        return item["value"]

    def prepare(self, action, parameters):
        with self._lock:
            self._expire()
            if self._closed or self._busy or len(self._drafts) >= 2:
                raise ValueError("Aguarde ou descarte as revisões anteriores.")
            data = self.read()
            value = {"action": action, "state_hash": digest(data)}
            if action == "clear_alerts":
                value["schedule_hash"] = digest(self.schedules.read())
            elif action == "create":
                title, url = parameters.get("title"), public_url(parameters.get("url"))
                if (
                    not isinstance(title, str)
                    or not title.strip()
                    or len(title) > 100
                    or len(data["monitors"]) >= 10
                ):
                    raise ValueError("Título de 1 a 100 caracteres; até dez monitores.")
                if any(item["url"] == url for item in data["monitors"].values()):
                    raise ValueError("URL já cadastrada. Use ou retome o monitor existente.")
                value["title"], value["url"] = title.strip(), url
            elif action in {"check", "pause", "resume", "delete", "schedule", "unschedule"}:
                item = self._record(data, parameters.get("monitor_id"))
                value["monitor"] = deepcopy(item)
                if action in {"schedule", "unschedule"}:
                    value.update(self.schedules.prepare(action, parameters, item))
                elif action == "check":
                    if not item["enabled"] or not self.research.settings()["enabled"]:
                        raise ValueError(
                            "Retome o monitor e habilite a pesquisa externa antes de verificar."
                        )
                    value["research_hash"] = digest(self.research.settings())
                elif (
                    action == "pause"
                    and not item["enabled"]
                    or action == "resume"
                    and item["enabled"]
                ):
                    raise ValueError("O estado já é o solicitado.")
            elif action == "adopt":
                candidate = self._current_candidate(parameters, data)
                value["candidate_id"], value["candidate_hash"] = (
                    self._candidate["id"],
                    self._candidate["hash"],
                )
                value["monitor"] = deepcopy(self._record(data, candidate["monitor_id"]))
                value["snapshot"] = deepcopy(candidate["current"])
            else:
                raise ValueError("Ação de monitoramento inválida.")
            identifier, signature = secrets.token_hex(16), digest(value)
            expires = time.monotonic() + 300
            if action == "adopt":
                expires = min(expires, self._candidate["expires"])
            self._drafts[identifier] = {
                "value": value,
                "hash": signature,
                "expires": expires,
            }
            return {
                "request_id": identifier,
                "payload_hash": signature,
                "preview": deepcopy(value),
                "expires_in": max(0, int(expires - time.monotonic())),
            }

    def _draft(self, parameters, data):
        self._expire()
        item = self._drafts.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != digest(item["value"])
            or item["value"]["state_hash"] != digest(data)
        ):
            raise ValueError("Monitor/referência mudou ou aprovação expirou. Revise novamente.")
        value = item["value"]
        if value["action"] in {"check", "schedule"} and (
            value["research_hash"] != digest(self.research.settings())
            or not self.research.settings()["enabled"]
        ):
            raise ValueError("Preferências de pesquisa mudaram.")
        if value["action"] == "adopt":
            self._current_candidate(value, data)
        if value["action"] in {"schedule", "unschedule", "clear_alerts"}:
            self.schedules.validate(value)
        return value

    def summary(self, parameters):
        with self._lock:
            value = self._draft(parameters, self.read())
            action = value["action"]
            if action == "clear_alerts":
                return (
                    "Excluir alertas de páginas deste projeto/caixa/backup futuro; sem desfazer. "
                    "Referências e programações preservadas. Nenhuma leitura externa."
                )
            if action == "schedule":
                return (
                    f"Autorizar até {value['count']} leituras HTTPS de "
                    f"{urlsplit(value['monitor']['url']).hostname}, "
                    f"intervalo {value['interval']} minutos, "
                    "primeira após um intervalo, somente com projeto aberto nesta sessão. "
                    "Destino pode registrar IP/URL. Persistir alertas na caixa local, "
                    "sem texto remoto "
                    "nem atualizar referência. Erro, cancelamento, atraso >60s ou reinício "
                    "interrompem a sequência; nova autorização necessária. "
                    "Sem repetição automática."
                )
            if action == "unschedule":
                return (
                    "Parar a programação revisada, sem apagar referência ou alertas registrados. "
                    "Nenhuma leitura externa."
                )
            if action == "check":
                return (
                    f"Autorizar uma leitura HTTPS de {urlsplit(value['monitor']['url']).hostname} "
                    "para comparar texto extraído. Destino pode registrar IP/URL. "
                    "Não alterar a referência automaticamente."
                )
            if action == "adopt":
                return (
                    "Salvar como referência o texto externo revisado e seus metadados no "
                    "projeto/ZIP, substituindo a anterior. Sem desfazer automático; "
                    "considere um backup. Nenhum acesso externo."
                )
            return (
                f"Monitoramento: {action}. Alterar somente o cadastro revisado; "
                "nenhuma leitura externa ou tarefa automática. Excluir remove cadastro "
                "e referência local, sem desfazer automático."
            )

    def _write(self, data, expected_hash):
        if self.path.is_symlink():
            raise ValueError("Arquivo inválido.")
        content = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if len(content) > MAX_FILE:
            raise ValueError("Monitoramento excede 1 MiB.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                dir=self.path.parent, prefix=".page-monitors-", suffix=".tmp", delete=False
            ) as stream:
                from pathlib import Path

                temporary = Path(stream.name)
                stream.write(content)
            if self.path.is_symlink() or digest(self.read()) != expected_hash:
                raise ValueError("Arquivo mudou durante a gravação; original preservado.")
            temporary.replace(self.path)
            if self.read() != data:
                raise ValueError("Gravação não confirmada.")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def __call__(self, proposal):
        writing = False
        try:
            with self._lock:
                if (
                    proposal.capability != "page_monitors"
                    or proposal.action != "apply"
                    or self._closed
                    or self._busy
                    or len(self._receipts) >= 20
                ):
                    raise ValueError("Monitoramento indisponível.")
                data = self.read()
                value = self._draft(proposal.parameters, data)
                self._drafts.pop(proposal.parameters["request_id"])
                action = value["action"]
                if action in {"schedule", "unschedule", "clear_alerts"}:
                    writing = True
                    self.schedules.apply(value)
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Programação limitada autorizada nesta sessão."
                        if action == "schedule"
                        else "Alertas de páginas excluídos; referência preservada."
                        if action == "clear_alerts"
                        else "Programação parada; alertas e referência preservados.",
                        {"state_verified": True},
                    )
                if action == "check":
                    self._busy, self._cancel, self._candidate = True, Event(), None
                    self._state = {
                        "state": "running",
                        "message": (
                            "Leitura autorizada em andamento; a referência não será substituída."
                        ),
                    }
                    self._thread = Thread(
                        target=self._work,
                        args=(value, self._cancel),
                        daemon=True,
                        name="jarvis-page-monitor",
                    )
                    try:
                        self._thread.start()
                    except Exception:
                        self._busy, self._thread = False, None
                        self._state = {
                            "state": "failed",
                            "message": "Worker não iniciado; nenhum envio realizado.",
                        }
                        raise
                    return ExecutionReceipt(
                        EffectState.DISPATCHED,
                        "Verificação iniciada; aguarde resultado e recibo final.",
                        {},
                    )
                if action == "create":
                    identifier = secrets.token_hex(16)
                    data["monitors"][identifier] = {
                        "id": identifier,
                        "title": value["title"],
                        "url": value["url"],
                        "revision": 1,
                        "enabled": True,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "baseline": None,
                    }
                else:
                    item = self._record(data, value["monitor"]["id"])
                    writing = True
                    self.schedules.invalidate(item["id"])
                    if action == "delete":
                        del data["monitors"][item["id"]]
                    else:
                        item["revision"] += 1
                        if action == "adopt":
                            item["baseline"] = value["snapshot"]
                        else:
                            item["enabled"] = action == "resume"
                writing = True
                self._write(data, value["state_hash"])
                self._candidate = None
                self._state = {
                    "state": "idle",
                    "message": "Cadastro/referência atualizado. Nenhuma verificação automática.",
                }
                self.publish()
                return ExecutionReceipt(
                    EffectState.CONFIRMED,
                    "Cadastro/referência de monitoramento salvo no projeto.",
                    {"state_verified": True},
                )
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
            with self._lock:
                if not self._busy:
                    self._state = {
                        "state": "uncertain" if writing else "failed",
                        "message": (
                            "Gravação não confirmada; confira dados e auditoria antes de repetir."
                            if writing
                            else "Revisão recusada; nenhuma execução iniciada."
                        ),
                    }
            return ExecutionReceipt(
                EffectState.UNCERTAIN if writing else EffectState.FAILED,
                "Gravação não confirmada; confira referência/backup antes de repetir."
                if writing
                else "Revisão inválida, alterada, expirada ou monitoramento indisponível.",
                {} if writing else {"execution_skipped": True},
            )

    def _work(self, value, cancel):
        output, attempted = None, False
        try:
            if (
                cancel.is_set()
                or digest(self.read()) != value["state_hash"]
                or digest(self.research.settings()) != value["research_hash"]
            ):
                raise ValueError("Configuração mudou.")
            attempted = True
            output = self.worker(
                {"kind": "read", "value": value["monitor"]["url"], "endpoint": ""}, cancel
            )
            if (
                cancel.is_set()
                or self._closed
                or not isinstance(output, dict)
                or "result" not in output
            ):
                raise InterruptedError()
            snapshot = snapshot_from_result(output["result"], value["monitor"]["url"])
            candidate = {
                "monitor_id": value["monitor"]["id"],
                "monitor_title": value["monitor"]["title"],
                "url": value["monitor"]["url"],
                "state_hash": value["state_hash"],
                "baseline": value["monitor"]["baseline"],
                "current": snapshot,
                "comparison": comparison(value["monitor"]["baseline"], snapshot),
            }
            with self._lock:
                if (
                    cancel.is_set()
                    or self._closed
                    or digest(self.read()) != value["state_hash"]
                    or digest(self.research.settings()) != value["research_hash"]
                ):
                    raise ValueError("Configuração mudou.")
                self._candidate = {
                    "id": secrets.token_hex(16),
                    "value": candidate,
                    "hash": digest(candidate),
                    "expires": time.monotonic() + 300,
                }
                if "schedule_id" in value:
                    self.schedules.finish(value, candidate)
                self._state = {
                    "state": "ready",
                    "message": (
                        "Leitura comparada. Confira texto/metadados; referência antiga "
                        "preservada até outra confirmação."
                    ),
                }
                self._receipts.append(
                    (
                        "Monitoramento programado: leitura comparada"
                        if "schedule_id" in value
                        else "Monitoramento manual: leitura comparada",
                        ExecutionReceipt(
                            EffectState.CONFIRMED,
                            "Texto comparado; nenhuma referência alterada automaticamente.",
                            {"state_verified": True},
                        ),
                    )
                )
        except Exception:
            sent = attempted and (not isinstance(output, dict) or output.get("sent") is not False)
            message = (
                "Verificação interrompida/indisponível; destino pode ter recebido o envio. "
                "Não repetir automaticamente."
                if sent
                else "Verificação não enviada ao destino."
            )
            if isinstance(output, dict) and isinstance(output.get("error"), str):
                message += " " + output["error"][:300]
            with self._lock:
                if "schedule_id" in value:
                    self.schedules.finish(value)
                self._candidate = None
                self._state = {
                    "state": "cancelled" if cancel.is_set() else "failed",
                    "message": message,
                }
                self._receipts.append(
                    (
                        "Monitoramento programado: trabalho encerrado"
                        if "schedule_id" in value
                        else "Monitoramento manual: trabalho encerrado",
                        ExecutionReceipt(
                            EffectState.UNCERTAIN if sent else EffectState.FAILED,
                            message,
                            {} if sent else {"execution_skipped": True},
                        ),
                    )
                )
        finally:
            with self._lock:
                self._busy = False

    def discard(self):
        with self._lock:
            self._cancel.set()
            self._drafts.clear()
            self._candidate = None
            self._state = {
                "state": "cancelling" if self._busy else "idle",
                "message": (
                    "Revisões/leituras em RAM descartadas; cadastros e referências "
                    "salvas preservados."
                ),
            }

    def drain_audit(self, callback):
        with self._lock:
            self._expire()
            while self._receipts:
                callback(*self._receipts[0])
                self._receipts.popleft()

    def close(self):
        self._closed = True
        self.discard()
        if self._thread:
            self._thread.join(timeout=2)
