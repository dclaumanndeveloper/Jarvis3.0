"""Agenda local revisada: datas civis, consentimento e entrega sem repetição."""

import hashlib
import json
import math
import re
import secrets
import time
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def wall_stamp(value, zone, fold=0):
    if not isinstance(zone, str) or not re.fullmatch(r"[A-Za-z0-9_+/-]{1,100}", zone):
        raise ValueError("Informe um fuso IANA válido.")
    if type(fold) is not int or fold not in (0, 1):
        raise ValueError("Escolha primeira ou segunda ocorrência do horário ambíguo.")
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?", value
    ):
        raise ValueError("Use data/hora local AAAA-MM-DDTHH:MM[:SS], sem offset.")
    try:
        local = datetime.fromisoformat(value)
        aware = local.replace(tzinfo=ZoneInfo(zone), fold=fold)
        stamp = aware.timestamp()
        if datetime.fromtimestamp(stamp, aware.tzinfo).replace(tzinfo=None) != local:
            raise ValueError("Horário inexistente no fuso escolhido (mudança de horário de verão).")
        return stamp
    except (ZoneInfoNotFoundError, OverflowError, OSError) as exc:
        raise ValueError("Fuso/data indisponível. Confira tzdata e a data informada.") from exc


def validate_spec(value):
    if not isinstance(value, dict) or set(value) != {
        "message",
        "local",
        "zone",
        "fold",
        "weekdays",
    }:
        raise ValueError("Configuração de compromisso inválida.")
    message, days = value["message"], value["weekdays"]
    if not isinstance(message, str) or not message.strip() or len(message) > 200:
        raise ValueError("Mensagem de 1 a 200 caracteres.")
    if (
        not isinstance(days, list)
        or len(days) > 7
        or any(type(d) is not int or d not in range(7) for d in days)
        or len(set(days)) != len(days)
    ):
        raise ValueError("Dias da semana inválidos (segunda=0 a domingo=6).")
    stamp = wall_stamp(value["local"], value["zone"], value["fold"])
    if days and datetime.fromtimestamp(stamp, ZoneInfo(value["zone"])).weekday() not in days:
        raise ValueError("A data inicial deve corresponder a um dos dias selecionados.")
    return {**value, "message": message.strip(), "weekdays": sorted(days)}, stamp


def next_occurrence(spec, after):
    zone = ZoneInfo(spec["zone"])
    base = datetime.fromtimestamp(after, zone).date()
    clock = datetime.fromisoformat(spec["local"]).time()
    for offset in range(9):
        day = base + timedelta(days=offset)
        if day.weekday() not in spec["weekdays"]:
            continue
        try:
            stamp = wall_stamp(datetime.combine(day, clock).isoformat(), spec["zone"], spec["fold"])
        except ValueError:
            continue  # A recurring civil time may fall in a DST gap.
        if stamp > after:
            return stamp
    raise ValueError("Não foi possível calcular a próxima ocorrência.")


class LocalAgenda:
    ACTIONS = {"create", "cancel", "reschedule", "postpone", "next", "remove"}

    @property
    def paused(self):
        return self._paused

    def __init__(self, workspace: Path, inbox, *, clock=time.time):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve ser absoluto.")
        self.path, self.inbox, self.clock = workspace / "agenda.json", inbox, clock
        self._lock, self._drafts, self._paused = RLock(), {}, False

    def read(self):
        if self.path.is_symlink():
            raise ValueError("Arquivo de agenda inválido.")
        if not self.path.exists():
            return {"version": 1, "items": {}}
        if self.path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("Agenda excede 2 MiB.")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except RecursionError as exc:
            raise ValueError("Agenda contém estrutura excessivamente aninhada.") from exc
        if (
            not isinstance(data, dict)
            or type(data.get("version")) is not int
            or data["version"] != 1
            or not isinstance(data.get("items"), dict)
            or len(data["items"]) > 100
        ):
            raise ValueError("Formato/limite de agenda inválido.")
        for identifier, item in data["items"].items():
            if (
                not isinstance(identifier, str)
                or not re.fullmatch(r"[a-f0-9]{32}", identifier)
                or not isinstance(item, dict)
                or item.get("id") != identifier
            ):
                raise ValueError("Identificador inválido.")
            validate_spec(item.get("spec"))
            if (
                item.get("status")
                not in {"scheduled", "missed", "completed", "cancelled", "uncertain"}
                or type(item.get("revision")) is not int
                or item["revision"] < 1
                or not self._valid_stamp(item.get("due"))
                or not isinstance(item.get("history"), list)
                or len(item["history"]) > 100
            ):
                raise ValueError("Estado de agenda inválido.")
            for entry in item["history"]:
                if (
                    not isinstance(entry, dict)
                    or not self._valid_stamp(entry.get("at"))
                    or entry.get("status") not in {"claimed", "delivered", "missed", "uncertain"}
                ):
                    raise ValueError("Histórico de agenda inválido.")
        return data

    @staticmethod
    def _valid_stamp(value):
        return type(value) in (int, float) and math.isfinite(value) and 0 < value < 253402214400

    def _write(self, data):
        text = json.dumps(data, ensure_ascii=False, allow_nan=False)
        if len(text.encode()) > 2 * 1024 * 1024:
            raise ValueError("Agenda excede 2 MiB; nenhum registro foi descartado.")
        temporary = self.path.with_suffix(".tmp")
        if self.path.is_symlink() or temporary.is_symlink():
            raise ValueError("Arquivo de agenda inválido.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(self.path)

    def snapshot(self):
        with self._lock:
            data = self.read()
            items = [
                {
                    **item,
                    "due_iso": datetime.fromtimestamp(
                        item["due"], ZoneInfo(item["spec"]["zone"])
                    ).isoformat(),
                }
                for item in data["items"].values()
            ]
            return {
                "items": sorted(items, key=lambda item: (item["due"], item["id"])),
                "paused": self._paused,
            }

    def _find(self, identifier):
        item = self.read()["items"].get(identifier)
        if item is None:
            raise ValueError("Compromisso não encontrado neste projeto.")
        return item

    def prepare(self, action, parameters):
        if action not in self.ACTIONS or not isinstance(parameters, dict):
            raise ValueError("Ação de agenda inválida.")
        with self._lock:
            data = self.read()
            if action == "create":
                if len(data["items"]) >= 100:
                    raise ValueError("Limite de 100 compromissos; remova um registro terminal.")
                spec, due = validate_spec(parameters.get("spec"))
                if any(
                    item["status"] == "scheduled" and item["spec"] == spec
                    for item in data["items"].values()
                ):
                    raise ValueError("Já existe compromisso idêntico agendado.")
                item = {"spec": spec, "due": due, "revision": 0}
            else:
                item = deepcopy(self._find(parameters.get("id")))
                if (
                    type(parameters.get("revision")) is not int
                    or parameters["revision"] != item["revision"]
                ):
                    raise ValueError("Compromisso mudou; atualize e revise novamente.")
                if action == "remove" and item["status"] == "scheduled":
                    raise ValueError("Cancele antes de excluir.")
                if action == "cancel" and item["status"] == "cancelled":
                    raise ValueError("Já cancelado.")
                if action == "reschedule":
                    item["spec"], item["due"] = validate_spec(parameters.get("spec"))
                elif action == "postpone":
                    seconds = parameters.get("seconds")
                    if type(seconds) is not int or not 1 <= seconds <= 366 * 86400:
                        raise ValueError("Adiamento positivo de até 366 dias.")
                    item["due"] = int(self.clock()) + seconds
                elif action == "next":
                    if not item["spec"]["weekdays"]:
                        raise ValueError("Escolha nova data para um compromisso não recorrente.")
                    item["due"] = next_occurrence(item["spec"], self.clock())
            if (
                action in {"create", "reschedule", "postpone", "next"}
                and not self.clock() < item["due"] < 253402214400
            ):
                raise ValueError("Escolha data futura válida.")
            self._drafts = {
                key: value
                for key, value in self._drafts.items()
                if value["expires"] > time.monotonic()
            }
            if len(self._drafts) >= 10:
                raise ValueError("Limite de revisões; descarte ou aguarde cinco minutos.")
            value = {"action": action, "item": item}
            identifier, signature = secrets.token_hex(16), fingerprint(value)
            self._drafts[identifier] = {
                "value": deepcopy(value),
                "hash": signature,
                "expires": time.monotonic() + 300,
            }
            local = datetime.fromtimestamp(item["due"], ZoneInfo(item["spec"]["zone"])).isoformat()
            summary = (
                f"Agenda local: {action}, data {local}, fuso {item['spec']['zone']}. "
                "Autoriza apenas lembrete na caixa local enquanto este projeto estiver aberto; "
                "sem comandos, IA, fala ou envio externo."
            )
            return {
                "draft_id": identifier,
                "draft_hash": signature,
                **value,
                "due_iso": local,
                "summary": summary,
            }

    def _draft(self, parameters):
        draft = self._drafts.get(parameters.get("draft_id"))
        if (
            not draft
            or draft["expires"] <= time.monotonic()
            or draft["hash"] != parameters.get("draft_hash")
        ):
            raise ValueError("Prévia expirada ou descartada.")
        return draft["value"]

    def summary(self, parameters):
        with self._lock:
            value = self._draft(parameters)
            return (
                f"Confirmar {value['action']} na agenda local. "
                "Mensagem e recorrência vinculadas à prévia revisada; sem execução externa."
            )

    def discard(self):
        with self._lock:
            self._drafts.clear()

    def undo_snapshot(self, parameters):
        """RAM only, for the panel undo: the reviewed action and the item as it is now."""
        with self._lock:
            value = self._draft(parameters)
            identifier = value["item"].get("id")
            before = self.read()["items"].get(identifier) if identifier else None
            return {"action": value["action"], "id": identifier, "before": deepcopy(before)}

    def discard_review(self, parameters):
        """Revoke only the review owned by a caller, not another panel's drafts."""
        with self._lock:
            identifier = parameters.get("draft_id")
            item = self._drafts.get(identifier)
            if item and item["hash"] == parameters.get("draft_hash"):
                self._drafts.pop(identifier)

    def __call__(self, proposal):
        if proposal.capability != "agenda" or proposal.action != "apply":
            return ExecutionReceipt(
                EffectState.FAILED, "Proposta inválida.", {"execution_skipped": True}
            )
        try:
            with self._lock:
                value = self._draft(proposal.parameters)
                self._drafts.pop(proposal.parameters["draft_id"])
                action, item, data = value["action"], deepcopy(value["item"]), self.read()
                if action == "create":
                    if len(data["items"]) >= 100 or any(
                        old["status"] == "scheduled" and old["spec"] == item["spec"]
                        for old in data["items"].values()
                    ):
                        raise ValueError("Agenda mudou ou compromisso duplicado.")
                    item.update(id=proposal.id, revision=1, history=[], status="scheduled")
                else:
                    current = data["items"].get(item["id"])
                    if not current or current["revision"] != item["revision"]:
                        raise ValueError("Compromisso mudou; faça nova revisão.")
                    item["revision"] += 1
                if action in {"create", "reschedule", "postpone", "next"}:
                    if item["due"] <= self.clock():
                        raise ValueError("A data venceu durante a revisão; reagende.")
                    item["status"] = "scheduled"
                elif action == "cancel":
                    item["status"] = "cancelled"
                if action == "remove":
                    data["items"].pop(item["id"])
                else:
                    data["items"][item["id"]] = item
                self._write(data)
                self._paused = False
        except (ValueError, TypeError, KeyError, OSError) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Agenda atualizada; nenhum lembrete foi emitido por esta confirmação.",
            {"state_verified": True},
        )

    def tick(self, *, restarting=False):
        """Called by the serial API loop. Persist intent before touching the inbox."""
        with self._lock:
            if self._paused:
                return []
            receipts = []
            try:
                data, changed, deliveries, now = self.read(), False, [], self.clock()
                for item in data["items"].values():
                    claims = [entry for entry in item["history"] if entry["status"] == "claimed"]
                    if claims:
                        for entry in claims:
                            entry["status"] = "uncertain"
                        item["status"], changed = "uncertain", True
                        item["revision"] += 1
                        receipts.append(
                            (
                                "Agenda: entrega interrompida",
                                ExecutionReceipt(
                                    EffectState.UNCERTAIN,
                                    "Entrega interrompida; confira a caixa local "
                                    "antes de reagendar. Sem repetição automática.",
                                    {"agenda_id": item["id"]},
                                ),
                            )
                        )
                    if item["status"] != "scheduled" or item["due"] > now:
                        continue
                    due = item["due"]
                    missed = restarting or now - due > 60
                    entry = {"at": due, "status": "missed" if missed else "claimed"}
                    item["history"] = (item["history"] + [entry])[-100:]
                    item["revision"] += 1
                    if missed:
                        item["status"] = "missed"
                    elif item["spec"]["weekdays"]:
                        item["due"] = next_occurrence(item["spec"], max(now, due))
                    else:
                        item["status"] = "completed"
                    deliveries.append((item["id"], entry, missed))
                    changed = True
                if changed:
                    self._write(data)
                for identifier, entry, missed in deliveries:
                    if missed:
                        receipts.append(
                            (
                                "Agenda: ocorrência perdida",
                                ExecutionReceipt(
                                    EffectState.FAILED,
                                    "Data perdida; revisão necessária, sem emissão retroativa.",
                                    {"execution_skipped": True, "agenda_id": identifier},
                                ),
                            )
                        )
                        continue
                    item = data["items"][identifier]
                    try:
                        receipt = self.inbox(
                            ActionProposal(
                                "productivity",
                                "inbox_add",
                                {
                                    "title": "Lembrete: " + item["spec"]["message"][:180],
                                    "body": item["spec"]["message"],
                                },
                                "Lembrete local previamente autorizado.",
                                id=fingerprint([identifier, entry["at"]])[:32],
                            )
                        )
                        if receipt.state != EffectState.CONFIRMED:
                            raise ValueError("Caixa de entrada indisponível.")
                        entry["status"] = "delivered"
                        result = ExecutionReceipt(
                            EffectState.CONFIRMED,
                            "Lembrete registrado na caixa de entrada local.",
                            {"state_verified": True, "agenda_id": identifier},
                        )
                    except Exception:
                        entry["status"], item["status"] = "uncertain", "uncertain"
                        result = ExecutionReceipt(
                            EffectState.UNCERTAIN,
                            "Entrega incerta; confira a caixa antes de reagendar. "
                            "Sem repetição automática.",
                            {"agenda_id": identifier},
                        )
                    self._write(data)
                    receipts.append(("Agenda: entrega autorizada", result))
                return receipts
            except (OSError, ValueError, TypeError, KeyError):
                self._paused = True
                return receipts + [
                    (
                        "Agenda pausada",
                        ExecutionReceipt(
                            EffectState.UNCERTAIN,
                            "Falha de persistência na agenda; dados preservados, "
                            "confira histórico e caixa local antes de retomar.",
                            {},
                        ),
                    )
                ]

    def recover(self):
        self.discard()
        self._paused = False
        return self.tick(restarting=True)

    def find(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ValueError("Informe nome exato ou ID único da agenda.")
        query = query.strip().casefold()
        matches = [
            item
            for item in self.snapshot()["items"]
            if item["spec"]["message"].casefold() == query
            or len(query) >= 6
            and item["id"].startswith(query)
        ]
        if len(matches) != 1:
            raise ValueError("Nome ausente ou ambíguo. Use o ID exibido na agenda.")
        return matches[0]

    def parse(self, text, zone):
        """Port the deterministic 2.0 grammar; return a review, never execute."""
        if not isinstance(text, str) or len(text) > 2200:
            raise ValueError("Comando de até 2.200 caracteres.")
        # Resolve the explicitly selected zone, not a guessed server timezone.
        wall_stamp("2030-01-01T12:00", zone)
        text = re.sub(r"^\s*jarvis[,\s]+", "", text, flags=re.I).strip()
        if text.casefold() in {"minha agenda", "listar compromissos"}:
            return {"listing": True, **self.snapshot()}

        def duration(number, unit):
            seconds = int(number) * (
                3600
                if unit.casefold().startswith("hora")
                else 60
                if unit.casefold().startswith("minuto")
                else 1
            )
            if not 1 <= seconds <= 366 * 86400:
                raise ValueError("Intervalo positivo de até 366 dias.")
            return seconds

        command = re.fullmatch(r"criar compromisso (.+)", text, re.I)
        if command:
            content = command[1]
            relative = re.fullmatch(r"(.+?) em (\d+) (minutos?|horas?|segundos?)", content, re.I)
            weekly = re.fullmatch(
                r"(.+?) (todo dia|dias úteis|dias uteis|toda segunda|toda terça|toda terca|"
                r"toda quarta|toda quinta|toda sexta|todo sábado|todo sabado|todo domingo) "
                r"[àa]s (\d{2}:\d{2})",
                content,
                re.I,
            )
            dated = re.fullmatch(
                r"(.+?) para (\d{4}-\d{2}-\d{2}) [àa]s (\d{2}:\d{2})", content, re.I
            )
            days, fold = [], 0
            if relative:
                message = relative[1]
                aware = datetime.fromtimestamp(
                    int(self.clock()) + duration(relative[2], relative[3]), ZoneInfo(zone)
                )
                local, fold = aware.strftime("%Y-%m-%dT%H:%M:%S"), aware.fold
            elif weekly:
                message, recurrence, clock = weekly.groups()
                recurrence = recurrence.casefold()
                days = (
                    list(range(7))
                    if recurrence == "todo dia"
                    else list(range(5))
                    if recurrence in {"dias úteis", "dias uteis"}
                    else [
                        {
                            "segunda": 0,
                            "terça": 1,
                            "terca": 1,
                            "quarta": 2,
                            "quinta": 3,
                            "sexta": 4,
                            "sábado": 5,
                            "sabado": 5,
                            "domingo": 6,
                        }[recurrence.split()[1]]
                    ]
                )
                # Use next_occurrence directly to skip civil-time gaps.
                base = datetime.fromtimestamp(self.clock(), ZoneInfo(zone)).strftime("%Y-%m-%d")
                spec = {"local": base + "T" + clock, "zone": zone, "fold": fold, "weekdays": days}
                local = datetime.fromtimestamp(
                    next_occurrence(spec, self.clock()), ZoneInfo(zone)
                ).strftime("%Y-%m-%dT%H:%M:%S")
            elif dated:
                message, date, clock = dated.groups()
                local = date + "T" + clock
            else:
                raise ValueError(
                    "Use: criar compromisso mensagem em 10 minutos; ou todo dia às HH:MM; "
                    "ou para AAAA-MM-DD às HH:MM."
                )
            return self.prepare(
                "create",
                {
                    "spec": {
                        "message": message,
                        "local": local,
                        "zone": zone,
                        "fold": fold,
                        "weekdays": days,
                    }
                },
            )
        match = re.fullmatch(r"(cancelar|retomar|adiar|reagendar) compromisso (.+)", text, re.I)
        if not match:
            raise ValueError("Comando de agenda não reconhecido; nenhuma ação executada.")
        operation, query = match[1].casefold(), match[2]
        if operation == "adiar":
            parsed = re.fullmatch(r"(.+?) em (\d+) (minutos?|horas?|segundos?)", query, re.I)
            if not parsed:
                raise ValueError("Use: adiar compromisso nome exato em 10 minutos.")
            item = self.find(parsed[1])
            return self.prepare(
                "postpone",
                {
                    "id": item["id"],
                    "revision": item["revision"],
                    "seconds": duration(parsed[2], parsed[3]),
                },
            )
        if operation == "reagendar":
            parsed = re.fullmatch(
                r"(.+?) para (\d{4}-\d{2}-\d{2}) [àa]s (\d{2}:\d{2})", query, re.I
            )
            if not parsed:
                raise ValueError("Use: reagendar compromisso nome exato para AAAA-MM-DD às HH:MM.")
            item = self.find(parsed[1])
            return self.prepare(
                "reschedule",
                {
                    "id": item["id"],
                    "revision": item["revision"],
                    "spec": {**item["spec"], "local": parsed[2] + "T" + parsed[3]},
                },
            )
        item = self.find(query)
        return self.prepare(
            "cancel" if operation == "cancelar" else "next",
            {"id": item["id"], "revision": item["revision"]},
        )
