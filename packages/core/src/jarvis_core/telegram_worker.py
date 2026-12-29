"""One bounded Telegram or vault operation; the bot token stays in this process.

The parent sends a request over private stdin and reads one JSON line. The
token is read from the OS vault here, used for a single HTTPS call to
api.telegram.org and never printed, logged or returned.
"""

import hashlib
import json
import os
import re
import socket
import sys
from pathlib import Path
from threading import Timer
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .calendar_providers import NoRedirect
from .telegram_file import read_checked

API = "https://api.telegram.org/bot"
TOKEN = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,50}")
CHAT = re.compile(r"-?\d{1,20}")
_STATE = {"applied": False}
LIST_LIMIT = 262144  # a batch of updates is a list of messages; everything else stays at 64 KB
READ_BATCH = 10
POLL_BATCH = 20
MESSAGE_CHARS = 1000


class Refused(Exception):
    """Nothing was sent or stored; ``reason`` is a fixed word for the parent."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def valid_text(value):
    return isinstance(value, str) and 1 <= len(value) <= 4096 and "\0" not in value


def service(workspace):
    return "Jarvis3.Telegram." + hashlib.sha256(str(Path(workspace).resolve()).encode()).hexdigest()


def backend():
    from .calendar_auth import CalendarVault

    try:
        return CalendarVault.backend()
    except ValueError:
        raise Refused("vault") from None


def load(vault, name):
    raw = vault.get_password(name, "bot")
    if raw is None:
        raise Refused("absent")
    try:
        value = json.loads(raw) if len(raw) <= 400 else None
    except ValueError:
        value = None
    if (
        not isinstance(value, dict)
        or set(value) != {"token", "chat_id"}
        or not isinstance(value["token"], str)
        or not TOKEN.fullmatch(value["token"])
        or not isinstance(value["chat_id"], str)
        or not CHAT.fullmatch(value["chat_id"])
    ):
        raise Refused("vault")
    return value


def call(token, method, payload, *, opener=None, timeout=8):
    """One POST to a fixed host. HTTP 4xx is a definite refusal; the rest may have landed."""
    if method not in {
        "getMe",
        "sendMessage",
        "getChat",
        "getChatMember",
        "getWebhookInfo",
        "getUpdates",
        "deleteMessage",
        "getFile",
    }:
        raise ValueError("Método inválido.")
    request = Request(
        API + token + "/" + method,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    opener = opener or build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(LIST_LIMIT + 1 if method == "getUpdates" else 65537)
    except HTTPError as error:
        with error:
            # Provider bodies and the URL (which holds the token) are never echoed.
            if 400 <= error.code < 500 and error.code != 429:
                raise Refused("rejected") from None
            raise OSError("Telegram") from None
    except URLError as error:
        if isinstance(error.reason, (socket.gaierror, ConnectionRefusedError)):
            raise Refused("offline") from None
        raise OSError("Telegram") from None
    listing = method == "getUpdates"
    value = json.loads(raw) if len(raw) <= (LIST_LIMIT if listing else 65536) else None
    if not isinstance(value, dict) or value.get("ok") is not True:
        raise OSError("Telegram")
    result = value.get("result")
    if method == "deleteMessage":
        if result is not True:
            raise OSError("Telegram")
        return {"deleted": True}
    if not isinstance(result, list if listing else dict):
        raise OSError("Telegram")
    return result


def _upload_name(name):
    """A header-safe file name: no quotes, line breaks or control characters."""
    clean = "".join(c for c in str(name) if c.isprintable() and c not in '"\\/;')
    return clean[:120] or "arquivo"


def send_document(token, chat_id, name, data, *, opener=None):
    """One multipart upload to the fixed host; nothing but the file and the chat id goes out."""
    boundary = "jarvis" + os.urandom(12).hex()
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="disable_content_type_detection"'
        f"\r\n\r\ntrue\r\n--{boundary}\r\nContent-Disposition: form-data; "
        f'name="document"; filename="{_upload_name(name)}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode()
    body = head + data + f"\r\n--{boundary}--\r\n".encode()
    request = Request(
        API + token + "/sendDocument",
        data=body,
        headers={
            "Content-Type": "multipart/form-data; boundary=" + boundary,
            "Accept": "application/json",
        },
        method="POST",
    )
    opener = opener or build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=40) as response:
            raw = response.read(65537)
    except HTTPError as error:
        with error:
            if 400 <= error.code < 500 and error.code != 429:
                raise Refused("rejected") from None
            raise OSError("Telegram") from None
    except URLError as error:
        if isinstance(error.reason, (socket.gaierror, ConnectionRefusedError)):
            raise Refused("offline") from None
        raise OSError("Telegram") from None
    value = json.loads(raw) if len(raw) <= 65536 else None
    result = value.get("result") if isinstance(value, dict) and value.get("ok") is True else None
    if not isinstance(result, dict):
        raise OSError("Telegram")
    return result


def mask(chat_id):
    return "…" + chat_id[-4:]


BOT_NAME = re.compile(r"[A-Za-z0-9_]{3,64}")
CHAT_KINDS = {"private", "group", "supergroup", "channel"}
MEMBER_STATUS = {"creator", "administrator", "member", "restricted", "left", "kicked"}


_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def _clean(text):
    """Plain, bounded text: no control or bidirectional characters, never markup to run."""
    text = _CONTROLS.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    return text[:MESSAGE_CHARS]


def read_messages(token, chat_id, offset, http):
    """Pending text messages of the configured chat only, as untrusted data.

    Other chats are counted and dropped; sender names, titles and attachments are never read.
    ``offset`` (kept in RAM by the parent) acknowledges what an earlier read already returned.
    """
    payload = {"limit": READ_BATCH, "timeout": 0, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    updates = http(token, "getUpdates", payload)
    kept, ignored, last = [], 0, None
    for update in updates[:READ_BATCH]:
        identifier = update.get("update_id") if isinstance(update, dict) else None
        if type(identifier) is not int or identifier < 0:
            raise Refused("rejected")
        last = identifier if last is None else max(last, identifier)
        message = update.get("message")
        chat = message.get("chat") if isinstance(message, dict) else None
        sender = message.get("from") if isinstance(message, dict) else None
        text = message.get("text") if isinstance(message, dict) else None
        number, stamp = (message or {}).get("message_id"), (message or {}).get("date")
        if (
            not isinstance(chat, dict)
            or str(chat.get("id")) != chat_id
            or (isinstance(sender, dict) and sender.get("is_bot") is True)
            or not isinstance(text, str)
            or type(number) is not int
            or type(stamp) is not int
        ):
            ignored += 1
            continue
        clean = _clean(text)
        if not clean:
            ignored += 1
            continue
        kept.append({"id": number, "date": stamp, "text": clean})
    return {
        "messages": kept,
        "ignored": ignored,
        "next_offset": None if last is None else last + 1,
    }


def poll_conversation_updates(token, offset, http):
    """Long poll: devolve só campos mínimos; o canal filtra dono, chat privado e encaminhamento."""
    payload = {"limit": POLL_BATCH, "timeout": 20, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    updates = http(token, "getUpdates", payload)
    kept, last = [], None
    for update in updates[:POLL_BATCH]:
        identifier = update.get("update_id") if isinstance(update, dict) else None
        if type(identifier) is not int or identifier < 0:
            raise Refused("rejected")
        last = identifier if last is None else max(last, identifier)
        message = update.get("message")
        if not isinstance(message, dict):
            continue
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        sender = message.get("from") if isinstance(message.get("from"), dict) else {}
        text = message.get("text")
        voice = message.get("voice") if isinstance(message.get("voice"), dict) else None
        voice_id = ""
        if voice and isinstance(voice.get("file_id"), str) and 1 <= len(voice["file_id"]) <= 200:
            voice_id = voice["file_id"]
        kept.append(
            {
                "chat_id": str(chat.get("id")) if chat.get("id") is not None else "",
                "chat_type": chat.get("type") if isinstance(chat.get("type"), str) else "",
                "sender_id": str(sender.get("id")) if sender.get("id") is not None else "",
                "is_bot": sender.get("is_bot") is True,
                "forwarded": bool(
                    message.get("forward_origin")
                    or message.get("forward_from")
                    or message.get("forward_from_chat")
                    or message.get("forward_date")
                ),
                "text": _clean(text) if isinstance(text, str) else "",
                "voice_file_id": voice_id,
            }
        )
    return {
        "updates": kept,
        "next_offset": None if last is None else last + 1,
    }


def diagnose(token, chat_id, http):
    """Read-only checks of the channel. No message is sent, no title or text is read or returned."""

    def ask(method, payload):
        try:
            return http(token, method, payload)
        except Refused as refused:
            if refused.reason == "rejected":
                return None  # the provider says no: that is an answer, not a failure
            raise

    bot = http(token, "getMe", {})
    if bot.get("is_bot") is not True or type(bot.get("id")) is not int:
        raise Refused("rejected")
    username = bot.get("username")
    chat = ask("getChat", {"chat_id": chat_id})
    kind = None
    if chat is not None:
        kind = chat.get("type") if chat.get("type") in CHAT_KINDS else "other"
    status, can_post = None, None
    if chat is not None and kind == "private":
        can_post = True
    elif chat is not None:
        member = ask("getChatMember", {"chat_id": chat_id, "user_id": bot["id"]})
        value = member.get("status") if isinstance(member, dict) else None
        status = value if value in MEMBER_STATUS else None
        if status in {"creator", "member"}:
            can_post = kind != "channel"
        elif status == "administrator":
            can_post = kind != "channel" or member.get("can_post_messages") is True
        elif status == "restricted":
            can_post = member.get("can_send_messages") is True
        elif status in {"left", "kicked"}:
            can_post = False
    elif chat is None:
        can_post = False
    hook = ask("getWebhookInfo", {})
    pending = hook.get("pending_update_count") if isinstance(hook, dict) else None
    return {
        "bot_username": username if isinstance(username, str) and BOT_NAME.fullmatch(username) else "",
        "chat_reachable": chat is not None,
        "chat_kind": kind,
        "bot_status": status,
        "can_post": can_post,
        "webhook": bool(hook.get("url")) if isinstance(hook, dict) else None,
        "pending_updates": pending if type(pending) is int and 0 <= pending <= 10**9 else None,
    }


def operate(value, *, vault=None, http=call, upload=send_document):
    if not isinstance(value, dict) or not isinstance(value.get("workspace"), str):
        raise ValueError("Pedido inválido.")
    action, name = value.get("action"), service(value["workspace"])
    if action == "probe" and set(value) == {"workspace", "action"}:
        vault = vault or backend()
        try:
            return {"ok": True, "connected": True, "chat": mask(load(vault, name)["chat_id"])}
        except Refused as refused:
            if refused.reason != "absent":
                raise
            return {"ok": True, "connected": False, "chat": ""}
    if action == "forget" and set(value) == {"workspace", "action"}:
        vault = vault or backend()
        if vault.get_password(name, "bot") is not None:
            _STATE["applied"] = True
            vault.delete_password(name, "bot")
        if vault.get_password(name, "bot") is not None:
            raise OSError("vault")
        return {"ok": True, "connected": False, "chat": ""}
    if action == "save" and set(value) == {"workspace", "action", "token", "chat_id"}:
        token, chat_id = value["token"], value["chat_id"]
        if (
            not isinstance(token, str)
            or not TOKEN.fullmatch(token)
            or not isinstance(chat_id, str)
            or not CHAT.fullmatch(chat_id)
        ):
            raise ValueError("Pedido inválido.")
        vault = vault or backend()
        bot = http(token, "getMe", {})  # the token is checked before anything is stored
        if bot.get("is_bot") is not True:
            raise Refused("rejected")
        _STATE["applied"] = True
        vault.set_password(name, "bot", json.dumps({"token": token, "chat_id": chat_id}))
        if load(vault, name) != {"token": token, "chat_id": chat_id}:
            raise OSError("vault")
        return {"ok": True, "connected": True, "chat": mask(chat_id)}
    if action == "diagnose" and set(value) == {"workspace", "action"}:
        secret = load(vault or backend(), name)
        return {
            "ok": True,
            "diagnosis": diagnose(secret["token"], secret["chat_id"], http),
            "chat": mask(secret["chat_id"]),
        }
    if action == "poll_updates" and set(value) == {"workspace", "action", "offset"}:
        offset = value["offset"]
        if offset is not None and (type(offset) is not int or not 0 <= offset <= 2**53):
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)

        def long_http(token, method, payload):
            return call(token, method, payload, timeout=25)

        chosen = long_http if http is call else http
        result = poll_conversation_updates(secret["token"], offset, chosen)
        return {"ok": True, **result, "chat": mask(secret["chat_id"])}
    if action == "download_voice" and set(value) == {"workspace", "action", "file_id"}:
        file_id = value["file_id"]
        if not isinstance(file_id, str) or not 1 <= len(file_id) <= 200:
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)
        info = http(secret["token"], "getFile", {"file_id": file_id})
        path = info.get("file_path") if isinstance(info, dict) else None
        if not isinstance(path, str) or ".." in path or path.startswith("/"):
            raise Refused("rejected")
        from urllib.request import Request as UrlRequest
        from urllib.request import urlopen

        url = "https://api.telegram.org/file/bot" + secret["token"] + "/" + path
        with urlopen(UrlRequest(url), timeout=20) as reply:
            data = reply.read(2_000_001)
        if len(data) > 2_000_000:
            raise Refused("rejected")
        dest = Path(value["workspace"]) / "telegram-voice.ogg"
        dest.write_bytes(data)
        return {"ok": True, "path": str(dest), "bytes": len(data)}
    if action == "send_reply" and set(value) == {"workspace", "action", "chat_id", "text"}:
        chat_id, text = value["chat_id"], value["text"]
        if (
            not valid_text(text)
            or not isinstance(chat_id, str)
            or not CHAT.fullmatch(chat_id)
            or chat_id.startswith("-")
        ):
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)
        _STATE["applied"] = True
        try:
            result = http(
                secret["token"],
                "sendMessage",
                {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            )
        except Refused:
            _STATE["applied"] = False
            raise
        identifier = result.get("message_id")
        if type(identifier) is not int or identifier <= 0:
            raise OSError("Telegram")
        return {"ok": True, "message_id": identifier, "chat": mask(chat_id)}
    if action == "read_messages" and set(value) == {"workspace", "action", "offset"}:
        offset = value["offset"]
        if offset is not None and (type(offset) is not int or not 0 <= offset <= 2**53):
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)
        result = read_messages(secret["token"], secret["chat_id"], offset, http)
        return {"ok": True, **result, "chat": mask(secret["chat_id"])}
    if action == "send_document" and set(value) == {"workspace", "action", "path", "sha256"}:
        if not isinstance(value["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["sha256"]):
            raise ValueError("Pedido inválido.")
        try:
            data, facts = read_checked(value["path"], value["workspace"])
        except ValueError:
            raise Refused("changed") from None
        if facts["sha256"] != value["sha256"]:
            raise Refused("changed")  # the file is not the one that was reviewed
        secret = load(vault or backend(), name)
        _STATE["applied"] = True
        try:
            result = upload(secret["token"], secret["chat_id"], facts["name"], data)
        except Refused:
            _STATE["applied"] = False
            raise
        identifier = result.get("message_id")
        if type(identifier) is not int or identifier <= 0 or not isinstance(result.get("document"), dict):
            raise OSError("Telegram")
        return {"ok": True, "message_id": identifier, "chat": mask(secret["chat_id"])}
    if action == "send_to" and set(value) == {"workspace", "action", "chat_id", "text"}:
        # Phase 15.7: only a group the user added to this project's list, read again here.
        from pathlib import Path

        from .telegram_groups import TelegramGroups

        chat_id = value["chat_id"]
        listed = {item["chat_id"] for item in TelegramGroups(Path(value["workspace"])).read()}
        if not valid_text(value["text"]) or not isinstance(chat_id, str) or chat_id not in listed:
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)
        _STATE["applied"] = True
        try:
            result = http(
                secret["token"],
                "sendMessage",
                {"chat_id": chat_id, "text": value["text"], "disable_web_page_preview": True},
            )
        except Refused:
            _STATE["applied"] = False
            raise
        identifier = result.get("message_id")
        if type(identifier) is not int or identifier <= 0:
            raise OSError("Telegram")
        return {"ok": True, "message_id": identifier, "chat": mask(chat_id)}
    if action == "delete" and set(value) == {"workspace", "action", "message_id", "chat_id"}:
        # Phase 16.3: delete one message the bot sent, in the configured chat or a listed group.
        number, chat_id = value["message_id"], value["chat_id"]
        if type(number) is not int or number <= 0:
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)
        if chat_id is None:
            chat_id = secret["chat_id"]
        else:
            from pathlib import Path

            from .telegram_groups import TelegramGroups

            listed = {item["chat_id"] for item in TelegramGroups(Path(value["workspace"])).read()}
            if not isinstance(chat_id, str) or chat_id not in listed:
                raise ValueError("Pedido inválido.")
        _STATE["applied"] = True
        try:
            http(secret["token"], "deleteMessage", {"chat_id": chat_id, "message_id": number})
        except Refused:
            _STATE["applied"] = False
            raise
        return {"ok": True, "deleted": True}
    if action == "send" and set(value) == {"workspace", "action", "text"}:
        if not valid_text(value["text"]):
            raise ValueError("Pedido inválido.")
        secret = load(vault or backend(), name)
        _STATE["applied"] = True
        try:
            result = http(
                secret["token"],
                "sendMessage",
                {
                    "chat_id": secret["chat_id"],
                    "text": value["text"],
                    "disable_web_page_preview": True,
                },
            )
        except Refused:
            _STATE["applied"] = False
            raise
        identifier = result.get("message_id")
        if type(identifier) is not int or identifier <= 0:
            raise OSError("Telegram")
        return {"ok": True, "message_id": identifier, "chat": mask(secret["chat_id"])}
    raise ValueError("Pedido inválido.")


def main():
    Timer(40, lambda: os._exit(124)).start()
    try:
        raw = sys.stdin.buffer.read(16385)
        if len(raw) > 16384:
            raise ValueError("Entrada excessiva.")
        output = operate(json.loads(raw))
    except Refused as refused:
        output = {"ok": False, "applied": False, "reason": refused.reason}
    except Exception:
        # No token, chat, text, provider body or native diagnostics in the output.
        output = {"ok": False, "applied": _STATE["applied"]}
    sys.stdout.write(json.dumps(output))
    sys.stdout.flush()
    os._exit(0 if output["ok"] else 1)


if __name__ == "__main__":
    main()
