"""Telegram groups by a name you choose, and reviewed batches (phase 15.7).

The bot keeps one configured chat in the vault. Groups are an extra, local list of
``{label, chat_id}`` that you add with a reviewed confirmation; the group title is never read
from Telegram, the label is yours. The file holds no token or text, stays outside the backup
(like ``telegram-auto.json``, it only makes sense with the bot in this computer's vault) and is
re-read by the worker, which refuses any chat that is not in it.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

FILE = "telegram-groups.json"
MAX_GROUPS = 20
MAX_BATCH = 5
LABEL = re.compile(r"[^\x00-\x1f\x7f]{1,60}")
GROUP_CHAT = re.compile(r"-\d{5,20}")


def clean_label(value):
    label = " ".join(value.split()) if isinstance(value, str) else ""
    if not LABEL.fullmatch(label):
        raise ValueError("Nome do grupo de 1 a 60 caracteres, sem quebras de linha.")
    return label


def clean_chat(value):
    chat = value.strip() if isinstance(value, str) else ""
    if not GROUP_CHAT.fullmatch(chat):
        raise ValueError("ID do grupo deve ser numérico e negativo (por exemplo -1001234567890).")
    return chat


class TelegramGroups:
    def __init__(self, workspace):
        self.path = Path(workspace) / FILE

    def read(self):
        if self.path.is_symlink():
            raise ValueError("Lista de grupos inválida; original preservado.")
        if not self.path.exists():
            return []
        raw = self.path.read_bytes()
        if len(raw) > 16384:
            raise ValueError("Lista de grupos excede 16 KiB.")
        data = json.loads(raw)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "groups"}
            or data["version"] != 1
            or not isinstance(data["groups"], list)
            or len(data["groups"]) > MAX_GROUPS
        ):
            raise ValueError("Formato da lista de grupos inválido.")
        groups, labels, chats = [], set(), set()
        for item in data["groups"]:
            if not isinstance(item, dict) or set(item) != {"label", "chat_id"}:
                raise ValueError("Grupo inválido na lista.")
            label, chat = clean_label(item["label"]), clean_chat(item["chat_id"])
            if label.casefold() in labels or chat in chats:
                raise ValueError("Grupo repetido na lista.")
            labels.add(label.casefold())
            chats.add(chat)
            groups.append({"label": label, "chat_id": chat})
        return groups

    def _write(self, groups):
        text = json.dumps({"version": 1, "groups": groups}, ensure_ascii=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".telegram-groups.")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        if self.read() != groups:
            raise OSError("Lista de grupos não confirmada.")

    def find(self, label):
        wanted = clean_label(label).casefold()
        return next((item for item in self.read() if item["label"].casefold() == wanted), None)

    def check_new(self, label, chat):
        label, chat = clean_label(label), clean_chat(chat)
        groups = self.read()
        if len(groups) >= MAX_GROUPS:
            raise ValueError(f"Limite de {MAX_GROUPS} grupos; remova um antes.")
        if any(item["label"].casefold() == label.casefold() for item in groups):
            raise ValueError("Já existe um grupo com esse nome.")
        if any(item["chat_id"] == chat for item in groups):
            raise ValueError("Esse grupo já está na lista com outro nome.")
        return label, chat

    def add(self, label, chat):
        label, chat = self.check_new(label, chat)
        self._write([*self.read(), {"label": label, "chat_id": chat}])

    def remove(self, label):
        wanted = clean_label(label).casefold()
        groups = self.read()
        kept = [item for item in groups if item["label"].casefold() != wanted]
        if len(kept) == len(groups):
            return False
        self._write(kept)
        return True

    def public(self):
        return [
            {"label": item["label"], "chat": "…" + item["chat_id"][-4:]} for item in self.read()
        ]
