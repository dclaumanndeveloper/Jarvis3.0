"""Reviewed Telegram bot connection, one-off sends and a period-bound send grant."""

import hashlib
import json
import secrets
import subprocess
import sys
import time
from copy import deepcopy

from .capabilities import CapabilityState
from .receipts import EffectState, ExecutionReceipt
from .telegram_auto import (
    MAX_MESSAGES,
    MIN_SPACING,
    TelegramAuto,
    parse_briefing,
    validate,
    validate_days,
)
from .telegram_file import read_checked
from pathlib import Path

from .telegram_groups import MAX_BATCH, TelegramGroups
from .telegram_worker import CHAT, TOKEN, valid_text

ACTIONS = (
    "connect",
    "disconnect",
    "send_test",
    "send_briefing",
    "authorize",
    "diagnose",
    "read_messages",
    "send_file",
    "add_group",
    "send_group",
    "send_text",
    "delete_sent",
)
DELETE_WINDOW = 47 * 3600  # the Bot API lets a bot delete its own messages for 48 h
MAX_SENT = 20
MAX_MESSAGES_HELD = 50
MESSAGE_TTL = 1800.0  # received text is forgotten after 30 minutes
KIND_LABELS = {
    "manual": "lembretes da agenda e itens manuais",
    "page_monitor": "alertas de monitoramento de páginas",
    "task": "prazos de tarefas",
}
TEST_TEXT = "Mensagem de teste do Jarvis 3.0. Se você a recebeu, o envio revisado funciona."
REASONS = {
    "absent": "Conexão ausente neste projeto; conecte o bot antes de enviar. Nada foi enviado.",
    "vault": "Cofre do sistema indisponível ou bloqueado; instale o extra telegram e "
    "habilite o cofre. Nada foi enviado ou guardado.",
    "rejected": "O Telegram recusou o pedido. Confira o token, o ID do chat e se você já "
    "iniciou a conversa com o bot. Nada foi enviado ou guardado.",
    "offline": "Sem conexão com api.telegram.org. Nada foi enviado ou guardado.",
    "changed": "O arquivo mudou, sumiu ou deixou de ser permitido depois da revisão. Nada foi enviado.",
}


class TelegramError(ValueError):
    """Worker failed; ``applied`` tells whether a message or a vault change may exist."""

    def __init__(self, applied, reason=None):
        super().__init__("Telegram indisponível.")
        self.applied, self.reason = applied, reason


def run_telegram_worker(value):
    """Run one operation with a fifteen-second deadline; never retried here."""
    writes = value.get("action") not in {"probe", "diagnose", "read_messages", "poll_updates"}
    child = subprocess.Popen(
        [sys.executable, "-m", "jarvis_core.telegram_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        deadline = 60 if value.get("action") == "send_document" else (
            35 if value.get("action") == "poll_updates" else 15
        )
        output, _ = child.communicate(input=json.dumps(value).encode(), timeout=deadline)
        limit = 65536 if value.get("action") in {"poll_updates", "read_messages"} else 4096
        result = json.loads(output) if len(output) <= limit else None
    except (subprocess.TimeoutExpired, ValueError, OSError):
        # Silence, garbage or deadline after a write request may hide an effect.
        raise TelegramError(writes) from None
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=2)
    if not isinstance(result, dict) or result.get("ok") is not True or child.returncode:
        applied = result.get("applied") if isinstance(result, dict) else None
        reason = result.get("reason") if isinstance(result, dict) else None
        raise TelegramError(
            applied if isinstance(applied, bool) else writes,
            reason if isinstance(reason, str) else None,
        )
    return result


def _check_messages(value):
    """The parent never trusts the worker's shape either."""
    if not isinstance(value, dict) or not {"messages", "ignored", "next_offset"} <= set(value):
        raise ValueError("leitura inválida")
    messages, ignored, following = value["messages"], value["ignored"], value["next_offset"]
    if not isinstance(messages, list) or len(messages) > 10:
        raise ValueError("leitura inválida")
    clean = []
    for entry in messages:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"id", "date", "text"}
            or type(entry["id"]) is not int
            or type(entry["date"]) is not int
            or not isinstance(entry["text"], str)
            or not 1 <= len(entry["text"]) <= 1000
            or "\0" in entry["text"]
        ):
            raise ValueError("leitura inválida")
        clean.append(dict(entry))
    if type(ignored) is not int or not 0 <= ignored <= 10:
        raise ValueError("leitura inválida")
    if following is not None and (type(following) is not int or not 0 < following <= 2**53):
        raise ValueError("leitura inválida")
    return {"messages": clean, "ignored": ignored, "next_offset": following}


_KINDS = {"private": "conversa privada", "group": "grupo", "supergroup": "supergrupo", "channel": "canal"}


def _check_diagnosis(value):
    """The parent never trusts the worker's shape either."""
    if not isinstance(value, dict) or set(value) != {
        "bot_username", "chat_reachable", "chat_kind", "bot_status", "can_post", "webhook", "pending_updates",
    }:
        raise ValueError("diagnóstico inválido")
    username = value["bot_username"]
    if not isinstance(username, str) or len(username) > 64:
        raise ValueError("diagnóstico inválido")
    for key in ("chat_reachable",):
        if type(value[key]) is not bool:
            raise ValueError("diagnóstico inválido")
    for key in ("can_post", "webhook"):
        if value[key] is not None and type(value[key]) is not bool:
            raise ValueError("diagnóstico inválido")
    kind, status, pending = value["chat_kind"], value["bot_status"], value["pending_updates"]
    if kind is not None and kind not in {*_KINDS, "other"}:
        raise ValueError("diagnóstico inválido")
    if status is not None and status not in {"creator", "administrator", "member", "restricted", "left", "kicked"}:
        raise ValueError("diagnóstico inválido")
    if pending is not None and (type(pending) is not int or not 0 <= pending <= 10**9):
        raise ValueError("diagnóstico inválido")
    return dict(value)


def _hints(report):
    """Plain Portuguese findings and what to do about each, from checked fields only."""
    name = f"@{report['bot_username']}" if report["bot_username"] else "O bot"
    lines = [f"{name} existe e o token é válido."]
    if not report["chat_reachable"]:
        lines.append(
            "O chat não foi encontrado: confira o ID e, em conversa privada, envie uma mensagem ao bot; "
            "em grupo, adicione o bot."
        )
    else:
        kind = _KINDS.get(report["chat_kind"], "chat")
        lines.append(f"O chat é {kind} e o bot o alcança.")
        if report["can_post"] is False:
            lines.append(
                "O bot não pode escrever nele: em grupo, devolva as permissões; em canal, torne o bot "
                "administrador com permissão de publicar."
            )
        elif report["can_post"] is True:
            lines.append("O bot pode escrever nele.")
    if report["webhook"] is True:
        lines.append("Há um webhook configurado no bot, o que impediria ler mensagens por consulta.")
    elif report["webhook"] is False:
        lines.append("Sem webhook.")
    return lines


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class Telegram:
    """Executor for capability ``telegram``; every action is one confirmed proposal.

    Nothing touches the vault or the network at startup: the connection state
    is unknown until an explicit check, connect or send in this session. The
    token is sealed in RAM only between review and confirmation, then lives in
    the OS vault and is read exclusively by the worker.
    """

    def __init__(
        self,
        workspace,
        capabilities,
        productivity,
        *,
        worker=run_telegram_worker,
        clock=time.time,
        auto_poll=None,
        auto_spacing=None,
    ):
        if not workspace.is_absolute():
            raise ValueError("Projeto deve ser absoluto.")
        self.workspace, self.project_id = str(workspace), workspace.name
        self.capabilities, self.productivity, self._worker = capabilities, productivity, worker
        self._pending, self._connection, self._chat = {}, "unknown", ""
        self._diagnosis = None  # RAM only: the last channel check, never persisted
        self._clock = clock
        self._messages, self._offset, self._ignored = [], None, 0  # RAM only, untrusted text
        self._sent = []  # RAM only (phase 16.3): messages this session sent, to undo within 48 h
        options = {}
        if auto_poll is not None:
            options["poll"] = auto_poll
        if auto_spacing is not None:
            options["spacing"] = auto_spacing
        store = workspace / "telegram-auto.json"  # outside the backup roots, never holds text
        self.auto = TelegramAuto(productivity, self._send_text, clock=clock, store=store, **options)
        self.auto.restore()

    def _send_text(self, text):
        return self._worker({"workspace": self.workspace, "action": "send", "text": text})

    def _require(self):
        if self.capabilities.status("telegram").state is not CapabilityState.READY:
            raise ValueError("Telegram indisponível.")

    def _groups(self):
        try:
            return TelegramGroups(Path(self.workspace)).public(), None
        except (OSError, ValueError, TypeError, KeyError):
            return [], "Lista de grupos inválida; o arquivo foi preservado e nada é enviado a grupos."

    def status(self):
        groups, groups_error = self._groups()
        return {
            "groups": groups,
            "groups_error": groups_error,
            "connection": self._connection,
            "chat": self._chat,
            "pending": len(self._pending),
            "auto": self.auto.status(),
            "diagnosis": deepcopy(self._diagnosis),
            "messages": self._visible_messages(),
            "messages_ignored": self._ignored,
            "sent": self._sent_listing(),
        }

    def _sent_listing(self):
        now = self._clock()
        return [
            {
                "key": item["key"],
                "label": item["label"],
                "preview": item["preview"],
                "minutes": int((now - item["at"]) // 60),
                "can_delete": now - item["at"] < DELETE_WINDOW,
            }
            for item in reversed(self._sent)
        ]

    def _visible_messages(self):
        """Received text is untrusted data held for a short time; it is never an instruction."""
        now = self._clock()
        self._messages = [item for item in self._messages if now - item["at"] < MESSAGE_TTL]
        return [{key: item[key] for key in ("id", "date", "text")} for item in self._messages]

    def recent_messages(self):
        """RAM only, no network: the messages already read, still untrusted (phase 15.2)."""
        return self._visible_messages()

    def rule_items(self):
        """Phase 16.2: messages already read, as rule inputs only (RAM, no network, untrusted)."""
        return [
            {
                "id": "telegram:" + str(item["id"])[:40],
                "kind": "telegram_message",
                "title": "Mensagem do Telegram",
                "body": str(item["text"])[:500],
            }
            for item in self._visible_messages()[:20]
        ]

    def clear_messages(self):
        """Forget what was read; removing data needs no confirmation."""
        self._require()
        self._messages, self._ignored = [], 0
        return self.status()

    def _remember(self, result):
        connected, chat = result.get("connected"), result.get("chat")
        if type(connected) is not bool or not isinstance(chat, str) or len(chat) > 8:
            raise TelegramError(True)
        self._connection, self._chat = ("connected" if connected else "absent"), chat

    def check(self):
        """Explicit, read-only vault probe; no network and no secret returned."""
        self._require()
        if self.auto.busy:
            raise ValueError("Envio automático em andamento; aguarde alguns segundos.")
        try:
            self._remember(self._worker({"workspace": self.workspace, "action": "probe"}))
        except TelegramError as error:
            self._connection, self._chat = "unknown", ""
            raise ValueError(REASONS.get(error.reason, "Não foi possível consultar o cofre.")) from None
        return self.status()

    def _expire(self):
        for key, item in list(self._pending.items()):
            if item["expires"] <= time.monotonic():
                self._pending.pop(key)

    def prepare(self, action, payload):
        self._require()
        self._expire()
        if action not in ACTIONS or not isinstance(payload, dict):
            raise ValueError("Ação de Telegram inválida.")
        if len(self._pending) >= 5:
            raise ValueError("Limite de cinco revisões; descarte as anteriores.")
        request, preview = {"workspace": self.workspace}, {"action": action}
        if action == "connect":
            token, chat_id = payload.get("token"), payload.get("chat_id")
            if not isinstance(token, str) or not TOKEN.fullmatch(token.strip()):
                raise ValueError("Token do bot inválido. Use o token completo do BotFather.")
            if not isinstance(chat_id, str) or not CHAT.fullmatch(chat_id.strip()):
                raise ValueError("ID do chat deve ser numérico.")
            request.update(action="save", token=token.strip(), chat_id=chat_id.strip())
            preview.update(
                chat="…" + chat_id.strip()[-4:],
                token="…" + token.strip()[-4:],
                effect="Consulta o Telegram para validar o token e guarda token e chat no "
                "cofre do sistema, somente para este projeto. Nenhuma mensagem é enviada.",
            )
        elif action == "authorize":
            if self._connection != "connected":
                raise ValueError(
                    "Conecte o bot ou consulte a conexão guardada antes de autorizar o envio automático."
                )
            briefing = parse_briefing(payload.get("briefing_at"), payload.get("time_zone"))
            hours, kinds = validate(
                payload.get("hours"), payload.get("kinds"), briefing=briefing is not None
            )
            days = validate_days(payload.get("persist_days"))
            request.update(
                action="auto", hours=hours, kinds=list(kinds), briefing=list(briefing or ())
            )
            if days is not None:
                request.update(days=days)
            what = []
            if kinds:
                what.append(
                    "o título e o texto de cada pendência NOVA de {} serão enviados sozinhos ao "
                    "chat acima. Pendências que já existem agora nunca são enviadas".format(
                        ", ".join(KIND_LABELS[kind] for kind in kinds)
                    )
                )
            if briefing:
                what.append(
                    "o resumo do dia (contagem de tarefas, objetivo e próximo passo do projeto e "
                    "as pendências abertas, com títulos e textos) será enviado {} às {} "
                    "({}), no próximo horário assim; se o Jarvis estiver fechado nessa hora e "
                    "voltar até 30 minutos depois, ele ainda sai, e depois disso não sai".format(
                        "todos os dias" if days else "uma vez", briefing[0], briefing[1]
                    )
                )
            if days:
                hours = days * 24
                scope = (
                    "A autorização é guardada num arquivo local deste projeto (fora do backup, só com "
                    "origens, prazo, contadores e identificadores das pendências já vistas, nunca o "
                    "texto) e é retomada ao reabrir o Jarvis, apenas dentro do prazo e do limite; "
                    "a retomada é registrada na auditoria. Trocar de projeto, trocar a conexão, "
                    "restaurar um backup ou parar apaga o arquivo. Se o Jarvis fechar durante um "
                    "envio, ele não é repetido: a autorização termina como incerta."
                )
                limit = MAX_MESSAGES * days
            else:
                scope = (
                    "A autorização vale só nesta sessão: reiniciar o Jarvis, trocar a conexão ou "
                    "restaurar um backup a encerra, e você pode pará-la a qualquer momento."
                )
                limit = MAX_MESSAGES
            preview.update(
                hours=hours,
                kinds=list(kinds),
                briefing_at=briefing[0] if briefing else None,
                time_zone=briefing[1] if briefing else None,
                persist_days=days,
                chat=self._chat,
                effect="Por até {} h a partir da confirmação: {}. No máximo {} mensagens, com {} s "
                "entre elas. {} Você pode parar a qualquer momento. "
                "Cada envio tem recibo e auditoria, sem o texto. Recusa ou resultado incerto "
                "encerra tudo, sem nova tentativa.".format(
                    hours, "; ".join(what), limit, int(MIN_SPACING), scope
                ),
            )
        elif action == "diagnose":
            request.update(action="diagnose")
            preview.update(
                chat=self._chat or "chat guardado no cofre",
                effect="Consulta o Telegram (getMe, getChat, getChatMember e getWebhookInfo) para ver se "
                "o token vale, que tipo de chat é, se o bot pode escrever nele e se há webhook. Nenhuma "
                "mensagem é enviada e nada é guardado; o título do chat e as mensagens nunca são lidos. "
                "O Telegram vê o seu IP e o horário.",
            )
        elif action == "read_messages":
            request.update(action="read_messages", offset=self._offset)
            preview.update(
                chat=self._chat or "chat guardado no cofre",
                effect="Pede ao Telegram (getUpdates) até 10 mensagens de texto pendentes do bot. "
                "Só as do chat configurado são mantidas; as de outros chats são contadas e "
                "descartadas. Nomes, fotos, arquivos e títulos nunca são lidos. O texto fica só "
                "na memória por 30 minutos, é mostrado como dado não confiável e nunca é "
                "executado nem respondido. O que já foi lido deixa de ser entregue pelo "
                "Telegram na leitura seguinte. O Telegram vê o seu IP e o horário.",
            )
        elif action == "send_file":
            data, facts = read_checked(payload.get("path"), self.workspace)
            del data
            request.update(action="send_document", path=facts["path"], sha256=facts["sha256"])
            preview.update(
                chat=self._chat or "chat guardado no cofre",
                file={key: facts[key] for key in ("path", "name", "size", "sha256")},
                effect="O CONTEÚDO deste arquivo sai do computador para o Telegram e fica no chat "
                "configurado, onde não dá para apagar daqui. Só este arquivo, até 5 MB, de tipo "
                "comum de documento ou imagem; nada da pasta de dados do Jarvis nem com nome de "
                "segredo. O SHA-256 acima identifica o conteúdo revisado: se o arquivo mudar "
                "antes da confirmação, nada é enviado. Envio único, sem repetição automática.",
            )
        elif action == "add_group":
            label, chat = TelegramGroups(Path(self.workspace)).check_new(
                payload.get("label"), payload.get("chat_id")
            )
            request = {"action": "add_group", "label": label, "chat_id": chat}
            preview.update(
                group=label,
                chat="…" + chat[-4:],
                effect="Acrescenta este grupo à lista local de destinos, com o nome que você escolheu. "
                "Nada é enviado agora; cada mensagem para ele continua com revisão própria. O título "
                "do grupo no Telegram não é lido. O bot precisa estar no grupo para conseguir enviar.",
            )
        elif action == "send_group":
            group = TelegramGroups(Path(self.workspace)).find(payload.get("group"))
            if group is None:
                raise ValueError("Grupo não encontrado na lista; adicione-o antes.")
            text = payload.get("text")
            if not isinstance(text, str) or not text.strip() or not valid_text(text):
                raise ValueError("Mensagem de 1 a 4096 caracteres.")
            request.update(action="send_to", chat_id=group["chat_id"], text=text)
            preview.update(
                text=text,
                group=group["label"],
                chat="…" + group["chat_id"][-4:],
                effect="ATENÇÃO — VAI PARA UM GRUPO: todos os membros do grupo "
                f"“{group['label']}” veem o texto acima, e daqui não dá para apagar. Envio único, sem "
                "repetição automática.",
            )
        elif action == "send_text":
            text = payload.get("text")
            if not isinstance(text, str) or not text.strip() or not valid_text(text):
                raise ValueError("Mensagem de 1 a 4096 caracteres.")
            request.update(action="send", text=text)
            preview.update(
                text=text,
                chat=self._chat or "chat guardado no cofre",
                effect="O texto acima sai deste computador para o Telegram e fica no chat "
                "configurado. Envio único, sem repetição automática.",
            )
        elif action == "delete_sent":
            sent = next((item for item in self._sent if item["key"] == payload.get("key")), None)
            if sent is None:
                raise ValueError("Mensagem não encontrada entre as enviadas nesta sessão.")
            if self._clock() - sent["at"] >= DELETE_WINDOW:
                raise ValueError("Passaram 48 horas; o Telegram não deixa mais o bot apagar esta mensagem.")
            request.update(action="delete", message_id=sent["message_id"], chat_id=sent["chat_id"])
            preview.update(
                text=sent["preview"],
                target=sent["label"],
                key=sent["key"],
                effect=f"ATENÇÃO — APAGA PARA TODOS esta mensagem em {sent['label']}. Quem já leu pode "
                "ter visto; apagar não desfaz uma notificação já entregue. Uma tentativa, sem repetição.",
            )
        elif action == "disconnect":
            request.update(action="forget")
            preview.update(effect="Remove token e chat do cofre deste projeto. Não apaga mensagens.")
        else:
            text = TEST_TEXT
            if action == "send_briefing":
                # ``snapshot`` builds the local briefing; ``read`` only returns the raw stored file.
                text = self.productivity.snapshot()["digest"] if self.productivity else None
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("Resumo local vazio; nada a enviar.")
                if len(text) > 4096:
                    raise ValueError("Resumo excede 4096 caracteres; resolva pendências antes.")
            if not valid_text(text):
                raise ValueError("Texto inválido para envio.")
            request.update(action="send", text=text)
            preview.update(
                text=text,
                chat=self._chat or "chat guardado no cofre",
                effect="O texto acima sai deste computador para o Telegram e fica no chat "
                "configurado. Envio único, sem repetição automática.",
            )
        identifier = secrets.token_hex(16)
        signature = _hash({"id": identifier, "request": request})
        self._pending[identifier] = {
            "request": request,
            "action": action,
            "hash": signature,
            "preview": preview,
            "expires": time.monotonic() + 300,
            "meta": {
                key: preview["file"][key] for key in ("size", "sha256")
            } if "file" in preview else {},
        }
        return {
            "request_id": identifier,
            "payload_hash": signature,
            "expires_in": 300,
            "preview": deepcopy(preview),
        }

    def prepare_batch(self, messages):
        """Up to five messages, each with its own review and its own confirmation (phase 15.7)."""
        self._require()
        self._expire()
        if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_BATCH:
            raise ValueError(f"Lote de 1 a {MAX_BATCH} mensagens.")
        if len(self._pending) + len(messages) > 5:
            raise ValueError("O lote não cabe nas cinco revisões abertas; descarte as anteriores.")
        reviews = []
        try:
            for index, message in enumerate(messages, 1):
                if not isinstance(message, dict):
                    raise ValueError(f"Mensagem {index} inválida.")
                group = message.get("group") or ""
                try:
                    if group:
                        reviews.append(self.prepare("send_group", {"group": group, "text": message.get("text")}))
                    else:
                        reviews.append(self.prepare("send_text", {"text": message.get("text")}))
                except ValueError as error:
                    raise ValueError(f"Mensagem {index}: {error}") from None
        except ValueError:
            for review in reviews:  # all or nothing: no half batch stays open
                self._pending.pop(review["request_id"], None)
            raise
        for index, review in enumerate(reviews, 1):
            review["preview"]["batch"] = f"{index} de {len(reviews)}"
        return {"batch": reviews}

    def remove_group(self, label):
        """Removing a destination needs no confirmation; pending reviews to it are dropped."""
        self._require()
        groups = TelegramGroups(Path(self.workspace))
        group = groups.find(label)
        if group is None or not groups.remove(label):
            raise ValueError("Grupo não encontrado na lista.")
        for key, item in list(self._pending.items()):
            if item["request"].get("chat_id") == group["chat_id"]:
                self._pending.pop(key)
        return self.status()

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != _hash({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def review_action(self, parameters):
        """The reviewed operation (``send_text``...), for the autonomy policy."""
        return self._draft(parameters)["action"]

    def summary(self, parameters):
        labels = {
            "connect": "validar o bot e guardar a conexão no cofre",
            "disconnect": "esquecer a conexão guardada",
            "send_test": "enviar a mensagem de teste",
            "send_briefing": "enviar o resumo local revisado",
            "authorize": "autorizar o envio automático de pendências novas, nos limites revisados",
            "diagnose": "diagnosticar o canal (somente leituras, sem enviar nada)",
            "read_messages": "ler mensagens pendentes do chat configurado (só leitura, dado não confiável)",
            "send_file": "enviar o arquivo revisado (conteúdo e SHA-256 conferidos) ao chat configurado",
            "add_group": "acrescentar um grupo à lista local de destinos (nada é enviado)",
            "send_group": "ENVIAR A MENSAGEM REVISADA A UM GRUPO (todos os membros veem)",
            "send_text": "enviar a mensagem revisada ao chat configurado",
            "delete_sent": "APAGAR PARA TODOS uma mensagem que o bot enviou nesta sessão",
        }
        return (
            f"Telegram revisado: {labels[self._draft(parameters)['action']]}. "
            "Executar somente os dados vinculados à prévia; sem outros envios."
        )

    def discard(self):
        """Drop every review; sealed tokens are released with them."""
        self._pending.clear()

    def auto_stop(self):
        """Revoke the send grant at once; revoking permission needs no confirmation."""
        self._require()
        self.auto.stop()
        return self.status()

    def reset(self):
        """Restore/switch: drop reviews and end any grant that referred to the old data."""
        self.discard()
        self._messages, self._offset, self._ignored, self._diagnosis = [], None, 0, None
        self._sent = []
        self.auto.stop("dados do projeto restaurados")

    def close(self):
        self.discard()
        self._messages, self._offset, self._ignored = [], None, 0
        self._sent = []
        self.auto.close()

    def drain_audit(self, record):
        self.auto.drain_audit(record)

    def _read(self, item, skipped):
        """Read-only fetch of pending messages of the configured chat; nothing is answered."""
        try:
            result = self._worker(item["request"])
            batch = _check_messages(result)
        except TelegramError as error:
            reason = (
                "O Telegram recusou a leitura: pode haver webhook ativo no bot ou outro programa "
                "lendo as mensagens. Use o diagnóstico do canal. Nada foi lido."
                if error.reason == "rejected"
                else REASONS.get(error.reason, "Telegram indisponível; nada foi lido.")
            )
            return ExecutionReceipt(EffectState.FAILED, reason, skipped)
        except (ValueError, TypeError, KeyError):
            return ExecutionReceipt(EffectState.FAILED, "Resposta de leitura inválida.", skipped)
        finally:
            item["request"].clear()
        now, known = self._clock(), {entry["id"] for entry in self._messages}
        fresh = [entry for entry in batch["messages"] if entry["id"] not in known]
        self._messages = (self._messages + [{**entry, "at": now} for entry in fresh])[
            -MAX_MESSAGES_HELD:
        ]
        self._ignored = min(self._ignored + batch["ignored"], 10**6)
        following = batch["next_offset"]
        if following is not None and (self._offset is None or following > self._offset):
            self._offset = following
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"{len(batch['messages'])} mensagem(ns) do chat configurado lida(s); "
            f"{batch['ignored']} de outros chats ou sem texto descartada(s). O texto é dado "
            "não confiável e nada foi executado nem respondido.",
            {
                "state_verified": True,
                "kind": "read_messages",
                "received": len(batch["messages"]),
                "ignored": batch["ignored"],
            },
        )

    def _diagnose(self, item, skipped):
        """Read-only channel check: the result is shown, never stored, and nothing is sent."""
        try:
            result = self._worker(item["request"])
            report = _check_diagnosis(result.get("diagnosis"))
        except TelegramError as error:
            return ExecutionReceipt(
                EffectState.FAILED,
                REASONS.get(error.reason, "Telegram indisponível; nada foi consultado."),
                skipped,
            )
        except (ValueError, TypeError, KeyError):
            return ExecutionReceipt(EffectState.FAILED, "Resposta de diagnóstico inválida.", skipped)
        finally:
            item["request"].clear()
        hints = _hints(report)
        self._diagnosis = {**report, "hints": hints}
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Diagnóstico concluído: " + " ".join(hints),
            {"state_verified": True, "kind": "diagnose"},
        )

    def _authorize(self, item, skipped):
        request = item["request"]
        try:
            if self._connection != "connected":
                raise ValueError("Conexão do bot não confirmada nesta sessão. Nada foi autorizado.")
            grant = self.auto.arm(
                request["hours"],
                request["kinds"],
                tuple(request["briefing"]) or None,
                request.get("days"),
            )
        except ValueError as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        finally:
            request.clear()
        parts = []
        if grant["kinds"]:
            parts.append(
                "pendências novas de: " + ", ".join(KIND_LABELS[kind] for kind in grant["kinds"])
            )
        if grant["briefing"]:
            parts.append(
                f"o resumo do dia às {grant['briefing']['at']} ({grant['briefing']['zone']})"
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Envio automático autorizado por até {grant['hours']} h para "
            + " e ".join(parts)
            + (
                f". Persistente por {grant['days']} dia(s): retomada ao reabrir o Jarvis, dentro "
                "do prazo e do limite."
                if grant["days"]
                else ". Vale só nesta sessão"
            )
            + "; nenhuma mensagem foi enviada agora.",
            {"state_verified": True, "kind": "authorize", "hours": grant["hours"]},
        )

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "telegram" or proposal.action != "apply":
                raise ValueError("Ação de Telegram inválida.")
            self._require()
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        action = item["action"]
        if action == "authorize":
            return self._authorize(item, skipped)
        if action == "diagnose":
            return self._diagnose(item, skipped)
        if action == "read_messages":
            return self._read(item, skipped)
        if action == "add_group":
            request = item["request"]
            try:
                TelegramGroups(Path(self.workspace)).add(request["label"], request["chat_id"])
            except (OSError, ValueError) as error:
                return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
            finally:
                request.clear()
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                "Grupo acrescentado à lista local; nada foi enviado.",
                {"state_verified": True, "kind": "add_group"},
            )
        if self.auto.busy:
            item["request"].clear()
            return ExecutionReceipt(
                EffectState.FAILED,
                "Envio automático em andamento; aguarde alguns segundos. Nada foi feito.",
                skipped,
            )
        target = item["request"].get("chat_id") if action == "send_group" else None
        try:
            result = self._worker(item["request"])
            if action == "delete_sent":
                if result.get("deleted") is not True:
                    raise TelegramError(True)
                self._sent = [entry for entry in self._sent if entry["key"] != item["preview"]["key"]]
                return ExecutionReceipt(
                    EffectState.CONFIRMED,
                    f"Mensagem apagada no Telegram ({item['preview']['target']}).",
                    {"state_verified": True, "kind": action},
                )
            if action in {"connect", "disconnect"}:
                self._remember(result)
                self.auto.stop("conexão do bot alterada")
                self._messages, self._offset, self._ignored = [], None, 0
                self._sent = []
                return ExecutionReceipt(
                    EffectState.CONFIRMED,
                    "Bot validado e conexão guardada no cofre do sistema."
                    if action == "connect"
                    else "Conexão removida do cofre deste projeto.",
                    {"state_verified": True, "kind": action},
                )
            identifier = result.get("message_id")
            if type(identifier) is not int or identifier <= 0:
                raise TelegramError(True)
            if action != "send_group":  # a group is not the configured chat
                self._remember({"connected": True, "chat": result.get("chat")})
            label = f"grupo “{item['preview'].get('group')}”" if action == "send_group" else "chat configurado"
            text = item["preview"].get("text") or item["preview"].get("name") or "arquivo"
            self._sent = (self._sent + [{
                "key": secrets.token_hex(8), "message_id": identifier, "chat_id": target,
                "label": label, "preview": " ".join(str(text).split())[:80], "at": self._clock(),
            }])[-MAX_SENT:]
        except TelegramError as error:
            if not error.applied:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    REASONS.get(error.reason, "Telegram indisponível; nada foi enviado ou guardado."),
                    skipped,
                )
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Operação interrompida; a mensagem pode ter sido entregue ou o cofre alterado. "
                "Confira o chat e a conexão antes de repetir. Sem nova tentativa automática.",
            )
        finally:
            item["request"].clear()
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Mensagem aceita pelo Telegram para o grupo revisado."
            if action == "send_group"
            else "Mensagem aceita pelo Telegram para o chat configurado.",
            {
                "state_verified": True,
                "kind": action,
                "message_id": identifier,
                **(
                    {"size": item["meta"]["size"], "sha256": item["meta"]["sha256"][:12]}
                    if action == "send_file"
                    else {}
                ),
            },
        )
