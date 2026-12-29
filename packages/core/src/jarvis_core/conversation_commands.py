"""Bounded native grammar: only direct user text becomes a sealed local review."""

import hashlib
import json
import re
import secrets
import time
from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .capabilities import CapabilityState
from .command_routines import RoutineCommandsMixin
from .panel_undo import PanelUndoMixin
from .desktop_more import BROWSERS, CLOSABLE_PACKAGED, url_argument
from .desktop import APPS, CLIPBOARD_MAX, CLOSABLE, FOLDERS, POWER_DELAYS, SITES, SLEEP_DELAY, site_url
from .receipts import EffectState, ExecutionReceipt
from .media import youtube_video_id
from .system_info import format_report
from .turns import ActionProposal


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class ConversationCommands(PanelUndoMixin, RoutineCommandsMixin):
    _WRITES = re.compile(
        r"^(?:(?:crie|criar|adicione|adicionar|agende|agendar|defina|definir|novo)\s+"
        r"(?:uma?\s+)?(?:nota|tarefa|compromisso|lembrete)\b|"
        r"lembrete(?:\s+(?:para|de))?\b|"
        r"anote\b|anotar\b|lembre[- ]me\b|me lembre\b|"
        r"(?:conclua|concluir|exclua|excluir|apague|apagar)\s+(?:a\s+)?(?:tarefa|nota)\b|"
        r"(?:cancele|cancelar|adie|adiar|reagende|reagendar|retome|retomar)\s+(?:o\s+)?compromisso\b)",
        re.I,
    )
    _RECURRENCE = (
        r"todo dia|dias úteis|dias uteis|toda segunda|toda terça|toda terca|toda quarta|"
        r"toda quinta|toda sexta|todo sábado|todo sabado|todo domingo"
    )
    _PLAN = re.compile(
        r"^(?:agende|agendar|programe|programar)\s+(?:para\s+)?(" + _RECURRENCE + r")\s+[àa]s\s+"
        r"(\d{2}:\d{2})\s*[:,\-–]?\s*(.+)$",
        re.I | re.S,
    )
    _PLAN_BLOCKED = re.compile(
        r"^(?:agende|agendar|programe|programar|desfa[zç]|desfaz|ajuda|comandos|sim\b|confirmo|"
        r"pode executar|lembre[- ]me|me lembre|lembrete\b|"
        r"(?:crie|criar|adicione|adicionar|defina|definir|novo)\s+(?:um\s+)?(?:timer|lembrete)|"
        r"(?:crie|criar|adicione|adicionar|cancele|cancelar|adie|adiar|reagende|reagendar|retome|"
        r"retomar)\s+(?:um\s+|o\s+)?compromisso)",
        re.I,
    )
    _MEDIA = re.compile(
        r"^(?:(?:defina|definir|ajuste|ajustar|coloque|colocar|aumente|aumentar|suba|subir|"
        r"diminua|diminuir|abaixe|abaixar|baixe|baixar|reduza|reduzir)\s+(?:o\s+)?volume\b|"
        r"(?:silencie|silenciar|mute|mutar)\s+(?:o\s+)?(?:som|áudio|audio|volume)\b|"
        r"(?:desmute|desmutar|ative|ativar|reative|reativar)\s+(?:o\s+)?(?:som|áudio|audio)\b|"
        r"(?:pause|pausar|retome|retomar|continue|continuar|alterne|alternar)\s+(?:a\s+)?"
        r"(?:música|musica|mídia|midia|reprodução|reproducao)\b|"
        r"(?:pr[óo]xima|pule|pular|volte|voltar)\s+(?:a\s+)?(?:faixa|música|musica)\b|"
        r"(?:faixa|música|musica)\s+anterior\b|"
        r"(?:toque|tocar|reproduza|reproduzir)\s+(?:[ao]\s+)?"
        r"(?:música|musica|vídeo|video|mídia|midia|reprodução|reproducao)\b|"
        r"(?:toque|tocar|reproduza|reproduzir)\s+[^\n]+\s+no\s+youtube[.!? ]*$)",
        re.I,
    )
    _DESKTOP = re.compile(
        r"^(?:abra|abrir)\s+(?:[ao]\s+)?"
        r"(?:pasta|site|aplicativo|app|programa|[úu]ltimo\s+download)\b",
        re.I,
    )
    # Phase 15.6: open an app by its exact name in the Start menu.
    _START = re.compile(
        r"^(?:abra|abrir)\s+(?:no|do|pelo)\s+menu\s+iniciar\s+(?:[ao]\s+)?(.+?)[.!? ]*$"
        r"|^(?:abra|abrir)\s+(?:[ao]\s+)?(.+?)\s+(?:pelo|do|no)\s+menu\s+iniciar[.!? ]*$",
        re.I,
    )
    _BROWSER_SITE = re.compile(
        r"^(?:abra|abrir)\s+(?:[ao]\s+)?site\s+(?:d[aeo]\s+)?(.+?)\s+(?:no|com\s+o|pelo)\s+"
        r"(chrome|edge|firefox|brave|opera)[.!? ]*$",
        re.I,
    )
    _CLOSE = re.compile(
        r"^(?:feche|fechar)\s+(?:[ao]\s+)?(?:aplicativo|app|programa)\s+(?:d[aeo]\s+)?([^\n]+?)[.!? ]*$",
        re.I,
    )
    _BRIGHTNESS = re.compile(
        r"(?:defina|definir|ajuste|ajustar|coloque|colocar)\s+(?:o\s+)?brilho(?:\s+da\s+tela)?\s+"
        r"(?:para|em|a)\s+(\d{1,3})\s*(?:%|por cento)?",
        re.I,
    )
    _CLIPBOARD_SET = re.compile(
        r"(?:copie|copiar)\s+(?:para\s+a\s+)?[áa]rea\s+de\s+transfer[êe]ncia\s*:\s*(.+)", re.I | re.S
    )
    _CLIPBOARD_CLEAR = re.compile(
        r"(?:limpe|limpar|esvazie|esvaziar)\s+(?:a\s+)?[áa]rea\s+de\s+transfer[êe]ncia", re.I
    )
    _SCREEN = (
        (
            re.compile(
                r"(?:tire|tirar|faça|faca|fazer)\s+(?:uma?\s+)?(?:print|screenshot|captura)"
                r"(?:\s+d[ae]\s+tela)?|(?:capture|capturar)\s+(?:a\s+)?tela|"
                r"captura\s+de\s+tela|print\s+da\s+tela"
            ),
            "screenshot",
        ),
        (
            re.compile(r"(?:bloqueie|bloquear|trave|travar)\s+(?:[ao]\s+)?(?:tela|computador|pc)"),
            "lock_screen",
        ),
        (
            re.compile(r"(?:esvazie|esvaziar|limpe|limpar)\s+(?:a\s+)?lixeira"),
            "empty_trash",
        ),
        (
            re.compile(
                r"(?:desligue|desligar)\s+(?:o\s+)?(?:computador|pc|notebook|laptop)"
            ),
            "shutdown",
        ),
        (
            re.compile(
                r"(?:reinicie|reiniciar)\s+(?:o\s+)?(?:computador|pc|notebook|laptop)"
            ),
            "restart",
        ),
        (
            re.compile(
                r"(?:hiberne|hibernar)\s+(?:o\s+)?(?:computador|pc|notebook|laptop)"
            ),
            "hibernate",
        ),
        (
            re.compile(
                r"(?:suspenda|suspender)\s+(?:o\s+)?(?:computador|pc|notebook|laptop)"
            ),
            "suspend",
        ),
        (
            re.compile(
                r"(?:cancele|cancelar)\s+(?:o\s+)?"
                r"(?:desligamento|rein[ií]cio|desligar|reiniciar)(?:\s+do\s+(?:computador|pc))?"
            ),
            "cancel_shutdown",
        ),
    )
    _UNDO = frozenset(
        f"{verb}{rest}"
        for verb in ("desfazer", "desfaz", "desfaça", "desfaca")
        for rest in (
            "",
            " isso",
            " a última ação",
            " a ultima acao",
            " última ação",
            " ultima acao",
            " o último comando",
            " o ultimo comando",
        )
    )
    UNDO_TTL = 900
    UNDO_DEPTH = 5
    _NOTHING_TO_UNDO = (
        "Não há ação recente para desfazer. Só reverto as últimas ações (até 5) confirmadas de nota "
        "ou tarefa (criada, concluída ou excluída, por comando ou pelos painéis Notas e Tarefas), "
        "lembrete, volume, som ou rotina de comandos/regra criada por comando nesta sessão, "
        "ou compromisso, rotina, exclusão da memória ou reunião alterados pelos painéis, "
        "em até 15 minutos cada."
    )
    _UNDO_LIST = frozenset(
        {
            "o que posso desfazer",
            "o que dá para desfazer",
            "o que da para desfazer",
            "lista de desfazer",
            "histórico de desfazer",
            "historico de desfazer",
        }
    )
    _MEDIA_READS = {"qual o volume", "qual é o volume", "qual e o volume", "volume atual"}
    _SYSTEM_READS = {
        "uso de cpu": "cpu",
        "uso da cpu": "cpu",
        "uso do processador": "cpu",
        "uso de memória": "memory",
        "uso de memoria": "memory",
        "uso da memória": "memory",
        "uso da memoria": "memory",
        "memória ram": "memory",
        "memoria ram": "memory",
        "espaço em disco": "disk",
        "espaco em disco": "disk",
        "espaço livre em disco": "disk",
        "espaco livre em disco": "disk",
        "informações do sistema": "system",
        "informacoes do sistema": "system",
        "status do sistema": "system",
        "alertas do sistema": "alerts",
        "alertas de recursos": "alerts",
        "alerta de recursos": "alerts",
        "alertas de cpu e ram": "alerts",
        "alertas de cpu e memória": "alerts",
        "alertas de cpu e memoria": "alerts",
        "verificar alertas": "alerts",
        "verificar alertas do sistema": "alerts",
    }
    # Timer shortcut: rewritten to the reviewed agenda reminder, never a new effect.
    _TIMER = re.compile(
        r"(?:(?:crie|criar|inicie|iniciar|coloque|colocar|defina|definir)\s+(?:um\s+)?"
        r"(?:timer|temporizador|cron[ôo]metro)\s+(?:(?:de|para|em)\s+)?|"
        r"(?:timer|temporizador)\s+(?:de\s+)?)"
        r"(\d+)\s+(segundos?|minutos?|horas?)",
        re.I,
    )
    _SPOKEN_NUMBERS = {
        "zero": 0,
        "um": 1,
        "uma": 1,
        "dois": 2,
        "duas": 2,
        "três": 3,
        "tres": 3,
        "quatro": 4,
        "cinco": 5,
        "seis": 6,
        "sete": 7,
        "oito": 8,
        "nove": 9,
        "dez": 10,
        "onze": 11,
        "doze": 12,
        "treze": 13,
        "quatorze": 14,
        "catorze": 14,
        "quinze": 15,
        "dezesseis": 16,
        "dezessete": 17,
        "dezoito": 18,
        "dezenove": 19,
        "vinte": 20,
        "vinte e um": 21,
        "vinte e cinco": 25,
        "trinta": 30,
        "quarenta": 40,
        "quarenta e cinco": 45,
        "cinquenta": 50,
        "sessenta": 60,
        "noventa": 90,
        "cem": 100,
    }
    _SPOKEN_HOURS = {
        **{k: v for k, v in _SPOKEN_NUMBERS.items() if 0 <= v <= 23},
        "zero": 0,
        "meia-noite": 0,
        "meia noite": 0,
        "meio-dia": 12,
        "meio dia": 12,
    }
    _AGENT_READS = frozenset(
        {"status dos agentes", "agentes ativos", "listar agentes", "meus agentes"}
    )
    _PROACTIVE_READS = frozenset(
        {"monitor de logs", "saúde dos logs", "saude dos logs", "sugestões proativas", "sugestoes proativas"}
    )
    _OBSERVABILITY_READS = frozenset(
        {
            "observabilidade", "observabilidade do jarvis", "latência do turno", "latencia do turno",
            "latência por etapa", "latencia por etapa", "disjuntores", "estado dos disjuntores",
            "registro do jarvis", "log do jarvis", "eventos do jarvis",
        }
    )
    _COGNITION_READS = frozenset(
        {
            "índice de integração", "indice de integracao", "estado operacional", "reflexões",
            "reflexoes", "reflexões do jarvis", "reflexoes do jarvis", "como você está", "como voce esta",
        }
    )
    _PLUGIN_READS = frozenset({"listar plugins", "liste os plugins", "meus plugins", "quais plugins tenho"})
    _PLUGIN_INFO = re.compile(
        r"^(?:quais(?:\s+s[ãa]o\s+os)?\s+comandos(?:\s+tem(?:\s+o)?)?|comandos|detalhes)\s+"
        r"(?:d[oe]\s+)?plugin\s+([a-z][a-z0-9_]{0,39})\s*[.!?]*$",
        re.I,
    )
    _PLUGIN_RUN = re.compile(
        r"^(?:execute|executar|rode|rodar|use|usar)\s+(?:o\s+)?plugin\s+([a-z][a-z0-9_]{0,39})\s+"
        r"([a-z][a-z0-9_]{0,39})((?:\s+[a-z][a-z0-9_]*=(?:\"[^\"\n]*\"|[^\s\"]+))*)\s*[.!?]*$",
        re.I,
    )
    _PLUGIN_ARG = re.compile(r"([a-z][a-z0-9_]*)=(?:\"([^\"\n]*)\"|([^\s\"]+))", re.I)
    _SPOKEN_PLUGIN_PATTERNS = (
        re.compile(
            r"^(?:execute|executar|rode|rodar|use|usar|acione|acionar|chame|chamar)\s+"
            r"(?:o\s+)?plugin\s+([a-z][a-z0-9_]{0,39})\s+(?:no\s+|com\s+o\s+)?comando\s+"
            r"([a-z][a-z0-9_]{0,39})(?:\s+com\s+(.+?))?\s*[.!?]*$",
            re.I | re.S,
        ),
        re.compile(
            r"^(?:execute|executar|rode|rodar|use|usar|acione|acionar|chame|chamar)\s+"
            r"(?:o\s+)?comando\s+([a-z][a-z0-9_]{0,39})\s+do\s+plugin\s+"
            r"([a-z][a-z0-9_]{0,39})(?:\s+com\s+(.+?))?\s*[.!?]*$",
            re.I | re.S,
        ),
        re.compile(
            r"^(?:execute|executar|rode|rodar|use|usar|acione|acionar|chame|chamar)\s+"
            r"(?:o\s+)?plugin\s+([a-z][a-z0-9_]{0,39})\s+"
            r"([a-z][a-z0-9_]{0,39})\s+com\s+(.+?)\s*[.!?]*$",
            re.I | re.S,
        ),
    )
    _SESSION_READS = {
        "sessões de mídia",
        "sessoes de midia",
        "listar sessões de mídia",
        "listar sessoes de midia",
        "o que está tocando",
        "o que esta tocando",
    }
    _PLAYBACK = (
        (r"(?:pause|pausar)\s+(?:a\s+)?(?:música|musica|mídia|midia|reprodução|reproducao)", "pause"),
        (
            r"(?:retome|retomar|continue|continuar|toque|tocar|reproduza|reproduzir)\s+"
            r"(?:a\s+)?(?:música|musica|mídia|midia|reprodução|reproducao)",
            "play",
        ),
        (r"(?:pr[óo]xima|pule|pular)\s+(?:a\s+)?(?:faixa|música|musica)", "next"),
        (
            r"(?:faixa|música|musica)\s+anterior|"
            r"(?:volte|voltar)\s+(?:a\s+)?(?:faixa|música|musica)",
            "previous",
        ),
    )
    _PLAYBACK_LABELS = {
        "pause": ("Pausar a sessão de mídia", "play_pause", "Paused", "pausada"),
        "play": ("Retomar a sessão de mídia", "play_pause", "Playing", "em reprodução"),
        "next": ("Próxima faixa na sessão de mídia", "next", None, ""),
        "previous": ("Faixa anterior na sessão de mídia", "previous", None, ""),
    }
    _READS = {
        "minhas tarefas": "tasks",
        "listar tarefas": "tasks",
        "mostre minhas tarefas": "tasks",
        "tarefas abertas": "open",
        "tarefas concluídas": "completed",
        "tarefas concluidas": "completed",
        "minhas notas": "notes",
        "listar notas": "notes",
        "mostre minhas notas": "notes",
        "minha agenda": "agenda",
        "listar compromissos": "agenda",
        "mostre meus compromissos": "agenda",
    }
    HELP = (
        "Comandos locais: anote sua ideia; crie uma tarefa para estudar Rust amanhã; "
        "lembre-me de beber água em 20 minutos; minhas tarefas; minhas notas; minha agenda; "
        "buscar notas sobre assunto; buscar tarefas sobre assunto; abrir nota ID; "
        "conclua tarefa nome exato ou ID; exclua tarefa nome exato ou ID; exclua nota ID. "
        "Compromissos também aceitam criar/cancelar/adiar/reagendar/retomar compromisso. "
        "Volume e mídia (Windows): qual o volume; defina o volume para 40; aumente o volume; "
        "diminua o volume em 5; silencie o som; ative o som; sessões de mídia; pausar música; "
        "retomar música; próxima faixa; faixa anterior; pausar música em spotify; "
        "alternar reprodução; tocar música nome da faixa. "
        "Diagnóstico local: uso de cpu; uso de memória; espaço em disco; informações do sistema; "
        "alertas do sistema. "
        "Temporizador (lembrete da agenda): criar timer 5 minutos. "
        "Plano agendado (lembrete recorrente de um comando, que ainda exige revisão e "
        "confirmação quando você o enviar): agende todo dia às 08:00 minhas tarefas; "
        "agende toda segunda às 09:00 abrir pasta downloads. "
        "Desfazer: desfazer a última ação (nota, tarefa, lembrete, volume ou som criados ou "
        "alterados, tarefa concluída, ou nota/tarefa simples excluída, por comando nesta sessão, em até 15 minutos cada; guardo "
        "as últimas 5, da mais recente para a mais antiga), sempre com revisão; "
        "o que posso desfazer (lista, sem alterar nada). Ações dos painéis Notas e Tarefas "
        "(criar, concluir, excluir), Agenda (criar, cancelar, reagendar, adiar), Rotinas "
        "(criar, excluir), Memória (excluir do índice) e Reuniões (salvar, renomear locutores) "
        "também entram nessa lista. "
        "Rotinas de comandos: crie a rotina manhã: minhas tarefas; minha agenda; gravar rotina nome "
        "(depois parar gravação); rodar rotina nome e próximo passo (um passo revisado por vez); "
        "minhas rotinas de comandos; exclua a rotina nome. "
        "Regras que só sugerem na caixa de entrada: quando chegar lembrete com \"água\" sugira minhas tarefas; "
        "minhas regras; exclua regra ID. "
        "Histórico: histórico de execução (somente leitura). "
        "Observabilidade: observabilidade, latência do turno ou estado dos disjuntores (somente leitura). "
        "Indicadores: índice de integração, estado operacional ou reflexões (heurística de uso, somente leitura). "
        "Plugins (aprovados em Sistema → Plugins): listar plugins; comandos do plugin nome; executar plugin nome comando chave=valor (texto com espaços entre aspas) ou por frase falada (executar plugin nome comando cmd com param valor); exige confirmação por clique. "
        "Energia (Windows): desligar o computador (60 s de prazo); reiniciar o computador (60 s); hibernar o computador (3 s, sem cancelar); suspender o computador (3 s, sem cancelar); "
        "cancelar desligamento. "
        "Lixeira (Windows): esvaziar a lixeira (mostra a contagem; apaga em definitivo). "
        "Fechar (Windows): fechar aplicativo chrome; fechar aplicativo bloco de notas; "
        "fechar aplicativo edge (pedido gracioso, nunca à força). "
        "Abrir (Windows): abrir pasta downloads; abrir último download; abrir site github; "
        "abrir site exemplo.com; abrir site github no firefox; abrir no menu iniciar Spotify; "
        "abrir aplicativo calculadora; fechar aplicativo calculadora; tirar print; bloquear tela; defina o brilho para 40; "
        "copie para a área de transferência: texto; limpar a área de transferência. "
        "Uma ação por mensagem, sempre revisar e confirmar. Datas relativas usam o fuso informado. "
        "Use títulos entre aspas se palavras como 'amanhã' fizerem parte do título."
    )

    def __init__(
        self,
        workspace,
        capabilities,
        notes,
        tasks,
        agenda,
        *,
        clock=time.time,
        media=None,
        desktop=None,
        system=None,
        plugins=None,
        agents=None,
        proactive=None,
        routines=None,
        history=None,
        observability=None,
        cognition=None,
        panel_routines=None,
        memory=None,
        meetings=None,
    ):
        self.project_id = workspace.name
        self.capabilities, self.notes, self.tasks, self.agenda = capabilities, notes, tasks, agenda
        self.media, self.desktop, self.system = media, desktop, system
        self.plugins, self.agents, self.proactive = plugins, agents, proactive
        self.observability = observability
        self.cognition = cognition
        # RAM only. ``_undo`` is the newest confirmed, reversible command; ``_undo_below`` holds up to
        # ``UNDO_DEPTH - 1`` older ones (oldest first). An irreversible command clears both.
        self._undo = None
        self._undo_below = []
        self.clock, self._pending = clock, {}
        self._routine_init(routines, history)
        self._panel_init(panel_routines, memory, meetings)

    @staticmethod
    def normalize(text):
        text = re.sub(r"^\s*jarvis[,\s]+", "", text, flags=re.I).strip()
        return re.sub(r"^por favor[,\s]+", "", text, flags=re.I).strip()

    @classmethod
    def _spoken_int(cls, token):
        cleaned = " ".join(token.strip().casefold().split())
        if re.fullmatch(r"-?\d{1,16}", cleaned):
            return int(cleaned)
        if cleaned.startswith("menos "):
            rest = cleaned[6:].strip()
            if rest in cls._SPOKEN_NUMBERS:
                return -cls._SPOKEN_NUMBERS[rest]
        if cleaned in cls._SPOKEN_NUMBERS:
            return cls._SPOKEN_NUMBERS[cleaned]
        return None

    @classmethod
    def _normalize_timer_text(cls, text):
        query = text.casefold().rstrip(".!? ")
        if cls._TIMER.fullmatch(query):
            return query
        prefix = (
            r"(?:(?:crie|criar|inicie|iniciar|coloque|colocar|defina|definir)\s+(?:um\s+)?"
            r"(?:timer|temporizador|cron[ôo]metro)\s+(?:(?:de|para|em)\s+)?|"
            r"(?:timer|temporizador)\s+(?:de\s+)?)"
        )
        special = re.fullmatch(prefix + r"(meia hora|um quarto de hora|uma hora e meia)", query)
        if special:
            mins = {
                "meia hora": 30,
                "um quarto de hora": 15,
                "uma hora e meia": 90,
            }[special[1]]
            return f"criar timer {mins} minutos"
        spoken = re.fullmatch(
            prefix + r"(\d+|[a-zçãõ]+(?:\s+e\s+[a-zçãõ]+)?)\s+(segundos?|minutos?|horas?)",
            query,
        )
        if not spoken:
            return None
        amount = cls._spoken_int(spoken[1])
        if amount is None or amount <= 0:
            return None
        return f"criar timer {amount} {spoken[2]}"

    @classmethod
    def _normalize_spoken_reminder(cls, command):
        """Normalize spoken pt-BR relative durations and clock times into Agenda syntax."""
        cmd = command.strip().rstrip(".!? ")
        # Rewrite spoken relative phrases: "daqui a quinze minutos", "em meia hora", etc.
        rel_words = re.search(
            r"\s+(?:daqui a|em)\s+(uma hora e meia|meia hora|um quarto de hora)\s*$",
            cmd,
            re.I,
        )
        if rel_words:
            mins = {
                "uma hora e meia": 90,
                "meia hora": 30,
                "um quarto de hora": 15,
            }[rel_words[1].casefold()]
            cmd = cmd[: rel_words.start()] + f" em {mins} minutos"
        else:
            rel_num = re.search(
                r"\s+(?:daqui a|em)\s+(\d+|[a-zçãõ]+(?:\s+e\s+[a-zçãõ]+)?)\s+"
                r"(segundos?|minutos?|horas?)\s*$",
                cmd,
                re.I,
            )
            if rel_num:
                val = cls._spoken_int(rel_num[1])
                if val is not None and val > 0:
                    cmd = cmd[: rel_num.start()] + f" em {val} {rel_num[2].casefold()}"

        # Rewrite spoken clock expressions at suffix: "ao meio-dia", "às 9 horas", "às nove e meia".
        cmd = re.sub(r"\s+ao\s+meio[- ]dia\s*$", " às 12:00", cmd, flags=re.I)
        cmd = re.sub(r"\s+[àa]\s+meia[- ]noite\s*$", " às 00:00", cmd, flags=re.I)
        hm = re.search(
            r"\s+[àa]s\s+(\d{1,2})\s*(?:h|horas?)(?:\s+e\s+(\d{1,2})(?:\s+minutos?)?|"
            r"(\d{2}))?\s*$",
            cmd,
            re.I,
        )
        if hm:
            hour = int(hm[1])
            minute = int(hm[2] or hm[3] or 0)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                cmd = cmd[: hm.start()] + f" às {hour:02d}:{minute:02d}"
                return cmd
        spoken_hm = re.search(
            r"\s+[àa]s\s+([a-zçãõ]+(?:\s+e\s+[a-zçãõ]+)?)\s+e\s+"
            r"(meia|quinze|trinta|quarenta e cinco)\s*(?:minutos?)?\s*$",
            cmd,
            re.I,
        )
        if spoken_hm:
            hour = cls._spoken_hours_val(spoken_hm[1])
            minute = {"meia": 30, "quinze": 15, "trinta": 30, "quarenta e cinco": 45}[
                spoken_hm[2].casefold()
            ]
            if hour is not None:
                return cmd[: spoken_hm.start()] + f" às {hour:02d}:{minute:02d}"
        spoken_h = re.search(
            r"\s+[àa]s\s+([a-zçãõ]+)\s*(?:horas?)?\s*$",
            cmd,
            re.I,
        )
        if spoken_h:
            hour = cls._spoken_hours_val(spoken_h[1])
            if hour is not None:
                return cmd[: spoken_h.start()] + f" às {hour:02d}:00"
        return cmd

    @classmethod
    def _spoken_hours_val(cls, token):
        key = " ".join(token.strip().casefold().split())
        if re.fullmatch(r"\d{1,2}", key):
            val = int(key)
            return val if 0 <= val <= 23 else None
        val = cls._SPOKEN_HOURS.get(key)
        return val if val is not None and 0 <= val <= 23 else None

    @classmethod
    def _match_spoken_plugin(cls, text):
        stripped = text.strip()
        if not stripped or cls._PLUGIN_RUN.match(stripped):
            return None
        for idx, pattern in enumerate(cls._SPOKEN_PLUGIN_PATTERNS):
            match = pattern.match(stripped)
            if match:
                if idx == 1:
                    return match[2].casefold(), match[1].casefold(), (match[3] or "").strip()
                return match[1].casefold(), match[2].casefold(), (match[3] or "").strip()
        return None

    def recognizes(self, text):
        if not isinstance(text, str):
            return False
        text = self.normalize(text)
        query = text.casefold().rstrip(".!? ")
        text = re.sub(r"^(?:(?:não|nao)\s+)+", "", text, flags=re.I)
        query = text.casefold().rstrip(".!? ")
        return bool(
            self._WRITES.match(text)
            or self._PLAN.match(text)
            or self._MEDIA.match(text)
            or self._DESKTOP.match(text)
            or self._CLOSE.match(text)
            or self._START.match(text)
            or self._known_target(text) is not None
            or self._screen_action(text) is not None
            or query in self._READS
            or query in self._MEDIA_READS
            or query in self._SYSTEM_READS
            or query in self._UNDO
            or query in self._UNDO_LIST
            or self._normalize_timer_text(text) is not None
            or query in self._SESSION_READS
            or query in self._PLUGIN_READS
            or query in self._AGENT_READS
            or query in self._PROACTIVE_READS
            or query in self._OBSERVABILITY_READS
            or query in self._COGNITION_READS
            or self.is_routine_meta(text)
            or self._PLUGIN_INFO.match(text.strip()) is not None
            or self._PLUGIN_RUN.match(text.strip()) is not None
            or self._match_spoken_plugin(text) is not None
            or query in {"ajuda comandos", "comandos locais", "sim", "confirmo", "pode executar"}
            or re.match(
                r"^(?:buscar|busque) (?:notas|tarefas)\b|^(?:abrir|abra) nota\b", text, re.I
            )
        )

    def _require(self, capability):
        service = {
            "notes": self.notes,
            "tasks": self.tasks,
            "agenda": self.agenda,
            "media": self.media,
            "desktop": self.desktop,
            "system_info": self.system,
            "plugins": self.plugins,
            "command_routines": self.routines,
            "routines": self.panel_routines,
            "memory_exclusions": self.memory_inclusion,
            "meetings": self.meetings,
        }[capability]
        published = {"memory_exclusions": "memory"}.get(capability, capability)
        if (
            service is None
            or self.capabilities.status(published).state is not CapabilityState.READY
        ):
            raise ValueError("Recurso local indisponível. Nenhuma ação foi executada.")
        return service

    def _today(self, zone):
        if not isinstance(zone, str) or len(zone) > 100:
            raise ValueError("Informe um fuso IANA para interpretar a data.")
        try:
            return datetime.fromtimestamp(self.clock(), ZoneInfo(zone)).date()
        except (ValueError, KeyError) as exc:
            raise ValueError("Fuso IANA inválido. Confira o fuso visível na conversa.") from exc

    def _date(self, text, zone):
        value = (
            re.sub(r"^(?:para|até|ate)\s+", "", text.strip(), flags=re.I).casefold().rstrip(".!? ")
        )
        relative = {
            "hoje": 0,
            "amanhã": 1,
            "amanha": 1,
            "depois de amanhã": 2,
            "depois de amanha": 2,
        }
        if value in relative:
            return (self._today(zone) + timedelta(days=relative[value])).isoformat()
        days = re.fullmatch(r"em (\d{1,3}) dias?", value)
        if days:
            if not 1 <= int(days[1]) <= 366:
                raise ValueError("Prazo relativo entre 1 e 366 dias.")
            return (self._today(zone) + timedelta(days=int(days[1]))).isoformat()
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
            if re.fullmatch(r"\d{2}/\d{2}/\d{4}", value):
                return datetime.strptime(value, "%d/%m/%Y").date().isoformat()
        except ValueError as exc:
            raise ValueError("Data inválida. Use AAAA-MM-DD ou DD/MM/AAAA.") from exc
        raise ValueError(
            "Prazo não reconhecido. Use amanhã, hoje, em N dias ou uma data explícita, sem horário."
        )

    def _task_fields(self, body, zone):
        body = body.strip()
        if "\n" in body or re.search(
            r"(?:;|\be\b)\s*(?:crie|criar|anote|exclua|apague)\b", body, re.I
        ):
            raise ValueError("Uma tarefa por mensagem. Separe os pedidos antes de revisar.")
        quoted = re.fullmatch(r'"([^"\n]+)"(?:\s+(.+))?', body, re.S)
        if quoted:
            title, due = quoted[1], self._date(quoted[2], zone) if quoted[2] else None
        else:
            match = re.search(
                r"\s+((?:(?:para|até|ate)\s+)?(?:depois de amanh[ãa]|amanh[ãa]|hoje|"
                r"\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})[.!?]*|em \d{1,3} dias?[.!?]*)$",
                body,
                re.I,
            )
            title, due = (
                (body[: match.start()].strip(), self._date(match[1], zone))
                if match
                else (body, None)
            )
            if not match and re.search(
                r"\b(amanh[ãa]|hoje|ontem|às|as \d|para \d|em \d)\b", body, re.I
            ):
                raise ValueError(
                    "Prazo incompleto/ambíguo. Informe data no fim ou título literal entre aspas."
                )
        if not title or len(title) > 500:
            raise ValueError("Informe um título de tarefa de até 500 caracteres.")
        return {"title": title, "due_date": due, "assignee": ""}

    def _media(self, text):
        """Map one direct phrase to an exact, already resolved media action."""
        query = text.casefold().rstrip(".!? ")
        absolute = re.fullmatch(
            r"(?:defina|definir|ajuste|ajustar|coloque|colocar)\s+(?:o\s+)?volume\s+"
            r"(?:em|para|a)\s+(\d{1,3})\s*(?:%|por cento)?",
            query,
        )
        relative = re.fullmatch(
            r"(aumente|aumentar|suba|subir|diminua|diminuir|abaixe|abaixar|baixe|baixar|"
            r"reduza|reduzir)\s+(?:o\s+)?volume(?:\s+em\s+(\d{1,3})\s*(?:%|por cento)?)?",
            query,
        )
        if absolute or relative:
            media = self._require("media")
            if absolute:
                level, display = int(absolute[1]), {}
                if level > 100:
                    raise ValueError("Volume entre 0 e 100.")
            else:
                step = int(relative[2] or 10)
                if not 1 <= step <= 100:
                    raise ValueError("Passo de volume entre 1 e 100.")
                current = media.status()["volume"]
                rising = relative[1] in {"aumente", "aumentar", "suba", "subir"}
                level = min(100, current + step) if rising else max(0, current - step)
                if level == current:
                    return f"Volume já está em {current}%. Nenhuma ação preparada."
                display = {"current_level": current}
            previous = display.get("current_level")
            if previous is None:
                state = self._previous(media)
                previous = None if state is None else state["volume"]
            return self._seal(
                "media",
                "set_volume",
                {"level": level},
                {"operation": "Definir o volume do sistema", "level": level, **display},
                extra={} if previous is None else {"previous_volume": previous},
            )
        mute = re.fullmatch(
            r"(silencie|silenciar|mute|mutar)\s+(?:o\s+)?(?:som|áudio|audio|volume)|"
            r"(?:desmute|desmutar|ative|ativar|reative|reativar)\s+(?:o\s+)?(?:som|áudio|audio)",
            query,
        )
        if mute:
            media = self._require("media")
            muted = mute[1] is not None
            state = self._previous(media)
            return self._seal(
                "media",
                "set_mute",
                {"muted": muted},
                {
                    "operation": "Silenciar o som do sistema"
                    if muted
                    else "Ativar o som do sistema",
                    "muted": muted,
                },
                extra={} if state is None else {"previous_muted": state["muted"]},
            )
        video = youtube_video_id(text)
        if video and re.match(r"(?:toque|tocar|reproduza|reproduzir|abra|abrir)\s", text.strip(), re.I):
            return self._media_video(video)
        search = re.fullmatch(
            r"(?:toque|tocar|reproduza|reproduzir)\s+([^\n]+?)\s+no\s+youtube",
            text.rstrip(".!? "),
            re.I,
        )
        if search:
            return self._media_search(search[1])
        if re.fullmatch(
            r"(?:alterne|alternar)\s+(?:a\s+)?(?:música|musica|mídia|midia|reprodução|reproducao)",
            query,
        ):
            self._require("media")
            return self._media_key("play_pause", "Alternar reproduzir/pausar")
        for pattern, command in self._PLAYBACK:
            playback = re.fullmatch(rf"(?:{pattern})(?:\s+(?:em|no|na)\s+([^\n]+))?", query)
            if playback:
                return self._media_playback(command, playback[1])
        titled = re.fullmatch(
            r"(?:toque|tocar|reproduza|reproduzir)\s+(?:[ao]\s+)?"
            r"(?:música|musica|vídeo|video)\s+([^\n]+)",
            text.rstrip(".!? "),
            re.I,
        )
        if titled:
            return self._media_search(titled[1])
        raise ValueError(
            "Comando de volume/mídia incompleto. Exemplos: defina o volume para 40; "
            "aumente o volume; silencie o som; pausar música; próxima faixa; "
            "tocar música nome da faixa."
        )

    @staticmethod
    def _known_target(text):
        """``abrir youtube``: only an exact listed app, site or folder name."""
        match = re.fullmatch(r"(?:abra|abrir)\s+(?:[ao]\s+)?([^\n]{1,40})", text.rstrip(".!? "), re.I)
        name = match[1].casefold().strip() if match else None
        return name if name in APPS or name in SITES or name in FOLDERS else None

    @classmethod
    def _screen_action(cls, text):
        query = text.casefold().rstrip(".!? ")
        if cls._BRIGHTNESS.fullmatch(query):
            return "set_brightness"
        if cls._CLIPBOARD_CLEAR.fullmatch(query):
            return "clipboard_clear"
        if cls._CLIPBOARD_SET.fullmatch(text.strip()):
            return "clipboard_set"
        return next((action for pattern, action in cls._SCREEN if pattern.fullmatch(query)), None)

    @staticmethod
    def _size(value):
        size = float(value)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024

    def _desktop(self, text):
        """Map one direct phrase to a fixed, already resolved thing to open."""
        desktop = self._require("desktop")
        action = self._screen_action(text)
        if action == "screenshot":
            return self._seal(
                "desktop",
                "screenshot",
                {},
                {
                    "operation": "Capturar a tela inteira e salvar como PNG",
                    "folder": str(desktop.folder("imagens")),
                    "file": "captura_AAAA-MM-DD_HH-MM-SS.png",
                    "effect": "Tudo o que estiver visível em todos os monitores, inclusive esta "
                    "janela, vai para o arquivo. Ele fica só neste computador, fora do projeto "
                    "e do backup, e nenhum arquivo existente é substituído.",
                },
            )
        if action == "set_brightness":
            level = int(self._BRIGHTNESS.fullmatch(text.casefold().rstrip(".!? "))[1])
            if not 0 <= level <= 100:
                raise ValueError("Brilho entre 0 e 100.")
            return self._seal(
                "desktop",
                "set_brightness",
                {"level": level},
                {
                    "operation": "Definir o brilho da tela",
                    "level": level,
                    "effect": "Muda o brilho do painel interno (notebook ou tela integrada) pelo "
                    "Windows. Monitores externos normalmente não aceitam e o pedido é recusado. "
                    "O nível final não é verificado.",
                },
            )
        if action == "clipboard_clear":
            return self._seal(
                "desktop",
                "clipboard_clear",
                {},
                {
                    "operation": "Limpar a área de transferência",
                    "effect": "Apaga o que estiver copiado agora. Não há como recuperar pelo Jarvis.",
                },
            )
        if action == "clipboard_set":
            copied = self._CLIPBOARD_SET.fullmatch(text.strip())[1].strip()
            if not copied or len(copied) > CLIPBOARD_MAX or "\x00" in copied:
                raise ValueError(
                    f"Informe o texto a copiar, com até {CLIPBOARD_MAX} caracteres, depois de dois-pontos."
                )
            return self._seal(
                "desktop",
                "clipboard_set",
                {"text": copied},
                {
                    "operation": "Copiar este texto para a área de transferência",
                    "text": copied,
                    "effect": "Substitui o que estiver copiado agora. O texto é o que você digitou "
                    "aqui; o Jarvis nunca lê a área de transferência. O recibo não repete o texto.",
                },
            )
        if action == "lock_screen":
            return self._seal(
                "desktop",
                "lock_screen",
                {},
                {
                    "operation": "Bloquear a tela do Windows",
                    "effect": "Será preciso sua senha ou PIN para voltar. Programas continuam "
                    "abertos; nada é encerrado.",
                },
            )
        if action in {"shutdown", "restart", "cancel_shutdown"}:
            delay = POWER_DELAYS[action]
            if action == "cancel_shutdown":
                return self._seal(
                    "desktop",
                    action,
                    {},
                    {
                        "operation": "Cancelar o desligamento ou reinício pendente",
                        "effect": "Pede ao Windows para abortar um desligamento ou reinício já "
                        "agendado. Se não houver nenhum pendente, nada acontece.",
                    },
                )
            what = "Desligar" if action == "shutdown" else "Reiniciar"
            return self._seal(
                "desktop",
                action,
                {},
                {
                    "operation": f"{what} o computador",
                    "delay_seconds": delay,
                    "effect": f"O Windows avisa e {what.lower()} o computador em {delay} segundos. "
                    "Todos os programas são encerrados; trabalho não salvo pode ser perdido. "
                    "Para interromper, diga 'cancelar desligamento' e confirme antes do prazo. "
                    "O Jarvis não verifica o resultado.",
                },
            )
        if action in {"hibernate", "suspend"}:
            what = "Hibernar" if action == "hibernate" else "Suspender"
            detail = (
                "Salva o estado em disco e desliga; ao ligar, tudo volta como estava. Só funciona se a "
                "hibernação estiver ativada no Windows; se não estiver, nada acontece e o Jarvis não percebe."
                if action == "hibernate"
                else "Coloca o computador para dormir, com pouco consumo; o estado fica na memória e se perde "
                "se faltar energia antes de acordar."
            )
            return self._seal(
                "desktop",
                action,
                {},
                {
                    "operation": f"{what} o computador",
                    "delay_seconds": SLEEP_DELAY,
                    "effect": f"{detail} Acontece cerca de {SLEEP_DELAY} segundos depois da confirmação, sem aviso "
                    "do Windows e sem como cancelar: salve o trabalho antes. O Jarvis não verifica o resultado.",
                },
            )
        if action == "empty_trash":
            items, size = desktop.trash()
            if items == 0:
                return "A lixeira já está vazia. Nada foi feito."
            return self._seal(
                "desktop",
                "empty_trash",
                {"items": items, "bytes": size},
                {
                    "operation": "Esvaziar a Lixeira do Windows",
                    "items": items,
                    "size": self._size(size),
                    "effect": f"Apaga em definitivo {items} item(ns) ({self._size(size)}) da "
                    "lixeira, sem nova pergunta do Windows. Isso não pode ser desfeito. Se o "
                    "conteúdo mudar até a confirmação, nada é apagado e o pedido deve ser refeito.",
                },
            )
        closing = self._CLOSE.match(text)
        if closing:
            key = closing[1].strip().casefold()
            if key in CLOSABLE_PACKAGED:
                return self._seal(
                    "desktop",
                    "close_packaged",
                    {"app": key},
                    {
                        "operation": "Fechar aplicativo da Microsoft Store",
                        "app": key,
                        "target": CLOSABLE_PACKAGED[key],
                        "effect": "Pede para fechar as janelas desse aplicativo (as que o Windows "
                        "hospeda em ApplicationFrameHost). Nada é forçado nem encerrado à força.",
                    },
                )
            if key not in CLOSABLE:
                raise ValueError(
                    "Aplicativo não pode ser fechado por comando. Disponíveis: "
                    + ", ".join(sorted({*CLOSABLE, *CLOSABLE_PACKAGED}))
                    + "."
                )
            return self._seal(
                "desktop",
                "close_app",
                {"app": key},
                {
                    "operation": "Fechar aplicativo do Windows",
                    "app": key,
                    "target": CLOSABLE[key],
                    "effect": "Pede para fechar todas as janelas desse aplicativo, inclusive as de "
                    "outros monitores e abas do navegador. O aplicativo pode perguntar se deseja "
                    "salvar; nada é forçado nem encerrado à força. Trabalho não salvo pode ser "
                    "perdido se você descartá-lo ali.",
                },
            )
        start = self._START.match(text)
        if start:
            wanted = (start[1] or start[2]).strip()
            matches, exact = desktop.find_start_app(wanted)
            if not exact or len(matches) != 1:
                names = "; ".join(item["name"] for item in matches) or "nenhum"
                raise ValueError(
                    "Não achei um único aplicativo com esse nome exato no menu Iniciar. "
                    f"Parecidos: {names}. Shells, terminais e ferramentas de administração "
                    "não são abertos por aqui."
                )
            (found,) = matches
            return self._seal(
                "desktop",
                "open_start_app",
                {"app_id": found["app_id"], "name": found["name"]},
                {
                    "operation": "Abrir aplicativo do menu Iniciar",
                    "app": found["name"],
                    "target": found["app_id"],
                    "effect": "Abre pelo menu Iniciar do Windows, como se você clicasse nele. O "
                    "item é procurado de novo antes de abrir; se sumiu ou mudou, nada abre.",
                },
            )
        raw = text.rstrip(".!? ")
        chosen = self._BROWSER_SITE.fullmatch(raw)
        if chosen:
            url = site_url(chosen[1].strip())
            browser = chosen[2].casefold()
            url_argument(url)
            return self._seal(
                "desktop",
                "open_site_in",
                {"url": url, "browser": browser},
                {
                    "operation": f"Abrir site no {BROWSERS[browser][0]}",
                    "url": url,
                    "browser": BROWSERS[browser][0],
                    "effect": "O endereço é aberto nesse navegador, se estiver instalado; o "
                    "Jarvis não lê a página.",
                },
            )
        query = raw.casefold()
        kind, name = None, self._known_target(text)
        if name is not None:
            kind = "app" if name in APPS else "site" if name in SITES else "folder"
        elif re.fullmatch(r"(?:abra|abrir)\s+(?:o\s+)?[úu]ltimo\s+download", query):
            directory, file = desktop.latest()
            return self._seal(
                "desktop",
                "open_download",
                {"name": file},
                {
                    "operation": "Abrir o arquivo mais recente de Downloads",
                    "file": file,
                    "folder": str(directory),
                    "effect": "Abre no aplicativo padrão do Windows para esse tipo de arquivo.",
                },
            )
        else:
            match = re.fullmatch(
                r"(?:abra|abrir)\s+(?:[ao]\s+)?(pasta|site|aplicativo|app|programa)\s+"
                r"(?:d[aeo]\s+)?([^\n]+)",
                raw,
                re.I,
            )
            if not match:
                raise ValueError(
                    "Pedido de abertura incompleto. Exemplos: abrir pasta downloads; abrir "
                    "último download; abrir site github; abrir aplicativo calculadora."
                )
            kind = {"pasta": "folder", "site": "site"}.get(match[1].casefold(), "app")
            name = match[2].strip()
        if kind == "folder":
            key = name.casefold()
            if key not in FOLDERS:
                raise ValueError(
                    "Pasta não reconhecida. Use documentos, downloads, imagens, músicas, "
                    "vídeos ou área de trabalho."
                )
            return self._seal(
                "desktop",
                "open_folder",
                {"folder": key},
                {"operation": "Abrir pasta no Explorador de Arquivos", "path": str(desktop.folder(key))},
            )
        if kind == "app":
            key = name.casefold()
            if key not in APPS:
                raise ValueError(
                    "Aplicativo fora da lista. Disponíveis: " + ", ".join(sorted(APPS)) + "."
                )
            return self._seal(
                "desktop",
                "open_app",
                {"app": key},
                {"operation": "Abrir aplicativo do Windows", "app": key, "target": APPS[key][1]},
            )
        url = site_url(name)
        return self._seal(
            "desktop",
            "open_site",
            {"url": url},
            {
                "operation": "Abrir site no navegador padrão",
                "url": url,
                "effect": "O endereço é aberto pelo seu navegador; o Jarvis não lê a página.",
            },
        )

    @staticmethod
    def _previous(media):
        """Best effort: the state just before a reviewed change, for undo only."""
        try:
            return media.status()
        except ValueError:
            return None

    def _media_key(self, key, operation, note=""):
        return self._seal(
            "media",
            "key",
            {"key": key},
            {
                "operation": operation,
                "key": key,
                "effect": note
                + "Tecla de mídia do Windows; o aplicativo que a recebe e o "
                "resultado não são verificados.",
            },
        )

    def _media_video(self, video_id):
        """Phase 16.5: one exact video from a link you typed; the browser opens only that address."""
        self._require("media")
        return self._seal(
            "media",
            "open_video",
            {"video_id": video_id},
            {
                "operation": "Abrir um vídeo do YouTube no navegador padrão",
                "url": "https://www.youtube.com/watch?v=" + video_id,
                "effect": "Abre exatamente este vídeo no seu navegador. Nada mais do link é usado; a "
                "reprodução não é verificada.",
            },
        )

    def _media_search(self, title):
        self._require("media")
        title = re.sub(r"\s+", " ", title).strip()
        title = re.sub(r"^(?:[ao] )?(?:música|musica|vídeo|video) ", "", title, flags=re.I).strip('" ')
        if not title or len(title) > 200:
            raise ValueError("Informe o que tocar em até 200 caracteres.")
        return self._seal(
            "media",
            "open_search",
            {"query": title},
            {
                "operation": "Abrir busca do YouTube no navegador padrão",
                "query": title,
                "effect": "O texto é enviado ao YouTube pelo seu navegador. O Jarvis não escolhe "
                "nem inicia um vídeo; a reprodução não é verificada.",
            },
        )

    def _media_playback(self, command, target):
        """Bind a playback command to one exact media session seen at review."""
        media = self._require("media")
        operation, key, wanted, already = self._PLAYBACK_LABELS[command]
        try:
            listing = media.sessions()
        except ValueError:
            listing = None
        sessions = listing["sessions"] if listing else []
        if not sessions and not target:
            return self._media_key(
                key,
                "Alternar reproduzir/pausar" if key == "play_pause" else operation.split(" na ")[0],
                "Nenhuma sessão de mídia do Windows foi encontrada; resta a tecla. ",
            )
        if target:
            matches = [item for item in sessions if target.strip() in item["app_id"].casefold()]
        elif len(sessions) == 1:
            matches = sessions
        else:
            matches = [item for item in sessions if item["app_id"] == listing["current_app_id"]]
        if len(matches) != 1:
            names = "; ".join(item["app_id"] for item in sessions[:10]) or "nenhuma"
            raise ValueError(
                "Sessão de mídia ausente/ambígua. Indique o aplicativo, por exemplo "
                f"'pausar música em nome'. Sessões ativas: {names}."
            )
        session = matches[0]
        if wanted and session["state"] == wanted:
            return f"A sessão {session['app_id']} já está {already}. Nenhuma ação preparada."
        return self._seal(
            "media",
            "session",
            {"command": command, "app_id": session["app_id"]},
            {
                "operation": operation,
                "app_id": session["app_id"],
                "title": session["title"],
                "state": session["state"],
            },
        )

    def _inverse(self, value, receipt, proposal_id):
        """Describe how to reverse one confirmed command, or ``None`` if it cannot be."""
        if value.get("panel") is not None:
            return self._panel_inverse(value, receipt, proposal_id)
        capability, action = value["capability"], value["action"]
        evidence = receipt.evidence
        if capability == "notes" and action == "create":
            note_id = evidence.get("note_id")
            content = self.notes.read(note_id) if isinstance(note_id, str) else None
            if content is None:
                return None
            return {
                "kind": "note",
                "id": note_id,
                "expected": fingerprint(content),
                "label": "excluir a nota que você acabou de criar",
            }
        if capability == "tasks" and action == "create":
            task_id = evidence.get("task_id")
            task = next((item for item in self.tasks.list() if item["id"] == task_id), None)
            if task is None:
                return None
            return {
                "kind": "task",
                "id": task_id,
                "expected": fingerprint(task),
                "label": "excluir a tarefa que você acabou de criar",
            }
        if capability == "tasks" and action == "complete":
            task_id = evidence.get("task_id")
            task = next((item for item in self.tasks.list() if item["id"] == task_id), None)
            if task is None or task["status"] != "completed":
                return None
            return {
                "kind": "task_done",
                "id": task_id,
                "expected": fingerprint(task),
                "label": "reabrir a tarefa que você acabou de concluir",
            }
        if capability == "notes" and action == "delete":
            # Recreating gives the note a new identifier and creation time; only its text is restored.
            content = (value.get("display") or {}).get("content")
            if isinstance(content, str) and 1 <= len(content.strip()) <= 10_000:
                return {
                    "kind": "note_restore",
                    "content": content,
                    "label": "recriar a nota que você acabou de excluir (com um novo identificador)",
                }
            return None
        if capability == "tasks" and action == "delete":
            # Only a plain open task can be recreated: steps, pauses and completion cannot be restored.
            task = value.get("display") or {}
            if task.get("status") == "open" and task.get("phase") == "active" and task.get("steps") == []:
                return {
                    "kind": "task_restore",
                    "fields": {
                        "title": task["title"],
                        "due_date": task.get("due_date") or None,
                        "assignee": task.get("assignee", ""),
                    },
                    "label": "recriar a tarefa que você acabou de excluir (com um novo identificador)",
                }
            return None
        if capability == "agenda" and value["display"].get("operation") == "create":
            return {
                "kind": "agenda",
                "id": proposal_id,
                "label": "cancelar o compromisso que você acabou de criar",
            }
        extra = value.get("extra") or {}
        if capability == "media" and action == "set_volume":
            previous = extra.get("previous_volume")
            if type(previous) is int and 0 <= previous <= 100:
                return {
                    "kind": "volume",
                    "level": previous,
                    "label": f"restaurar o volume do sistema para {previous}%",
                }
        if capability == "media" and action == "set_mute":
            previous = extra.get("previous_muted")
            if type(previous) is bool:
                return {
                    "kind": "mute",
                    "muted": previous,
                    "label": "silenciar o som de novo" if previous else "reativar o som",
                }
        return self._routine_inverse(value, receipt)

    def _undo_clear(self):
        self._undo, self._undo_below = None, []

    def _undo_pop(self):
        """The newest older entry that has not expired becomes the current one."""
        now = time.monotonic()
        self._undo = None
        while self._undo_below:
            entry = self._undo_below.pop()
            if entry["expires"] > now:
                self._undo = entry
                return

    # Panel confirmations that feed the same undo list. Anything else a panel does to notes or tasks
    # (editing a task, its steps or its assignee) cannot be reversed here and clears the list, so an
    # older entry is never offered across a change it does not know about.
    PANEL_UNDOABLE = frozenset({("notes", "create"), ("notes", "delete"), ("tasks", "create"), ("tasks", "complete"), ("tasks", "delete")})

    def record_panel_action(self, proposal, receipt, snapshot=None):
        """A Notas/Tarefas panel confirmation joins the undo list exactly like a Conversa command.

        ``snapshot`` is what the panel action was about to change, read just before it ran: the
        note's text for a deletion, or the task as listed. Undoing it is still a new reviewed
        proposal prepared by ``desfazer`` in Conversa; nothing is reversed here.
        """
        if proposal.capability not in {"notes", "tasks"} or not isinstance(receipt, ExecutionReceipt):
            return
        if (proposal.capability, proposal.action) not in self.PANEL_UNDOABLE:
            if receipt.evidence.get("execution_skipped") is not True:
                self._undo_clear()
            return
        display = {}
        if proposal.capability == "notes" and proposal.action == "delete" and isinstance(snapshot, str):
            display = {"content": snapshot}
        elif proposal.capability == "tasks" and proposal.action == "delete" and isinstance(snapshot, dict):
            display = dict(snapshot)
        value = {
            "capability": proposal.capability,
            "action": proposal.action,
            "parameters": dict(proposal.parameters),
            "display": display,
        }
        previous, self._undo = self._undo, None
        self._record_undo(value, receipt, proposal.id, previous, origin="panel")

    def undo_entries(self):
        """Read-only: what ``desfazer`` can still reverse, newest first, with no identifiers."""
        now = time.monotonic()
        entries = [e for e in (self._undo, *reversed(self._undo_below)) if e and e["expires"] > now]
        return [
            {
                "label": entry["label"][:1].upper() + entry["label"][1:],
                "minutes_left": max(1, -(-int(entry["expires"] - now) // 60)),
                "origin": entry.get("origin", "conversation"),
            }
            for entry in entries
        ]

    def _record_undo(self, value, receipt, proposal_id, previous, origin="conversation"):
        """The newest reversible command goes on top; an irreversible one clears everything."""
        if receipt.evidence.get("execution_skipped") is True:
            self._undo = previous  # nothing happened: the earlier action is still the last
            return
        marker = value.get("extra") or {}
        if marker.get("undo"):
            # Undoing is never itself undoable and consumes exactly the entry that was reviewed.
            if receipt.state is not EffectState.CONFIRMED:
                self._undo_clear()
            elif previous is not None and previous.get("uid") != marker.get("uid"):
                self._undo = previous
                self._undo_below = [e for e in self._undo_below if e.get("uid") != marker.get("uid")]
            else:
                self._undo_pop()
            return
        entry = None
        if receipt.state is EffectState.CONFIRMED:
            try:
                entry = self._inverse(value, receipt, proposal_id)
            except (ValueError, OSError, TypeError, KeyError):
                entry = None
        if entry is None:
            self._undo_clear()  # the last action cannot be undone, and no older one is skipped over
            return
        entry["expires"] = time.monotonic() + self.UNDO_TTL
        entry["uid"] = secrets.token_hex(8)
        entry["origin"] = origin
        if previous is not None and previous["expires"] > time.monotonic():
            self._undo_below.append(previous)
            del self._undo_below[: -(self.UNDO_DEPTH - 1)]
        self._undo = entry

    def _undo_listing(self):
        """A read-only list of what ``desfazer`` can still reverse, newest first."""
        now = time.monotonic()
        entries = [e for e in (self._undo, *reversed(self._undo_below)) if e and e["expires"] > now]
        if not entries:
            return self._NOTHING_TO_UNDO
        items = [
            f"{index}. {entry['label'][:1].upper()}{entry['label'][1:]} "
            f"({'pelo painel, ' if entry.get('origin') == 'panel' else ''}"
            f"{max(1, -(-int(entry['expires'] - now) // 60))} min restantes)"
            for index, entry in enumerate(entries, 1)
        ]
        return (
            "Consulta local, sem alterações: posso desfazer, da mais recente para a mais antiga: "
            + "; ".join(items)
            + ". 'desfazer' prepara a primeira, sempre como proposta revisada."
        )

    def _undo_review(self, zone):
        entry = self._undo
        if entry is None or entry["expires"] <= time.monotonic():
            self._undo_clear()  # older entries expire earlier than the newest one
            return self._NOTHING_TO_UNDO
        marker = {"undo": True, "uid": entry["uid"]}
        kind = entry["kind"]
        label = "Desfazer: " + entry["label"]
        if kind == "note":
            content = self.notes.read(entry["id"])
            if content is None or fingerprint(content) != entry["expected"]:
                raise ValueError("A nota não existe mais ou mudou; nada foi desfeito.")
            return self._seal(
                "notes",
                "delete",
                {"note_id": entry["id"]},
                {"id": entry["id"], "content": content, "undo": label},
                binding=fingerprint(content),
                extra=marker,
            )
        if kind == "task":
            task = next((item for item in self.tasks.list() if item["id"] == entry["id"]), None)
            if task is None or fingerprint(task) != entry["expected"]:
                raise ValueError(
                    "A tarefa mudou ou já foi removida desde que foi criada; nada foi desfeito. "
                    "Use 'exclua tarefa ID' se ainda quiser removê-la."
                )
            return self._seal(
                "tasks",
                "delete",
                {"task_id": entry["id"]},
                {**task, "undo": label},
                binding=fingerprint(task),
                extra=marker,
            )
        if kind == "task_done":
            self._require("tasks")
            task = next((item for item in self.tasks.list() if item["id"] == entry["id"]), None)
            if task is None or fingerprint(task) != entry["expected"]:
                raise ValueError("A tarefa mudou ou foi removida desde que foi concluída; nada foi desfeito.")
            return self._seal(
                "tasks",
                "reopen",
                {"task_id": entry["id"]},
                {**task, "undo": label},
                binding=fingerprint(task),
                extra=marker,
            )
        if kind == "note_restore":
            self._require("notes")
            return self._seal(
                "notes",
                "create",
                {"content": entry["content"]},
                {"content": entry["content"], "undo": label},
                extra=marker,
            )
        if kind == "task_restore":
            self._require("tasks")
            fields = dict(entry["fields"])
            return self._seal("tasks", "create", fields, {**fields, "undo": label}, extra=marker)
        if kind == "agenda":
            agenda = self._require("agenda")
            self._today(zone)
            review = agenda.parse("cancelar compromisso " + entry["id"], zone)
            return self._seal(
                "agenda",
                "apply",
                {"draft_id": review["draft_id"], "draft_hash": review["draft_hash"]},
                {
                    "operation": review["action"],
                    "item": review["item"],
                    "due_iso": review["due_iso"],
                    "time_zone": zone,
                    "undo": label,
                },
                extra=marker,
            )
        if kind in {"routine", "rule"}:
            return self._routine_undo_review(entry, label, marker)
        panel = self._panel_undo_review(entry, label, marker, zone)
        if panel is not None:
            return panel
        self._require("media")
        if kind == "volume":
            return self._seal(
                "media",
                "set_volume",
                {"level": entry["level"]},
                {"operation": "Restaurar o volume do sistema", "level": entry["level"], "undo": label},
                extra=marker,
            )
        return self._seal(
            "media",
            "set_mute",
            {"muted": entry["muted"]},
            {
                "operation": "Silenciar o som do sistema"
                if entry["muted"]
                else "Ativar o som do sistema",
                "muted": entry["muted"],
                "undo": label,
            },
            extra=marker,
        )

    def _target(self, capability, query):
        service = self._require(capability)
        query = query.strip().strip('"')
        items = service.list()
        matches = [
            item
            for item in items
            if (
                len(query) >= 6
                and re.fullmatch(r"[a-f0-9]+", query)
                and item["id"].startswith(query)
            )
            or (capability == "tasks" and item["title"].casefold() == query.casefold())
        ]
        if len(matches) != 1:
            raise ValueError(
                "Alvo ausente/ambíguo. Liste e use ID único; não escolhi por aproximação."
            )
        return matches[0]

    def _listing(self, capability, items):
        total, items = len(items), items[:10]
        if capability == "notes":
            rows = [f"• {item['preview']} · ID {item['id']}" for item in items]
        elif capability == "tasks":
            rows = [
                f"• {item['title']} · {item['status']}/{item['phase']} · "
                f"prazo {item['due_date'] or 'sem prazo'} · ID {item['id']}"
                for item in items
            ]
        else:
            rows = [
                f"• {item['spec']['message']} · {item['due_iso']} · "
                f"{item['spec']['zone']} · {item['status']} · ID {item['id']}"
                for item in items
            ]
        return (
            "Consulta local, sem alterações:\n"
            + ("\n".join(rows) if rows else "Nenhum registro encontrado.")
            + (
                f"\nMostrando 10 de {total}. Consulte o painel para os demais."
                if total > 10
                else ""
            )
        )

    def prepare(self, text, zone=None):
        self._step_note = None
        try:
            if not isinstance(text, str) or not text.strip() or len(text) > 10_000:
                raise ValueError("Comando de 1 a 10.000 caracteres.")
            result = self._prepare(self.normalize(text), zone)
            if isinstance(result, str):
                outcome = {"routing": "query", "message": result}
            elif isinstance(result, dict) and result.get("approved_plan"):
                outcome = {
                    "routing": "approved_plan",
                    "message": (
                        f"Plano da rotina “{result['name']}” aprovado. "
                        "Os passos de baixo risco seguem em sequência."
                    ),
                    "plan": result,
                }
            else:
                outcome = {
                    "routing": "proposal",
                    "message": self._step_note
                    or "Preparei uma proposta para revisão. Nada foi executado. "
                    "Confirme no cartão da sessão atual; texto como 'sim' não confirma ações.",
                    "review": result,
                }
        except (ValueError, TypeError, OSError, KeyError, OverflowError) as exc:
            outcome = {
                "routing": "clarification",
                "message": str(exc)[:600] + " Nenhuma ação foi executada ou enviada à IA.",
            }
        self._step_note = None
        if isinstance(text, str) and len(text) <= 10_000:
            note = self._record_step(self.normalize(text), outcome)
            if note:
                outcome["message"] += note
        return outcome

    def _plan_text(self, recurrence, clock, inner):
        """A scheduled plan is a recurring agenda reminder naming one recognised command.

        Nothing runs at the due time: the reminder reaches the local inbox and the
        command still needs its own review and confirmation when the user sends it.
        """
        inner = " ".join(inner.split()).rstrip(".!? ")
        if not 1 <= len(inner) <= 150:
            raise ValueError("Informe o comando do plano, de até 150 caracteres.")
        if (
            self._PLAN_BLOCKED.match(inner)
            or inner.casefold() in self._UNDO
            or inner.casefold() in self._UNDO_LIST
            or re.search(r"\b(?:" + self._RECURRENCE + r")\b", inner, re.I)
            or not self.recognizes(inner)
            or not self.plan_allows(inner)
        ):
            raise ValueError(
                "O plano deve conter um único comando local reconhecido, que não seja "
                "agendamento, compromisso, timer, desfazer ou ajuda."
            )
        return (
            f"criar compromisso Plano agendado, diga na Conversa: {inner} "
            f"{recurrence.casefold()} às {clock}"
        )

    def _prepare(self, text, zone):
        query = text.casefold().rstrip(".!? ")
        if re.match(r"^(não|nao)\s+", text, re.I):
            return "Não executei nem preparei a ação negada."
        if query in {"sim", "confirmo", "pode executar"}:
            return "Texto não autoriza ações. Confirme a proposta exata pelo botão ou descarte-a."
        if query in {"ajuda comandos", "comandos locais"}:
            return self.HELP
        plan = self._PLAN.fullmatch(text.strip())
        if plan:
            text = self._plan_text(plan[1], plan[2], plan[3])
            query = text.casefold().rstrip(".!? ")
        if query in self._AGENT_READS:
            return self._agent_status()
        if query in self._PROACTIVE_READS:
            return self._proactive_status()
        if query in self._COGNITION_READS:
            if self.cognition is None:
                raise ValueError("Indicadores de estado indisponíveis neste projeto.")
            from .cognition import conversation_text as cognition_text

            return cognition_text(self.cognition(30, zone or "UTC"))
        if query in self._OBSERVABILITY_READS:
            if self.observability is None:
                raise ValueError("Observabilidade indisponível neste projeto.")
            from .observability import conversation_text

            return conversation_text(self.observability())
        if query in self._PLUGIN_READS:
            rows = [
                f"• {item['id']} — {self._PLUGIN_STATES.get(item['state'], item['state'])}"
                + (f"; comandos: {', '.join(item['commands'])}" if item["state"] == "approved" and item["commands"] else "")
                for item in self._require("plugins").listing()[:30]
            ]
            return "Consulta local, sem executar nada. Plugins:\n" + ("\n".join(rows) if rows else "Nenhum plugin na pasta de plugins.")
        info = self._PLUGIN_INFO.match(text.strip())
        if info:
            return self._plugin_info(info[1].casefold())
        run = self._PLUGIN_RUN.match(text.strip())
        if run:
            return self._plugin_proposal(run[1].casefold(), run[2].casefold(), run[3])
        spoken_plugin = self._match_spoken_plugin(text)
        if spoken_plugin:
            return self._spoken_plugin_proposal(*spoken_plugin)
        if query in self._MEDIA_READS:
            state = self._require("media").status()
            return (
                f"Consulta local, sem alterações: volume do sistema em {state['volume']}%, "
                + ("som silenciado." if state["muted"] else "som ativo.")
            )
        if query in self._SYSTEM_READS:
            kind = self._SYSTEM_READS[query]
            return format_report(kind, self._require("system_info").report(kind))
        if query in self._SESSION_READS:
            listing = self._require("media").sessions()
            rows = [
                f"• {item['app_id']} — {item['title'] or 'sem título'} · "
                f"{item['state'] or 'estado desconhecido'}"
                for item in listing["sessions"][:10]
            ]
            return "Consulta local, sem alterações. Sessões de mídia do Windows:\n" + (
                "\n".join(rows) if rows else "Nenhuma sessão ativa."
            )
        if query in self._READS:
            name = self._READS[query]
            capability = "tasks" if name in {"open", "completed"} else name
            service = self._require(capability)
            items = list(service.snapshot()["items"] if capability == "agenda" else service.list())
            if name in {"open", "completed"}:
                items = [item for item in items if item["status"] == name]
            return self._listing(capability, items)
        search = re.fullmatch(
            r"(?:buscar|busque) (notas|tarefas)(?: sobre)?\s+(.+)", text, re.I | re.S
        )
        if search:
            capability = "notes" if search[1].casefold() == "notas" else "tasks"
            if len(search[2]) > 200:
                raise ValueError("Busca de até 200 caracteres.")
            return self._listing(capability, list(self._require(capability).search(search[2])))
        opened = re.fullmatch(r"(?:abrir|abra) nota\s+(.+)", text, re.I)
        if opened:
            item = self._target("notes", opened[1])
            content = self.notes.read(item["id"])
            if content is None:
                raise ValueError("Nota não encontrada.")
            if len(content) > 9500:
                return (
                    "Nota excede o limite da conversa. Abra-a no painel Notas. Nada foi truncado."
                )
            return f"Nota local {item['id']} (somente leitura):\n{content}"
        self._expire()
        if len(self._pending) >= 10:
            raise ValueError(
                "Limite de dez revisões; descarte as anteriores ou aguarde cinco minutos."
            )
        if query in self._UNDO_LIST:
            return self._undo_listing()
        if query in self._UNDO:
            return self._undo_review(zone)
        routine = self._routine_command(text, query, zone)
        if routine is not None:
            return routine
        if self._MEDIA.match(text):
            return self._media(text)
        if (
            self._DESKTOP.match(text)
            or self._CLOSE.match(text)
            or self._START.match(text)
            or self._known_target(text) is not None
            or self._screen_action(text) is not None
        ):
            return self._desktop(text)
        note = re.fullmatch(r"(?:anote|anotar)\b(?:\s+que\b)?\s*:?[\s]*(.*)", text, re.I | re.S)
        if note is None:
            note = re.fullmatch(
                r"(?:crie|criar|adicione|adicionar)\s+(?:uma\s+)?nota(?:\s*:\s*|\s+)(.*)",
                text,
                re.I | re.S,
            )
        if note:
            content = note[1].strip()
            if not content:
                raise ValueError("O que devo anotar? Informe o conteúdo completo.")
            self._require("notes")
            return self._seal("notes", "create", {"content": content}, {"content": content})
        task = re.fullmatch(
            r"(?:crie|criar|adicione|adicionar)\s+(?:uma\s+)?tarefa\s+(?:para\s+)?(.+)",
            text,
            re.I | re.S,
        )
        if task:
            self._require("tasks")
            fields = self._task_fields(task[1], zone)
            return self._seal("tasks", "create", fields, {**fields, "time_zone": zone})
        mutate = re.fullmatch(
            r"(conclua|concluir|exclua|excluir|apague|apagar)\s+(?:a\s+)?(tarefa|nota)\s+(.+)",
            text,
            re.I | re.S,
        )
        if mutate:
            action = "complete" if mutate[1].casefold() in {"conclua", "concluir"} else "delete"
            capability = "tasks" if mutate[2].casefold() == "tarefa" else "notes"
            if action == "complete" and capability != "tasks":
                raise ValueError("Notas não têm estado de conclusão.")
            target = self._target(capability, mutate[3])
            if capability == "tasks":
                if action == "complete" and (
                    target["status"] != "open"
                    or target["phase"] != "active"
                    or any(not step["done"] for step in target["steps"])
                ):
                    raise ValueError(
                        "Tarefa não pode ser concluída: confira estado e etapas no painel."
                    )
                parameters, binding, display = (
                    {"task_id": target["id"]},
                    fingerprint(target),
                    target,
                )
            else:
                content = self.notes.read(target["id"])
                if content is None:
                    raise ValueError("Nota não encontrada.")
                parameters, binding, display = (
                    {"note_id": target["id"]},
                    fingerprint(content),
                    {"id": target["id"], "content": content},
                )
            return self._seal(capability, action, parameters, display, binding=binding)
        reminder = re.fullmatch(
            r"(?:(?:lembre[- ]me|me lembre)(?:\s+de)?|"
            r"(?:crie|criar|adicione|adicionar|agende|agendar|defina|definir|novo)\s+"
            r"(?:um\s+)?lembrete(?:\s+(?:para|de))?|"
            r"lembrete(?:\s+(?:para|de)))\s+(.+)",
            text,
            re.I | re.S,
        )
        command = "criar compromisso " + reminder[1] if reminder else text
        normalized_timer = self._normalize_timer_text(text)
        timer = self._TIMER.fullmatch(normalized_timer or query)
        if timer:
            amount = int(timer[1])
            unit = timer[2].casefold().rstrip("s")
            unit = unit if amount == 1 else unit + "s"
            command = f"criar compromisso Temporizador de {amount} {unit} em {amount} {unit}"
        command = self._normalize_spoken_reminder(command)
        for original, canonical in {
            "criar": "criar",
            "cancelar": "cancelar",
            "adiar": "adiar",
            "reagendar": "reagendar",
            "retomar": "retomar",
            "crie": "criar",
            "adicione": "criar",
            "adicionar": "criar",
            "cancele": "cancelar",
            "adie": "adiar",
            "reagende": "reagendar",
            "retome": "retomar",
        }.items():
            command = re.sub(
                rf"^{original}\s+(?:um\s+|o\s+)?compromisso\b",
                canonical + " compromisso",
                command,
                flags=re.I,
            )
        if re.match(r"^(criar|cancelar|adiar|reagendar|retomar) compromisso\b", command, re.I):
            agenda = self._require("agenda")
            self._today(zone)
            relative = re.search(
                r"\s+(?:para\s+)?(depois de amanh[ãa]|amanh[ãa]|hoje) [àa]s (\d{2}:\d{2})[.!?]*$",
                command,
                re.I,
            )
            if relative:
                command = (
                    command[: relative.start()]
                    + " para "
                    + self._date(relative[1], zone)
                    + " às "
                    + relative[2]
                )
            command = command.rstrip(".!? ")
            review = agenda.parse(command, zone)
            parameters = {"draft_id": review["draft_id"], "draft_hash": review["draft_hash"]}
            return self._seal(
                "agenda",
                "apply",
                parameters,
                {
                    "operation": review["action"],
                    "item": review["item"],
                    "due_iso": review["due_iso"],
                    "time_zone": zone,
                },
            )
        raise ValueError(
            "Comando incompleto/não suportado. Digite 'ajuda comandos' para os formatos aceitos."
        )

    _PLUGIN_STATES = {
        "approved": "aprovado", "new": "não aprovado", "changed": "alterado depois da aprovação",
        "invalid": "inválido", "missing": "arquivo ausente",
    }

    def _agent_status(self):
        if self.agents is None or self.capabilities.status("agents").state is not CapabilityState.READY:
            raise ValueError("Agentes revisados indisponíveis neste projeto.")
        status = self.agents.status()
        telemetry = status["telemetry"]
        rows = [
            f"• {s['title']} ({s['state']}) — "
            f"{sum(st['state'] == 'completed' for st in s['steps'])}/{len(s['steps'])} etapas"
            for s in status["sessions"][:5]
        ]
        return (
            "Consulta local, sem executar etapas. "
            f"Sessões: {telemetry['active_sessions']} ativa(s), "
            f"{telemetry['completed_sessions']} concluída(s), "
            f"{telemetry['uncertain_steps']} etapa(s) incerta(s), "
            f"média {telemetry['average_step_ms']} ms/etapa. "
            "Cada passo exige confirmação individual em Tarefas → Agentes revisados."
            + ("\n" + "\n".join(rows) if rows else "")
        )

    def _proactive_status(self):
        if (
            self.proactive is None
            or self.capabilities.status("proactive").state is not CapabilityState.READY
        ):
            raise ValueError("Monitor de logs e sugestões proativas indisponíveis neste projeto.")
        snap = self.proactive.status()
        monitor = snap["log_monitor"]
        counts = monitor["counts"]
        eligible = [item for item in snap["candidates"] if item["eligible"]][:3]
        lines = [f"• {item['title']} ({item['priority']})" for item in eligible]
        return (
            "Consulta local, sem executar ações. "
            f"Monitor de logs ({monitor['severity']}): {counts['events_24h']} evento(s) em 24h, "
            f"{counts['failed_24h']} falha(s), {counts['uncertain_total']} incerto(s), "
            f"{counts['tasks_overdue']} tarefa(s) vencida(s). "
            "Sugestões em Início → Monitor operacional exigem clique."
            + ("\n" + "\n".join(lines) if lines else "")
        )

    def _plugin_info(self, name):
        catalog = self._require("plugins")
        entry = next((p for p in catalog.status()["plugins"] if p["id"] == name), None)
        if entry is None:
            raise ValueError(f"Plugin {name} não encontrado na pasta de plugins.")
        if entry["state"] != "approved":
            state_label = self._PLUGIN_STATES.get(entry["state"], entry["state"])
            return (
                f"Plugin {name} está {state_label}; comandos não disponíveis por voz até "
                "revisar e aprovar em Sistema → Plugins."
            )
        rows = []
        for cmd in (entry.get("manifest") or {}).get("commands", []):
            params = ", ".join(
                f"{p['name']}:{p['type']}{'*' if p.get('required', True) else ''}"
                for p in cmd.get("parameters", [])
            )
            rows.append(f"• {cmd['name']} ({params or 'sem parâmetros'})")
        return (
            f"Consulta local, sem executar nada. Comandos aprovados de {name}:\n"
            + ("\n".join(rows) if rows else "Nenhum comando declarado.")
        )

    @classmethod
    def _plugin_value(cls, kind, raw, name, *, spoken=False):
        try:
            if kind == "str":
                return raw
            if kind == "int":
                if spoken:
                    val = cls._spoken_int(raw)
                    if val is not None and abs(val) <= 2**53:
                        return val
                elif re.fullmatch(r"-?\d{1,16}", raw):
                    return int(raw)
            if kind == "float" and re.fullmatch(r"-?\d{1,15}(?:\.\d{1,15})?", raw):
                return float(raw)
            if kind == "bool" and raw.casefold() in {
                "true", "sim", "verdadeiro", "false", "não", "nao", "falso"
            }:
                if spoken or raw.casefold() in {"true", "sim", "false", "não", "nao"}:
                    return raw.casefold() in {"true", "sim", "verdadeiro"}
        except ValueError:
            pass
        raise ValueError(f"O argumento {name} não é {kind} válido.")

    @classmethod
    def _parse_spoken_arguments(cls, spec, raw_clause):
        if not raw_clause:
            return {}
        if re.search(r"[;\n|`]|&&|\|\||\$\(", raw_clause):
            raise ValueError("Separadores e símbolos de shell não são aceitos em comandos.")
        declared = {p["name"]: p["type"] for p in spec["parameters"]}
        if not declared:
            raise ValueError("Este comando não aceita argumentos.")
        names_alt = "|".join(sorted((re.escape(name) for name in declared), key=len, reverse=True))
        marker = re.compile(
            rf"(?:^|\s+(?:e\s+|,\s*)?)({names_alt})\s+(?:igual\s+a\s+|valendo\s+|como\s+|=\s*)?",
            re.I,
        )
        matches = list(marker.finditer(raw_clause))
        if not matches or raw_clause[: matches[0].start()].strip():
            raise ValueError(
                "Informe os parâmetros declarados pelo nome, ex.: 'com texto oi' "
                "ou 'executar plugin nome comando chave=valor'."
            )
        arguments = {}
        for idx, match in enumerate(matches):
            key = match[1].casefold()
            if key in arguments:
                raise ValueError(f"Argumento repetido ou não declarado: {key}.")
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_clause)
            raw_val = raw_clause[match.end() : end].strip()
            raw_val = re.sub(r"[\s,]+$", "", raw_val)
            if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] == '"':
                raw_val = raw_val[1:-1]
            if not raw_val:
                raise ValueError(f"Informe o valor de {key}.")
            arguments[key] = cls._plugin_value(declared[key], raw_val, key, spoken=True)
        return arguments

    def _spoken_plugin_proposal(self, name, command, raw_clause):
        if re.search(r"[;\n|`]|&&|\|\||\$\(", raw_clause or ""):
            raise ValueError("Separadores e símbolos de shell não são aceitos em comandos.")
        catalog = self._require("plugins")
        spec = catalog.command_spec(name, command)
        arguments = self._parse_spoken_arguments(spec, raw_clause)
        review = catalog.prepare("call", {"name": name, "command": command, "arguments": arguments})
        preview = review["preview"]
        return self._seal(
            "plugins",
            "call",
            {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            {
                "operation": f"Executar o plugin {name}, comando {command}",
                "plugin": name,
                "command": command,
                "arguments": preview["arguments"],
                "hash": preview["sha256"][:12],
                "permissions": sorted(preview["permission_labels"].values()),
                "effect": preview["effect"],
            },
        )

    def _plugin_proposal(self, name, command, raw_arguments):
        catalog = self._require("plugins")
        try:
            spec = catalog.command_spec(name, command)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        kinds = {p["name"]: p["type"] for p in spec["parameters"]}
        arguments = {}
        for found in self._PLUGIN_ARG.finditer(raw_arguments or ""):
            key = found[1].casefold()
            if key in arguments or key not in kinds:
                raise ValueError(f"Argumento repetido ou não declarado: {key}.")
            arguments[key] = self._plugin_value(kinds[key], found[2] if found[2] is not None else found[3], key)
        review = catalog.prepare("call", {"name": name, "command": command, "arguments": arguments})
        preview = review["preview"]
        return self._seal(
            "plugins",
            "call",
            {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            {
                "operation": f"Executar o plugin {name}, comando {command}",
                "plugin": name,
                "command": command,
                "arguments": preview["arguments"],
                "hash": preview["sha256"][:12],
                "permissions": sorted(preview["permission_labels"].values()),
                "effect": preview["effect"],
            },
        )

    def _seal(self, capability, action, parameters, display, binding=None, extra=None):
        value = {
            "capability": capability,
            "action": action,
            "parameters": parameters,
            "display": display,
            "binding": binding,
        }
        if extra:
            value["extra"] = extra
        identifier, signature = secrets.token_hex(16), fingerprint(value)
        self._pending[identifier] = {
            "value": deepcopy(value),
            "hash": signature,
            "expires": time.monotonic() + 300,
        }
        return {
            "request_id": identifier,
            "payload_hash": signature,
            "capability": capability,
            "action": action,
            "data": deepcopy(display),
            "expires_in": 300,
            # Undoing a just-made local action is level 1 in the autonomy policy.
            "undo": bool(extra and extra.get("undo") is True),
        }

    def summary(self, parameters):
        value = self._draft(parameters)
        return (
            f"Comando local revisado: {value['capability']} / {value['action']}. "
            "Executar somente os dados vinculados à prévia; sem outras ações."
        )

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != fingerprint(item["value"])
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item["value"]

    def _release(self, item):
        if item["value"]["capability"] == "agenda" and self.agenda:
            self.agenda.discard_review(item["value"]["parameters"])
        if item["value"]["capability"] == "plugins" and self.plugins:
            self.plugins.discard_review(item["value"]["parameters"])

    def _expire(self):
        for key, item in list(self._pending.items()):
            if item["expires"] <= time.monotonic():
                self._release(self._pending.pop(key))

    def discard(self, parameters):
        item = self._pending.pop(parameters.get("request_id"), None)
        if item:
            self._release(item)

    def discard_all(self):
        for item in list(self._pending.values()):
            self._release(item)
        self._pending.clear()
        self._undo_clear()
        self._routine_reset()

    def __call__(self, proposal):
        if proposal.capability != "commands" or proposal.action != "apply":
            return ExecutionReceipt(
                EffectState.FAILED, "Comando local inválido.", {"execution_skipped": True}
            )
        item = None
        try:
            value = self._draft(proposal.parameters)
            item = self._pending.pop(proposal.parameters["request_id"])
            executor = self._require(value["capability"])
            if value["binding"]:
                if value["capability"] == "tasks":
                    current = next(
                        (
                            task
                            for task in self.tasks.list()
                            if task["id"] == value["parameters"]["task_id"]
                        ),
                        None,
                    )
                else:
                    current = self.notes.read(value["parameters"]["note_id"])
                if current is None or fingerprint(current) != value["binding"]:
                    raise ValueError(
                        "Alvo mudou desde a revisão. Atualize e prepare nova proposta."
                    )
        except (ValueError, OSError, TypeError, KeyError) as exc:
            if item:
                self._release(item)
            return ExecutionReceipt(EffectState.FAILED, str(exc)[:600], {"execution_skipped": True})
        # An executor that raises may have changed anything, so nothing stays undoable.
        previous, self._undo = self._undo, None
        try:
            # Delegate exceptions reach CoreRuntime and remain UNCERTAIN: an
            # executor may have changed data before failing.
            receipt = executor(
                ActionProposal(
                    value["capability"],
                    value["action"],
                    value["parameters"],
                    "Ação local explicitamente revisada na conversa.",
                    id=proposal.id,
                )
            )
        finally:
            if item:
                self._release(item)
        self._record_undo(value, receipt, proposal.id, previous)
        if isinstance(receipt, ExecutionReceipt):
            # The shared execution history names the reviewed inner action, never the typed text.
            receipt = ExecutionReceipt(
                receipt.state,
                receipt.message,
                {
                    **receipt.evidence,
                    "command_capability": value["capability"],
                    "command_action": value["action"],
                },
                receipt.id,
            )
        return receipt
