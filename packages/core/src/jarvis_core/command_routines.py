"""Rotinas de comandos e regras de sugestão por evento.

Uma **rotina de comandos** é uma lista nomeada de 2 a 8 comandos locais da Conversa, salva neste
projeto. Rodá-la mostra o plano inteiro. O dono pode aprovar o plano visível uma vez; os passos
de nível 1 seguem em sequência. Passos de risco param para confirmação. Falha ou resultado
incerto interrompe. Sem essa aprovação, cada passo continua pedindo "próximo passo".

Uma **regra por evento** só acrescenta uma sugestão derivada à caixa de entrada quando um item de
um tipo (lembrete, alerta de página, prazo de tarefa) aparece lá. A sugestão é texto: para agir,
você envia o comando na Conversa e o revisa. Não há laço em segundo plano: a regra é avaliada ao
ler a caixa de entrada.

Persistência: ``command-routines.json`` no projeto (versão 1, até 20 rotinas e 20 regras, escrita
atômica com releitura), incluído no backup ZIP. Gravação e execução em andamento ficam só na RAM.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import time
from datetime import datetime, timezone
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal

FILE_NAME = "command-routines.json"
MAX_ROUTINES = 20
MAX_RULES = 20
MIN_STEPS, MAX_STEPS = 2, 8
STEP_LIMIT = 150
NAME_LIMIT = 60
KEYWORD_LIMIT = 60
MAX_SUGGESTIONS = 50
FILE_LIMIT = 256 * 1024
RECORDING_TTL = 900
RUN_TTL = 1800
EVENTS = {
    "reminder": "lembrete",
    "page_alert": "alerta de página",
    "task_due": "prazo de tarefa",
    # Phase 16.2: external sources, from what you already read; they still only suggest.
    "telegram_message": "mensagem do Telegram",
    "calendar_change": "mudança no calendário",
}
UNCERTAIN = (
    "Não foi possível confirmar a gravação das rotinas de comandos; confira antes de repetir."
)
_NAME = re.compile(r"[\w][\w \-]{0,59}")
_ID = re.compile(r"[0-9a-f]{32}")


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def clean_name(value):
    """A routine name: letters, digits, spaces, '-' and '_' only, 1 to 60 characters."""
    if not isinstance(value, str):
        raise ValueError("Nome de rotina inválido.")
    name = " ".join(value.split()).strip("\"'“”")
    if not _NAME.fullmatch(name):
        raise ValueError(
            "Nome de rotina de 1 a 60 caracteres: letras, números, espaço, '-' ou '_'."
        )
    return name


def clean_keyword(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str):
        raise ValueError("Palavra da regra inválida.")
    keyword = " ".join(value.split())
    if (
        not 1 <= len(keyword) <= KEYWORD_LIMIT
        or any(ord(char) < 32 for char in keyword)
        or '"' in keyword
    ):
        raise ValueError(f"Palavra da regra de 1 a {KEYWORD_LIMIT} caracteres, sem aspas.")
    return keyword


def _clean_step(value):
    if not isinstance(value, str):
        raise ValueError("Passo inválido.")
    step = " ".join(value.split())
    if not 1 <= len(step) <= STEP_LIMIT or any(ord(char) < 32 for char in step):
        raise ValueError(f"Cada comando deve ter de 1 a {STEP_LIMIT} caracteres.")
    return step


def _valid_routine(item, names):
    return (
        isinstance(item, dict)
        and set(item) == {"id", "name", "steps", "created_at"}
        and isinstance(item["id"], str)
        and bool(_ID.fullmatch(item["id"]))
        and clean_name(item["name"]) == item["name"]
        and isinstance(item["steps"], list)
        and MIN_STEPS <= len(item["steps"]) <= MAX_STEPS
        and all(_clean_step(step) == step for step in item["steps"])
        and isinstance(item["created_at"], str)
        and item["name"].casefold() not in names
    )


def _valid_rule(item):
    return (
        isinstance(item, dict)
        and set(item) == {"id", "event", "keyword", "command", "created_at"}
        and isinstance(item["id"], str)
        and bool(_ID.fullmatch(item["id"]))
        and item["event"] in EVENTS
        and clean_keyword(item["keyword"]) == item["keyword"]
        and _clean_step(item["command"]) == item["command"]
        and isinstance(item["created_at"], str)
    )


class CommandRoutines:
    """Stores routines and rules; its executor only saves or deletes these definitions."""

    ACTIONS = frozenset({"save_routine", "delete_routine", "save_rule", "delete_rule"})
    MESSAGES = {
        "save_routine": "Rotina de comandos salva. Nada foi executado.",
        "delete_routine": "Rotina de comandos excluída.",
        "save_rule": "Regra de sugestão criada. Ela só acrescenta sugestões à caixa de entrada.",
        "delete_rule": "Regra de sugestão excluída.",
    }

    def __init__(self, workspace: Path, *, validator=None) -> None:
        workspace = Path(workspace)
        if not workspace.is_absolute():
            raise ValueError("Workspace deve ser absoluto.")
        self.path = workspace / FILE_NAME
        # ``validator(text) -> normalized`` re-checks each command against the Conversa grammar.
        self.validator = validator

    # ---- reading ---------------------------------------------------------------------------
    def read(self):
        if self.path.is_symlink():
            raise ValueError("Arquivo de rotinas de comandos inválido.")
        if not self.path.exists():
            return {"version": 1, "routines": [], "rules": []}
        if self.path.stat().st_size > FILE_LIMIT:
            raise ValueError("Arquivo de rotinas de comandos excede o limite.")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or data.get("version") != 1
            or set(data) != {"version", "routines", "rules"}
        ):
            raise ValueError("Formato de rotinas de comandos inválido.")
        routines, rules = data["routines"], data["rules"]
        if (
            not isinstance(routines, list)
            or len(routines) > MAX_ROUTINES
            or not isinstance(rules, list)
            or len(rules) > MAX_RULES
        ):
            raise ValueError("Rotinas de comandos inválidas.")
        names = set()
        for item in routines:
            if not _valid_routine(item, names):
                raise ValueError("Rotina de comandos inválida.")
            names.add(item["name"].casefold())
        if not all(_valid_rule(item) for item in rules):
            raise ValueError("Regra de sugestão inválida.")
        return data

    def routines(self):
        return [dict(item, steps=list(item["steps"])) for item in self.read()["routines"]]

    def rules(self):
        return [dict(item) for item in self.read()["rules"]]

    def find_routine(self, name):
        wanted = " ".join(str(name).split()).strip("\"'“”").casefold()
        return next((item for item in self.routines() if item["name"].casefold() == wanted), None)

    def find_rule(self, prefix):
        if not isinstance(prefix, str) or len(prefix) < 6:
            return None
        matches = [item for item in self.rules() if item["id"].startswith(prefix)]
        return matches[0] if len(matches) == 1 else None

    # ---- executor --------------------------------------------------------------------------
    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt:
        if proposal.capability != "command_routines" or proposal.action not in self.ACTIONS:
            return self._failed("Proposta de rotina de comandos inválida.")
        parameters = proposal.parameters
        try:
            data = self.read()
            if proposal.action == "save_routine":
                record = self._new_routine(data, proposal)
                kind, key = "routines", "routine_id"
            elif proposal.action == "save_rule":
                record = self._new_rule(data, proposal)
                kind, key = "rules", "rule_id"
            else:
                kind = "routines" if proposal.action == "delete_routine" else "rules"
                key = "routine_id" if kind == "routines" else "rule_id"
                self._remove(data, kind, parameters.get(key), parameters.get("expected"))
                record = None
        except (ValueError, TypeError, KeyError, OSError, json.JSONDecodeError) as exc:
            return self._failed(str(exc)[:300] or "Rotina de comandos inválida.")
        try:
            self._write(data)
            stored = self.read()[kind]
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return ExecutionReceipt(EffectState.UNCERTAIN, UNCERTAIN)
        identifier = record["id"] if record else parameters.get(key)
        if any(item["id"] == identifier for item in stored) != (record is not None):
            return ExecutionReceipt(EffectState.UNCERTAIN, UNCERTAIN)
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            self.MESSAGES[proposal.action],
            {"state_verified": True, key: identifier},
        )

    def _new_routine(self, data, proposal):
        name = clean_name(proposal.parameters.get("name"))
        steps = proposal.parameters.get("steps")
        if not isinstance(steps, list) or not MIN_STEPS <= len(steps) <= MAX_STEPS:
            raise ValueError(f"Uma rotina tem de {MIN_STEPS} a {MAX_STEPS} comandos.")
        steps = [self._validated(step) for step in steps]
        if any(item["name"].casefold() == name.casefold() for item in data["routines"]):
            raise ValueError("Já existe uma rotina de comandos com este nome.")
        if len(data["routines"]) >= MAX_ROUTINES:
            raise ValueError(f"Limite de {MAX_ROUTINES} rotinas de comandos atingido.")
        record = {"id": proposal.id, "name": name, "steps": steps, "created_at": self._now()}
        data["routines"].append(record)
        return record

    def _new_rule(self, data, proposal):
        event = proposal.parameters.get("event")
        if event not in EVENTS:
            raise ValueError("Evento da regra inválido.")
        record = {
            "id": proposal.id,
            "event": event,
            "keyword": clean_keyword(proposal.parameters.get("keyword")),
            "command": self._validated(proposal.parameters.get("command")),
            "created_at": self._now(),
        }

        def same(item):
            return (item["event"], item["keyword"].casefold(), item["command"].casefold()) == (
                record["event"], record["keyword"].casefold(), record["command"].casefold()
            )

        if any(same(item) for item in data["rules"]):
            raise ValueError("Já existe uma regra igual.")
        if len(data["rules"]) >= MAX_RULES:
            raise ValueError(f"Limite de {MAX_RULES} regras de sugestão atingido.")
        data["rules"].append(record)
        return record

    @staticmethod
    def _remove(data, kind, identifier, expected):
        current = next((item for item in data[kind] if item["id"] == identifier), None)
        if current is None:
            raise ValueError("Rotina ou regra não encontrada.")
        if expected != fingerprint(current):
            raise ValueError("A rotina ou regra mudou desde a revisão; nada foi excluído.")
        data[kind] = [item for item in data[kind] if item["id"] != identifier]

    def _validated(self, step):
        step = _clean_step(step)
        return self.validator(step) if self.validator is not None else step

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(self.path)

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _failed(message):
        return ExecutionReceipt(EffectState.FAILED, message, {"execution_skipped": True})

    # ---- event rules -----------------------------------------------------------------------
    @staticmethod
    def _event_of(item):
        kind, title = item.get("kind"), item.get("title", "")
        if kind == "task":
            return "task_due"
        if kind == "page_monitor":
            return "page_alert"
        if kind in {"telegram_message", "calendar_change"}:
            return kind
        if kind == "manual" and isinstance(title, str) and title.startswith("Lembrete: "):
            return "reminder"
        return None

    def rule_suggestions(self, items):
        """Derived inbox items for visible items that match a rule. Text only; fails closed."""
        try:
            rules = self.rules()
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return []
        suggestions = []
        for item in items:
            if not isinstance(item, dict) or item.get("kind") == "rule_suggestion":
                continue
            event = self._event_of(item)
            if event is None:
                continue
            haystack = f"{item.get('title', '')} {item.get('body', '')}".casefold()
            for rule in rules:
                if rule["event"] != event:
                    continue
                if rule["keyword"] and rule["keyword"].casefold() not in haystack:
                    continue
                suggestions.append(self._suggestion(rule, item, event))
                if len(suggestions) >= MAX_SUGGESTIONS:
                    return suggestions
        return suggestions

    @staticmethod
    def _suggestion(rule, item, event):
        seed = f"rule:{rule['id']}:{item.get('id')}".encode()
        about = " ".join(str(item.get("title", "")).split())[:80]
        condition = EVENTS[event] + (f" com “{rule['keyword']}”" if rule["keyword"] else "")
        body = (
            f"Regra de sugestão: quando chegar {condition}. Sobre “{about}”, se quiser, envie na "
            f"Conversa: {rule['command']}. Nada foi executado; o comando terá a revisão e a "
            "confirmação de sempre."
        )
        return {
            "id": hashlib.sha256(seed).hexdigest()[:32],
            "title": ("Sugestão: " + rule["command"])[:200],
            "body": body[:2000],
            "kind": "rule_suggestion",
            "rule_id": rule["id"],
            "source_id": str(item.get("id", ""))[:64],
        }


class RoutineCommandsMixin:
    """Conversa grammar for routines, recording, step-by-step runs, rules and the history query.

    Mixed into ``ConversationCommands``; it relies on ``normalize``, ``recognizes``, ``_prepare``,
    ``_seal`` and ``_require`` from there. Recording and runs live only in RAM.
    """

    _ROUTINE_WORD = r"rotina(?:\s+de\s+comandos)?"
    _ROUTINE_CREATE = re.compile(
        r"^(?:crie|criar|salve|salvar)\s+(?:a\s+|uma\s+)?" + _ROUTINE_WORD
        + r"\s+([^:\n]{1,62}?)\s*:\s*(.+)$",
        re.I | re.S,
    )
    _ROUTINE_RECORD = re.compile(
        r"^(?:grave|gravar|comece a gravar|começar a gravar|comecar a gravar)\s+"
        r"(?:a\s+|uma\s+)?" + _ROUTINE_WORD + r"\s+(.{1,62}?)$",
        re.I,
    )
    _ROUTINE_RUN = re.compile(
        r"^(?:rode|rodar|execute|executar|inicie|iniciar)\s+(?:a\s+)?" + _ROUTINE_WORD
        + r"\s+(.{1,62}?)$",
        re.I,
    )
    _ROUTINE_DELETE = re.compile(
        r"^(?:exclua|excluir|apague|apagar|remova|remover)\s+(?:a\s+)?" + _ROUTINE_WORD
        + r"\s+(.{1,62}?)$",
        re.I,
    )
    _RULE_CREATE = re.compile(
        r"^quando\s+(?:chegar|houver|aparecer|vier|vencer)\s+(?:um\s+|uma\s+|o\s+|a\s+)?"
        r"(lembrete|alerta de p[áa]gina|prazo de tarefa|tarefa vencendo|tarefa vencida|"
        r"mensagem (?:do|no) telegram|mudan[çc]a no calend[áa]rio|mudan[çc]a na agenda externa)"
        r"(?:\s+com\s+[\"“]([^\"”\n]{1,60})[\"”])?\s*,?\s*(?:me\s+)?(?:sugira|sugerir|sugere)"
        r"\s*:?\s*(.+)$",
        re.I | re.S,
    )
    _RULE_DELETE = re.compile(
        r"^(?:exclua|excluir|apague|apagar|remova|remover)\s+(?:a\s+)?regra\s+([a-f0-9]{6,32})$",
        re.I,
    )
    _ROUTINE_LIST = frozenset({
        "minhas rotinas de comandos", "rotinas de comandos", "listar rotinas de comandos",
        "liste as rotinas de comandos", "mostre minhas rotinas de comandos",
    })
    _RECORD_STOP = frozenset({
        "parar gravação", "parar gravacao", "pare a gravação", "pare a gravacao",
        "salvar gravação", "salvar gravacao", "encerrar gravação", "encerrar gravacao",
        "terminar gravação", "terminar gravacao",
    })
    _RECORD_CANCEL = frozenset({
        "cancelar gravação", "cancelar gravacao", "descartar gravação", "descartar gravacao",
    })
    _STEP_NEXT = frozenset({
        "próximo passo", "proximo passo", "próximo passo da rotina", "proximo passo da rotina",
        "continuar rotina", "continue a rotina", "seguir rotina",
    })
    _PLAN_APPROVE = frozenset({
        "aprovar plano da rotina", "aprovar o plano da rotina", "confirmar plano da rotina",
        "executar plano da rotina", "executar plano aprovado", "aprovar e executar a rotina",
    })
    _RUN_STOP = frozenset({
        "parar rotina", "pare a rotina", "cancelar rotina", "encerrar rotina", "interromper rotina",
    })
    _RULE_LIST = frozenset({
        "minhas regras", "listar regras", "regras de sugestão", "regras de sugestao",
        "minhas regras de sugestão", "minhas regras de sugestao",
    })
    _HISTORY_READS = frozenset({
        "histórico de execução", "historico de execucao", "histórico de ações",
        "historico de acoes", "o que foi executado", "o que o jarvis executou",
        "histórico de execuções", "historico de execucoes",
    })
    _STEP_BLOCKED = re.compile(
        r"^(?:agende|agendar|programe|programar|desfa[zç]|desfaz|ajuda|comandos\b|sim\b|"
        r"confirmo|pode executar|n[ãa]o\s|quando\s)",
        re.I,
    )
    _EVENT_WORDS = {
        "lembrete": "reminder",
        "alerta de página": "page_alert",
        "alerta de pagina": "page_alert",
        "prazo de tarefa": "task_due",
        "tarefa vencendo": "task_due",
        "tarefa vencida": "task_due",
        "mensagem do telegram": "telegram_message",
        "mensagem no telegram": "telegram_message",
        "mudança no calendário": "calendar_change",
        "mudanca no calendario": "calendar_change",
        "mudança na agenda externa": "calendar_change",
        "mudanca na agenda externa": "calendar_change",
    }

    def _routine_init(self, routines, history):
        self.routines, self.history = routines, history
        self._recording = None  # {"name", "steps", "expires"}
        self._run = None  # {"name", "steps", "index", "expires"}
        self._step_note = None
        if routines is not None and routines.validator is None:
            routines.validator = self.step_allowed

    def _routine_reset(self):
        self._recording, self._run, self._step_note = None, None, None

    # ---- recognition -----------------------------------------------------------------------
    def _flat(self, text):
        return " ".join(self.normalize(text).split()).rstrip(".!? ")

    def is_routine_meta(self, text):
        stripped = self._flat(text)
        query = stripped.casefold()
        sets = (
            self._ROUTINE_LIST, self._RECORD_STOP, self._RECORD_CANCEL, self._STEP_NEXT,
            self._PLAN_APPROVE, self._RUN_STOP, self._RULE_LIST, self._HISTORY_READS,
        )
        patterns = (
            self._ROUTINE_RECORD, self._ROUTINE_RUN, self._ROUTINE_DELETE, self._RULE_DELETE,
        )
        return bool(
            any(query in group for group in sets)
            or self._ROUTINE_CREATE.match(stripped)
            or self._RULE_CREATE.match(stripped)
            or any(pattern.fullmatch(stripped) for pattern in patterns)
        )

    def plan_allows(self, text):
        """A scheduled plan may name a routine to run; no other routine command fits in a plan."""
        return not self.is_routine_meta(text) or bool(self._ROUTINE_RUN.fullmatch(self._flat(text)))

    def step_allowed(self, text):
        """Normalize one routine step or raise: one recognised local command, nothing that
        schedules, undoes, confirms, explains or manages routines."""
        step = _clean_step(self._flat(text) if isinstance(text, str) else text)
        query = step.casefold()
        if (
            self._STEP_BLOCKED.match(step)
            or query in self._UNDO
            or query in self._UNDO_LIST
            or re.search(r"\b(?:" + self._RECURRENCE + r")\b", step, re.I)
            or self.is_routine_meta(step)
            or not self.recognizes(step)
        ):
            raise ValueError(
                f"“{step[:60]}” não pode ser um passo: use um comando local reconhecido, que não "
                "seja agendamento, desfazer, ajuda, confirmação, regra ou outra rotina."
            )
        return step

    # ---- dispatch ----------------------------------------------------------------------------
    def _routine_command(self, text, query, zone):
        """Handle a routine/rule/history command, or return ``None`` for anything else."""
        stripped = " ".join(text.split()).rstrip(".!? ")
        query = stripped.casefold()
        if query in self._HISTORY_READS:
            return self._history_text(zone)
        if query in self._ROUTINE_LIST:
            return self._routine_listing()
        if query in self._RULE_LIST:
            return self._rule_listing()
        if query in self._RECORD_CANCEL:
            had, self._recording = self._recording is not None, None
            if had:
                return "Gravação descartada; nada foi salvo."
            return "Nenhuma gravação em andamento."
        if query in self._RECORD_STOP:
            return self._recording_stop()
        if query in self._RUN_STOP:
            had, self._run = self._run is not None, None
            if had:
                return "Rotina interrompida; nenhum outro passo será preparado."
            return "Nenhuma rotina em andamento."
        if query in self._PLAN_APPROVE:
            return self._approve_plan()
        if query in self._STEP_NEXT:
            return self._next_step(zone)
        match = self._ROUTINE_RECORD.fullmatch(stripped)
        if match:
            return self._recording_start(match[1])
        match = self._ROUTINE_RUN.fullmatch(stripped)
        if match:
            return self._run_start(match[1])
        match = self._ROUTINE_DELETE.fullmatch(stripped)
        if match:
            return self._routine_delete_review(match[1])
        match = self._ROUTINE_CREATE.match(stripped)
        if match:
            steps = [part for part in re.split(r"[;\n]", match[2]) if part.strip()]
            return self._routine_save_review(clean_name(match[1]), steps)
        match = self._RULE_CREATE.match(stripped)
        if match:
            return self._rule_review(match[1], match[2], match[3])
        match = self._RULE_DELETE.fullmatch(stripped)
        if match:
            return self._rule_delete_review(match[1].casefold())
        return None

    def _routine_book(self):
        return self._require("command_routines")

    def _routine_save_review(self, name, steps):
        book = self._routine_book()
        if not MIN_STEPS <= len(steps) <= MAX_STEPS:
            raise ValueError(
                f"Uma rotina tem de {MIN_STEPS} a {MAX_STEPS} comandos, separados por ';'."
            )
        steps = [self.step_allowed(step) for step in steps]
        if book.find_routine(name) is not None:
            raise ValueError("Já existe uma rotina de comandos com este nome.")
        if len(book.routines()) >= MAX_ROUTINES:
            raise ValueError(f"Limite de {MAX_ROUTINES} rotinas de comandos atingido.")
        return self._seal(
            "command_routines",
            "save_routine",
            {"name": name, "steps": steps},
            {
                "operation": "Salvar rotina de comandos",
                "name": name,
                "steps": steps,
                "effect": "Salva só esta lista neste projeto. Nada é executado agora; ao rodar a "
                "rotina, cada passo é preparado quando você pede e tem a revisão e a confirmação "
                "de sempre.",
            },
        )

    def _routine_delete_review(self, name):
        routine = self._routine_book().find_routine(name)
        if routine is None:
            raise ValueError(
                "Rotina de comandos não encontrada. Envie 'minhas rotinas de comandos'."
            )
        return self._seal(
            "command_routines",
            "delete_routine",
            {"routine_id": routine["id"], "expected": fingerprint(routine)},
            {
                "operation": "Excluir rotina de comandos",
                "name": routine["name"],
                "steps": list(routine["steps"]),
            },
        )

    def _rule_review(self, event_text, keyword, command):
        book = self._routine_book()
        folded = "".join(
            c for c in unicodedata.normalize("NFKD", " ".join(event_text.casefold().split()))
            if not unicodedata.combining(c)
        )
        event = next(
            value
            for key, value in self._EVENT_WORDS.items()
            if "".join(c for c in unicodedata.normalize("NFKD", key) if not unicodedata.combining(c)) == folded
        )
        keyword = clean_keyword(keyword)
        command = self.step_allowed(command)
        if len(book.rules()) >= MAX_RULES:
            raise ValueError(f"Limite de {MAX_RULES} regras de sugestão atingido.")
        return self._seal(
            "command_routines",
            "save_rule",
            {"event": event, "keyword": keyword, "command": command},
            {
                "operation": "Criar regra de sugestão por evento",
                "event": EVENTS[event],
                "keyword": keyword or "(qualquer)",
                "command": command,
                "effect": "Quando um item desse tipo estiver na caixa de entrada, aparece ao lado "
                "uma sugestão para você enviar este comando na Conversa. A regra nunca executa "
                "nada.",
            },
        )

    def _rule_delete_review(self, prefix):
        rule = self._routine_book().find_rule(prefix)
        if rule is None:
            raise ValueError("Regra ausente ou ambígua. Envie 'minhas regras' e use o ID.")
        return self._seal(
            "command_routines",
            "delete_rule",
            {"rule_id": rule["id"], "expected": fingerprint(rule)},
            {
                "operation": "Excluir regra de sugestão",
                "event": EVENTS[rule["event"]],
                "keyword": rule["keyword"],
                "command": rule["command"],
            },
        )

    # ---- recording -------------------------------------------------------------------------
    def _recording_start(self, raw_name):
        name = clean_name(raw_name)
        if self._routine_book().find_routine(name) is not None:
            raise ValueError(
                "Já existe uma rotina de comandos com este nome. Escolha outro nome ou exclua a "
                "antiga."
            )
        self._recording = {"name": name, "steps": [], "expires": time.monotonic() + RECORDING_TTL}
        return (
            f"Gravando a rotina “{name}”. Os próximos comandos locais que você enviar (até "
            f"{MAX_STEPS}) entram na gravação e são tratados normalmente, com revisão e "
            "confirmação. Envie 'parar gravação' para revisar e salvar, ou 'cancelar gravação'. "
            "A gravação expira em 15 minutos."
        )

    def _recording_stop(self):
        recording, self._recording = self._recording, None
        if recording is None or recording["expires"] <= time.monotonic():
            return "Nenhuma gravação em andamento (ela expira em 15 minutos)."
        if len(recording["steps"]) < MIN_STEPS:
            return f"A gravação tem menos de {MIN_STEPS} comandos; nada foi salvo."
        return self._routine_save_review(recording["name"], recording["steps"])

    def _record_step(self, text, outcome):
        """While recording, a recognised command that was sent is appended as a step.

        The command itself was handled the usual way (answered or turned into a review card).
        """
        recording = self._recording
        if recording is None:
            return None
        if recording["expires"] <= time.monotonic():
            self._recording = None
            return " A gravação da rotina expirou; nada foi salvo."
        if outcome.get("routing") == "clarification" or self.is_routine_meta(text):
            return None
        try:
            step = self.step_allowed(text)
        except ValueError:
            return " Este comando não entra na gravação da rotina."
        if len(recording["steps"]) >= MAX_STEPS:
            return f" A gravação já tem {MAX_STEPS} comandos; envie 'parar gravação'."
        recording["steps"].append(step)
        return f" Gravado como passo {len(recording['steps'])} da rotina “{recording['name']}”."

    # ---- running -----------------------------------------------------------------------------
    def _run_start(self, name):
        routine = self._routine_book().find_routine(name)
        if routine is None:
            raise ValueError(
                "Rotina de comandos não encontrada. Envie 'minhas rotinas de comandos'."
            )
        replaced = " A rotina anterior em andamento foi interrompida." if self._run else ""
        self._run = {
            "name": routine["name"],
            "steps": list(routine["steps"]),
            "index": 0,
            "expires": time.monotonic() + RUN_TTL,
            "awaiting_approval": True,
            "approved": False,
        }
        rows = "\n".join(f"{index}. {step}" for index, step in enumerate(routine["steps"], 1))
        return (
            f"Plano da rotina “{routine['name']}” ({len(routine['steps'])} passos), nada foi "
            f"executado:\n{rows}\nEnvie 'aprovar plano da rotina' para autorizar o plano visível "
            "uma vez: passos de baixo risco seguem em sequência. Passos de risco param para "
            "confirmação. Ou envie 'próximo passo' para o modo antigo, um passo por vez. "
            "'parar rotina' interrompe."
            + replaced
        )

    def _approve_plan(self):
        run = self._run
        if run is None or run["expires"] <= time.monotonic():
            self._run = None
            return "Nenhuma rotina em andamento. Envie 'rodar rotina NOME'."
        if run.get("approved"):
            return "O plano desta rotina já foi aprovado."
        run["awaiting_approval"] = False
        run["approved"] = True
        run["expires"] = time.monotonic() + RUN_TTL
        return {"approved_plan": True, "name": run["name"], "steps": list(run["steps"])}

    def current_run(self):
        run = self._run
        if run is None or run["expires"] <= time.monotonic():
            self._run = None
            return None
        return run

    def advance_run(self):
        run = self.current_run()
        if run is None:
            return None
        run["index"] += 1
        run["expires"] = time.monotonic() + RUN_TTL
        if run["index"] >= len(run["steps"]):
            finished = dict(run)
            self._run = None
            return finished
        return run

    def stop_run(self):
        self._run = None

    def _next_step(self, zone):
        run = self._run
        if run is None or run["expires"] <= time.monotonic():
            self._run = None
            return "Nenhuma rotina em andamento. Envie 'rodar rotina NOME'."
        index, total = run["index"], len(run["steps"])
        step = run["steps"][index]
        run["index"] += 1
        run["expires"] = time.monotonic() + RUN_TTL
        finished = run["index"] >= total
        if finished:
            self._run = None
        where = f"Passo {index + 1} de {total} da rotina “{run['name']}” ({step})"
        after = " Era o último passo; a rotina terminou." if finished else (
            " Depois, envie 'próximo passo'."
        )
        try:
            result = self._prepare(self.step_allowed(step), zone)
        except (ValueError, TypeError, OSError, KeyError, OverflowError) as exc:
            return f"{where}: não preparado — {str(exc)[:300]} Nada foi executado.{after}"
        if isinstance(result, str):
            return f"{where}:\n{result}{after}"
        self._step_note = (
            f"{where}: preparei uma proposta para revisão. Nada foi executado. Confirme no "
            f"cartão; 'sim' não confirma.{after}"
        )
        return result

    # ---- listings --------------------------------------------------------------------------
    def _routine_listing(self):
        routines = self._routine_book().routines()
        recording = ""
        if self._recording and self._recording["expires"] > time.monotonic():
            recording = (
                f"\nGravando agora: “{self._recording['name']}” "
                f"({len(self._recording['steps'])} passo(s))."
            )
        if not routines:
            return "Consulta local, sem alterações: nenhuma rotina de comandos neste projeto." + (
                recording
            )
        rows = [f"• {item['name']}: " + "; ".join(item["steps"]) for item in routines]
        listing = "\n".join(rows)
        return f"Consulta local, sem alterações. Rotinas de comandos:\n{listing}{recording}"

    def _rule_listing(self):
        rules = self._routine_book().rules()
        if not rules:
            return "Consulta local, sem alterações: nenhuma regra de sugestão neste projeto."
        rows = []
        for item in rules:
            keyword = f" com “{item['keyword']}”" if item["keyword"] else ""
            rows.append(
                f"• Quando chegar {EVENTS[item['event']]}{keyword}, sugerir “{item['command']}”"
                f" · ID {item['id'][:8]}"
            )
        return (
            "Consulta local, sem alterações. Regras de sugestão (só sugerem, nunca executam):\n"
            + "\n".join(rows)
        )

    def _history_text(self, zone):
        if self.history is None:
            raise ValueError("Histórico de execução indisponível.")
        from .execution_history import conversation_text

        return conversation_text(self.history(7, zone if isinstance(zone, str) and zone else "UTC"))

    # ---- undo of a saved routine or rule -----------------------------------------------------
    def _routine_inverse(self, value, receipt):
        if value["capability"] != "command_routines" or self.routines is None:
            return None
        key = {"save_routine": "routine_id", "save_rule": "rule_id"}.get(value["action"])
        if key is None:
            return None
        identifier = receipt.evidence.get(key)
        items = self.routines.routines() if key == "routine_id" else self.routines.rules()
        item = next((entry for entry in items if entry["id"] == identifier), None)
        if item is None:
            return None
        routine = key == "routine_id"
        return {
            "kind": "routine" if routine else "rule",
            "id": identifier,
            "expected": fingerprint(item),
            "label": "excluir a rotina de comandos que você acabou de salvar"
            if routine
            else "excluir a regra de sugestão que você acabou de criar",
        }

    def _routine_undo_review(self, entry, label, marker):
        book = self._routine_book()
        routine = entry["kind"] == "routine"
        items = book.routines() if routine else book.rules()
        item = next((value for value in items if value["id"] == entry["id"]), None)
        if item is None or fingerprint(item) != entry["expected"]:
            raise ValueError("A rotina ou regra mudou ou já foi excluída; nada foi desfeito.")
        if routine:
            parameters = {"routine_id": item["id"], "expected": entry["expected"]}
            display = {
                "operation": "Excluir rotina de comandos",
                "name": item["name"],
                "steps": list(item["steps"]),
                "undo": label,
            }
            return self._seal(
                "command_routines", "delete_routine", parameters, display, extra=marker
            )
        parameters = {"rule_id": item["id"], "expected": entry["expected"]}
        display = {
            "operation": "Excluir regra de sugestão",
            "event": EVENTS[item["event"]],
            "keyword": item["keyword"],
            "command": item["command"],
            "undo": label,
        }
        return self._seal("command_routines", "delete_rule", parameters, display, extra=marker)
