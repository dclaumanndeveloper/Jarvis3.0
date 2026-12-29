"""Política de autonomia por nível (docs/AUTONOMY.md).

A política decide, no core, se uma proposta já revisada pode ser executada sem o
clique de confirmação. Ela nunca cria propostas, nunca escolhe ações e nunca
executa nada: quem chama continua passando pelo executor, recibo e auditoria.

- Nível 1 (grupo ``local``): sozinho desde o início.
- Nível 2 (``telegram``, ``calendars``, ``computer``, ``plugins``): sozinho só se o
  usuário ligou o grupo; todos começam desligados.
- Nível 3: sempre confirma. Vale para dupla desconhecida, para origem diferente de
  ``user`` e para tudo que não está na tabela.

``autonomy.json`` guarda só a chave geral, os grupos ligados e os tetos por hora.
Fica fora do backup. Arquivo ausente, corrompido ou de versão desconhecida vale
como o padrão (nível 1 ligado, nível 2 desligado). O registro das execuções
sozinhas vive em RAM.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

FILE_NAME = "autonomy.json"
VERSION = 1
MAX_FILE_BYTES = 4096
WINDOW_S = 3600.0
CAP_MIN, CAP_MAX = 1, 60
LEDGER_LIMIT = 200
ORIGINS = ("user", "external")
_READ_ERRORS = (OSError, ValueError, UnicodeDecodeError)

GROUPS = {"local": 1, "telegram": 2, "calendars": 2, "computer": 2, "plugins": 2}
LEVEL2_GROUPS = tuple(name for name, level in GROUPS.items() if level == 2)
DEFAULT_CAPS = {"local": 60, "telegram": 20, "calendars": 20, "computer": 20, "plugins": 20}
GROUP_LABELS = {
    "local": "Notas, tarefas, agenda, lembretes, rotinas e pesquisa",
    "telegram": "Telegram",
    "calendars": "Calendários externos, inclusive com convidados",
    "computer": "Controle do computador (abrir, capturar, bloquear, mídia e volume)",
    "plugins": "Plugins aprovados",
}

# (capability, action, subaction) -> grupo. ``None`` em subaction vale para
# propostas sem subação. Tudo que não está aqui é nível 3.
_TABLE: dict[tuple[str, str, str | None], str] = {}


def _add(group: str, capability: str, actions, sub=(None,)) -> None:
    for action in actions:
        for item in sub:
            _TABLE[(capability, action, item)] = group


_add("local", "notes", ("create",))
_add("local", "tasks", ("create", "update", "complete", "reopen", "progress"))
_add("local", "agenda", ("apply",), ("create", "reschedule", "postpone", "next", "cancel"))
_add("local", "routines", ("create", "schedule"))
_add("local", "command_routines", ("save_routine", "save_rule", "run"))
_add("local", "research", ("fetch",))
_add("local", "morning_briefing", ("generate",))
_add("local", "agenda", ("deliver",))
_add(
    "computer",
    "desktop",
    (
        "open_app",
        "open_folder",
        "open_site",
        "open_site_in",
        "open_start_app",
        "open_download",
        "screenshot",
        "lock_screen",
        "cancel_shutdown",
    ),
)
_add(
    "computer",
    "media",
    ("set_volume", "set_mute", "key", "open_video", "open_search", "open_site", "session", "apply"),
)
_add("plugins", "plugins", ("call",))
_add("telegram", "telegram", ("apply",), ("send_text", "send_group"))
for _calendar in ("google_calendar", "outlook_calendar"):
    _add("calendars", _calendar, ("apply",), ("create", "update", "respond", "invite", "series"))

# Desfazer uma ação de nível 1 recém-feita (lista em RAM da Conversa) também é nível 1,
# mesmo quando o inverso é uma exclusão: ele só devolve o estado anterior.
_UNDO_LOCAL = {
    ("notes", "delete"),
    ("notes", "create"),
    ("tasks", "delete"),
    ("tasks", "create"),
    ("tasks", "reopen"),
    ("tasks", "update"),
    ("routines", "delete"),
    ("routines", "create"),
    ("command_routines", "delete_routine"),
    ("command_routines", "delete_rule"),
    ("command_routines", "save_routine"),
    ("command_routines", "save_rule"),
    ("agenda", "apply"),
}

REASONS = {
    "allowed": "Liberado pela autonomia.",
    "external_origin": "Pedido veio de texto de fora; precisa de confirmação.",
    "level_3": "Esta ação sempre pede confirmação.",
    "stopped": "Autonomia parada; precisa de confirmação.",
    "group_off": "Este grupo do nível 2 está desligado.",
    "cap_reached": "Teto por hora atingido; precisa de confirmação.",
}


@dataclass(frozen=True, slots=True)
class Decision:
    auto: bool
    level: int
    group: str | None
    reason: str

    def public(self) -> dict:
        return {
            "auto": self.auto,
            "level": self.level,
            "group": self.group,
            "reason": self.reason,
            "message": REASONS[self.reason],
        }


def classify(
    capability: str, action: str, sub: str | None = None, *, undo: bool = False
) -> tuple[int, str | None]:
    """Nível e grupo de uma dupla capacidade/ação; desconhecido é nível 3."""
    group = _TABLE.get((capability, action, sub))
    if group is None and undo and (capability, action) in _UNDO_LOCAL:
        group = "local"
    if group is None:
        return 3, None
    return GROUPS[group], group


def _defaults() -> dict:
    return {
        "enabled": True,
        "groups": {name: False for name in LEVEL2_GROUPS},
        "caps": dict(DEFAULT_CAPS),
    }


def _valid_cap(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and CAP_MIN <= value <= CAP_MAX


def _parse(raw) -> dict | None:
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        return None
    enabled, groups, caps = raw.get("enabled"), raw.get("groups"), raw.get("caps")
    if not isinstance(enabled, bool) or not isinstance(groups, dict) or not isinstance(caps, dict):
        return None
    if set(groups) != set(LEVEL2_GROUPS) or any(not isinstance(v, bool) for v in groups.values()):
        return None
    if set(caps) != set(GROUPS) or any(not _valid_cap(v) for v in caps.values()):
        return None
    return {"enabled": enabled, "groups": dict(groups), "caps": dict(caps)}


class Autonomy:
    """Estado da autonomia de um perfil; seguro para várias threads."""

    def __init__(
        self,
        data_dir: Path | None,
        *,
        clock=time.monotonic,
        wall=None,
        rate_limits=None,
    ) -> None:
        if data_dir is not None and not Path(data_dir).is_absolute():
            raise ValueError("Pasta da autonomia deve ser absoluta.")
        self._path = None if data_dir is None else Path(data_dir) / FILE_NAME
        self._clock = clock
        self._wall = wall or (lambda: datetime.now(timezone.utc))
        self._rate_limits = rate_limits
        self._lock = Lock()
        self._uses: dict[str, deque[float]] = {name: deque() for name in GROUPS}
        self._ledger: deque[dict] = deque(maxlen=LEDGER_LIMIT)
        self._state, self.load_note = self._load()
        self.persisted = True

    # -- persistência -------------------------------------------------------------
    def _load(self) -> tuple[dict, str]:
        if self._path is None or not self._path.exists():
            return _defaults(), ""
        try:
            if self._path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError
            state = _parse(json.loads(self._path.read_text(encoding="utf-8")))
        except _READ_ERRORS:
            state = None
        if state is None:
            return (
                _defaults(),
                "Arquivo de autonomia inválido; usando o padrão (nível 2 desligado).",
            )
        return state, ""

    def _write(self) -> bool:
        if self._path is None:
            return True
        payload = json.dumps(
            {"version": VERSION, **self._state}, separators=(",", ":"), sort_keys=True
        )
        temporary = self._path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary, "x", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path)
            return True
        except OSError:
            return False
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    # -- leitura --------------------------------------------------------------------
    def _trim(self, now: float) -> None:
        for uses in self._uses.values():
            while uses and uses[0] <= now - WINDOW_S:
                uses.popleft()

    def snapshot(self) -> dict:
        with self._lock:
            now = self._clock()
            self._trim(now)
            groups = []
            for name, level in GROUPS.items():
                groups.append(
                    {
                        "id": name,
                        "level": level,
                        "label": GROUP_LABELS[name],
                        "enabled": True if level == 1 else self._state["groups"][name],
                        "cap_per_hour": self._state["caps"][name],
                        "used_last_hour": len(self._uses[name]),
                    }
                )
            return {
                "enabled": self._state["enabled"],
                "persisted": self.persisted,
                "note": self.load_note,
                "groups": groups,
                "cap_range": [CAP_MIN, CAP_MAX],
                "ledger": list(reversed(self._ledger)),
                "always_confirm": [
                    "Apagar sem volta",
                    "Desligar, reiniciar, suspender ou hibernar",
                    "Fechar aplicativo e esvaziar a lixeira",
                    "Enviar arquivo ou apagar mensagem enviada",
                    "Preencher login ou formulário no navegador",
                    "Conectar ou desconectar contas",
                    "Qualquer pedido montado a partir de texto de fora",
                    "Qualquer ação que não está na tabela",
                ],
            }

    def decide(
        self,
        capability: str,
        action: str,
        sub: str | None = None,
        *,
        origin: str,
        undo: bool = False,
    ) -> Decision:
        if origin not in ORIGINS:
            raise ValueError("Origem de autonomia inválida.")
        level, group = classify(capability, action, sub, undo=undo)
        if origin != "user":
            return Decision(False, 3, group, "external_origin")
        if group is None:
            return Decision(False, 3, None, "level_3")
        with self._lock:
            if not self._state["enabled"]:
                return Decision(False, level, group, "stopped")
            if level == 2 and not self._state["groups"][group]:
                return Decision(False, level, group, "group_off")
            now = self._clock()
            self._trim(now)
            if len(self._uses[group]) >= self._state["caps"][group]:
                return Decision(False, level, group, "cap_reached")
            if (
                self._rate_limits is not None
                and not self._rate_limits.check(capability, action, origin=origin).allowed
            ):
                return Decision(False, level, group, "rate_limited")
            # The slot is claimed at decision time so two concurrent turns cannot both
            # pass a cap that only has room for one.
            self._uses[group].append(now)
            return Decision(True, level, group, "allowed")

    def still_allows(self, decision: Decision) -> bool:
        """Right before a panel run: Parar, or a group switched off since the decision, wins."""
        if not decision.auto or decision.group is None:
            return False
        with self._lock:
            if not self._state["enabled"]:
                return False
            return decision.level == 1 or self._state["groups"].get(decision.group, False)

    # -- escrita --------------------------------------------------------------------
    def record(
        self, decision: Decision, capability: str, action: str, state: str, summary: str
    ) -> None:
        """Entrada do registro em RAM para uma execução sozinha (sem texto do comando)."""
        if not decision.auto:
            return
        entry = {
            "at": self._wall().isoformat(timespec="seconds"),
            "level": decision.level,
            "group": decision.group,
            "capability": capability,
            "action": action,
            "state": state,
            "summary": summary[:200],
        }
        with self._lock:
            self._ledger.append(entry)

    def stop(self) -> dict:
        """Desliga na hora; vale em RAM mesmo se a gravação falhar."""
        with self._lock:
            self._state["enabled"] = False
            self.persisted = self._write()
        return self.snapshot()

    def update(self, payload) -> dict:
        if not isinstance(payload, dict) or set(payload) - {"enabled", "groups", "caps"}:
            raise ValueError("Configuração de autonomia inválida.")
        with self._lock:
            state = {
                "enabled": self._state["enabled"],
                "groups": dict(self._state["groups"]),
                "caps": dict(self._state["caps"]),
            }
            if "enabled" in payload:
                if not isinstance(payload["enabled"], bool):
                    raise ValueError("Configuração de autonomia inválida.")
                state["enabled"] = payload["enabled"]
            groups = payload.get("groups", {})
            if not isinstance(groups, dict) or set(groups) - set(LEVEL2_GROUPS):
                raise ValueError("Grupo de autonomia inválido.")
            if any(not isinstance(value, bool) for value in groups.values()):
                raise ValueError("Grupo de autonomia inválido.")
            state["groups"].update(groups)
            caps = payload.get("caps", {})
            if not isinstance(caps, dict) or set(caps) - set(GROUPS):
                raise ValueError("Teto de autonomia inválido.")
            if any(not _valid_cap(value) for value in caps.values()):
                raise ValueError(f"Teto por hora deve ficar entre {CAP_MIN} e {CAP_MAX}.")
            state["caps"].update(caps)
            # RAM follows the user at once; ``persisted`` tells the panel when the file did
            # not follow, because a restart would then bring back the older choice.
            self._state = state
            self.persisted = self._write()
        return self.snapshot()
