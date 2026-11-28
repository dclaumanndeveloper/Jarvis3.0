"""Pure, read-only reconciliation between an external calendar snapshot and LocalAgenda."""

from copy import deepcopy
from datetime import datetime, timezone

MATCH_TOLERANCE_SECONDS = 60


def _parse_utc(value: str) -> float:
    if not isinstance(value, str) or not value:
        raise ValueError("Data UTC inválida.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).timestamp()


def _remote_stamp(value: str) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    if "T" not in value:
        return None
    return _parse_utc(value)


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _utc_civil(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _remote_summary(event: dict, remote_ts: float | None) -> dict:
    return {
        "id": str(event.get("id", "")),
        "title": str(event.get("title", "")),
        "start": str(event.get("start", "")),
        "end": str(event.get("end", "")),
        "all_day": remote_ts is None,
    }


def _local_summary(item: dict) -> dict:
    spec = item["spec"]
    due = float(item["due"])
    return {
        "id": str(item["id"]),
        "message": str(spec["message"]),
        "due": due,
        "due_iso": str(item.get("due_iso") or (_utc_civil(due) + "Z")),
        "zone": str(spec["zone"]),
        "recurring": bool(spec.get("weekdays")),
    }


def reconcile_events(
    remote_events: list[dict],
    local_items: list[dict],
    query: dict,
    *,
    now: float,
    writable: bool,
    calendar: dict | None = None,
) -> dict:
    """Compare remote snapshot events against scheduled local agenda items without side effects."""
    q_start = _parse_utc(query["start"])
    q_end = _parse_utc(query["end"])
    remotes = []
    for ev in remote_events:
        if not isinstance(ev, dict):
            continue
        title = str(ev.get("title", ""))
        ts = _remote_stamp(str(ev.get("start", "")))
        remotes.append(
            {"raw": ev, "ts": ts, "norm": _norm(title), "summary": _remote_summary(ev, ts)}
        )
    locals_in_window = []
    for item in sorted(local_items, key=lambda row: (row.get("due", 0), str(row.get("id", "")))):
        if not isinstance(item, dict) or item.get("status") != "scheduled":
            continue
        due = item.get("due")
        spec = item.get("spec")
        if type(due) not in (int, float) or not isinstance(spec, dict):
            continue
        if q_start <= due <= q_end:
            locals_in_window.append(
                {
                    "raw": item,
                    "due": float(due),
                    "norm": _norm(str(spec.get("message", ""))),
                    "summary": _local_summary(item),
                }
            )
    used_remote, used_local = set(), set()
    matched, conflicts = [], []
    for r_idx, rem in enumerate(remotes):
        if rem["ts"] is None:
            continue
        for l_idx, loc in enumerate(locals_in_window):
            if l_idx in used_local:
                continue
            if rem["norm"] == loc["norm"] and abs(rem["ts"] - loc["due"]) < MATCH_TOLERANCE_SECONDS:
                used_remote.add(r_idx)
                used_local.add(l_idx)
                matched.append({"remote": rem["summary"], "local": loc["summary"]})
                break
    for r_idx, rem in enumerate(remotes):
        if r_idx in used_remote or rem["ts"] is None:
            continue
        for l_idx, loc in enumerate(locals_in_window):
            if l_idx in used_local:
                continue
            if rem["norm"] == loc["norm"]:
                used_remote.add(r_idx)
                used_local.add(l_idx)
                conflicts.append(
                    {
                        "kind": "horario_diferente",
                        "reason": (
                            "Mesmo título em horários diferentes; "
                            "nada é sobrescrito automaticamente."
                        ),
                        "remote": rem["summary"],
                        "local": loc["summary"],
                    }
                )
                break
    for r_idx, rem in enumerate(remotes):
        if r_idx in used_remote or rem["ts"] is None:
            continue
        for l_idx, loc in enumerate(locals_in_window):
            if l_idx in used_local:
                continue
            if abs(rem["ts"] - loc["due"]) < MATCH_TOLERANCE_SECONDS:
                used_remote.add(r_idx)
                used_local.add(l_idx)
                conflicts.append(
                    {
                        "kind": "titulo_diferente",
                        "reason": (
                            "Mesmo horário com títulos diferentes; "
                            "nada é sobrescrito automaticamente."
                        ),
                        "remote": rem["summary"],
                        "local": loc["summary"],
                    }
                )
                break
    remote_only = []
    for r_idx, rem in enumerate(remotes):
        if r_idx in used_remote:
            continue
        clean_title = rem["summary"]["title"].strip()
        if rem["ts"] is None:
            can_import, reason, suggested = (
                False,
                "Evento de dia inteiro: a agenda local exige horário.",
                None,
            )
        elif rem["ts"] <= now:
            can_import, reason, suggested = (
                False,
                "Evento já passou; escolha manualmente uma nova data se quiser agendar.",
                None,
            )
        elif not 1 <= len(clean_title) <= 200:
            can_import, reason, suggested = (
                False,
                "Título fora do limite da agenda local (1–200 caracteres).",
                None,
            )
        else:
            can_import, reason = True, ""
            suggested = {
                "message": clean_title,
                "local": _utc_civil(rem["ts"]),
                "zone": "UTC",
                "fold": 0,
                "weekdays": [],
            }
        remote_only.append(
            {
                "remote": rem["summary"],
                "can_import": can_import,
                "reason": reason,
                "suggested_local": suggested,
            }
        )
    calendar_writable = writable is True and (calendar is None or calendar.get("can_edit") is True)
    local_only = []
    for l_idx, loc in enumerate(locals_in_window):
        if l_idx in used_local:
            continue
        recurring = loc["summary"]["recurring"]
        if calendar_writable:
            can_export = True
            reason = (
                "Compromisso recorrente: envia apenas um evento simples para este horário."
                if recurring
                else ""
            )
            suggested_spec = {
                "title": loc["summary"]["message"],
                "body": "",
                "location": "",
                "start": _utc_civil(loc["due"]),
                "end": _utc_civil(loc["due"] + 3600),
                "zone": "UTC",
                "fold": 0,
                "end_fold": 0,
            }
        else:
            can_export = False
            reason = (
                "Calendário secundário sem permissão de edição."
                if calendar is not None
                else "Conta conectada somente para leitura."
            )
            suggested_spec = None
        local_only.append(
            {
                "local": loc["summary"],
                "recurring": recurring,
                "can_export": can_export,
                "reason": reason,
                "suggested_spec": suggested_spec,
            }
        )
    return {
        "query": dict(query),
        "calendar": deepcopy(calendar),
        "matched": matched,
        "conflicts": conflicts,
        "remote_only": remote_only,
        "local_only": local_only,
        "counts": {
            "matched": len(matched),
            "conflicts": len(conflicts),
            "remote_only": len(remote_only),
            "local_only": len(local_only),
        },
    }
