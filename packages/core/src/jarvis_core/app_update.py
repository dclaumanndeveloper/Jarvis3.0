"""Signed, reviewed application update from files the person chose (Phase 12b).

No update is downloaded, checked or installed on its own. The person points to a folder with three
files: ``update.json`` (the manifest), ``update.json.sig`` (an Ed25519 signature of the manifest's
exact bytes, base64) and the installer the manifest names. The core:

1. verifies the signature against the public keys pinned in ``update_keys.json`` (shipped with the
   program, not with user data), and refuses everything when none is pinned;
2. checks that the manifest is for this app, newer than the running version, and that the
   installer's size and SHA-256 match the manifest;
3. shows all of that for review; only a single-use confirmation copies the verified installer to the
   profile's ``updates`` folder, checks the hash again and starts it (Windows installer only).

Starting the installer is ``dispatched``: whether it actually installed is up to the installer.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import ed25519
from .receipts import EffectState, ExecutionReceipt

APP = "jarvis3"
CURRENT_VERSION = "0.1.0"
KEYS_FILE = Path(__file__).with_name("update_keys.json")
MAX_MANIFEST = 16 * 1024
MAX_INSTALLER = 512 * 1024 * 1024
REVIEW_TTL = 300
_VERSION = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.(msi|exe)$")


class UpdateError(ValueError):
    pass


def version_tuple(value):
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise UpdateError("Versão inválida: use o formato 1.2.3.")
    return tuple(int(part) for part in match.groups())


def load_keys(path=KEYS_FILE):
    """{key_id: 32-byte public key}. A missing or empty file pins nothing; all updates fail."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise UpdateError("Arquivo de chaves de atualização inválido.") from error
    keys = {}
    for item in data.get("keys", []) if isinstance(data, dict) else []:
        try:
            key = base64.b64decode(item["public_key"], validate=True)
        except (KeyError, TypeError, ValueError, binascii.Error) as error:
            raise UpdateError("Chave de atualização inválida.") from error
        if (
            len(key) != 32
            or not isinstance(item.get("id"), str)
            or not re.fullmatch(r"[a-z0-9-]{1,40}", item["id"])
        ):
            raise UpdateError("Chave de atualização inválida.")
        keys[item["id"]] = key
    return keys


def _sha256(path, limit):
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            size += len(block)
            if size > limit:
                raise UpdateError("Instalador maior que 512 MB.")
            digest.update(block)
    return digest.hexdigest(), size


def inspect(folder, *, keys=None, current=CURRENT_VERSION):
    """Everything the review shows; raises UpdateError with a safe message when anything is off."""
    keys = load_keys() if keys is None else keys
    if not keys:
        raise UpdateError(
            "Nenhuma chave de assinatura de atualização está fixada neste programa; nenhuma "
            "atualização é aceita."
        )
    folder = Path(folder) if isinstance(folder, str) and folder.strip() else None
    if folder is None or not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
        raise UpdateError("Informe a pasta absoluta da atualização (sem link simbólico).")
    manifest_path, signature_path = folder / "update.json", folder / "update.json.sig"
    for path in (manifest_path, signature_path):
        if path.is_symlink() or not path.is_file():
            raise UpdateError(
                "A pasta precisa ter update.json e update.json.sig (arquivos comuns)."
            )
    raw = manifest_path.read_bytes()
    if len(raw) > MAX_MANIFEST:
        raise UpdateError("Manifesto de atualização grande demais.")
    try:
        signature = base64.b64decode(
            signature_path.read_text(encoding="ascii").strip(), validate=True
        )
    except (ValueError, binascii.Error, UnicodeDecodeError) as error:
        raise UpdateError("Assinatura em base64 inválida.") from error
    signer = next(
        (key_id for key_id, key in keys.items() if ed25519.verify(key, raw, signature)), None
    )
    if signer is None:
        raise UpdateError(
            "A assinatura do manifesto não confere com nenhuma chave fixada. Nada foi aceito."
        )
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise UpdateError("Manifesto assinado, mas não é JSON válido.") from error
    if not isinstance(manifest, dict) or set(manifest) != {
        "app",
        "version",
        "file",
        "size",
        "sha256",
        "notes",
    }:
        raise UpdateError("Manifesto com campos inesperados.")
    if manifest["app"] != APP:
        raise UpdateError("Este manifesto é de outro programa.")
    if version_tuple(manifest["version"]) <= version_tuple(current):
        raise UpdateError(
            f"A versão {manifest['version']} não é mais nova que a instalada ({current})."
        )
    name = manifest["file"]
    if not isinstance(name, str) or not _FILE.fullmatch(name):
        raise UpdateError("Nome de instalador inválido no manifesto (só .msi ou .exe, sem pastas).")
    if not isinstance(manifest["size"], int) or not 0 < manifest["size"] <= MAX_INSTALLER:
        raise UpdateError("Tamanho do instalador inválido no manifesto.")
    if not isinstance(manifest["sha256"], str) or not re.fullmatch(
        r"[0-9a-f]{64}", manifest["sha256"]
    ):
        raise UpdateError("SHA-256 inválido no manifesto.")
    if not isinstance(manifest["notes"], str) or len(manifest["notes"]) > 2000:
        raise UpdateError("Notas da versão inválidas no manifesto.")
    installer = folder / name
    if installer.is_symlink() or not installer.is_file():
        raise UpdateError("O instalador indicado no manifesto não está na pasta.")
    digest, size = _sha256(installer, MAX_INSTALLER)
    if size != manifest["size"] or digest != manifest["sha256"]:
        raise UpdateError("O instalador não confere com o manifesto assinado (tamanho ou SHA-256).")
    return {
        "folder": str(folder),
        "installer": str(installer),
        "file": name,
        "version": manifest["version"],
        "current": current,
        "signer": signer,
        "sha256": digest,
        "size": size,
        "notes": manifest["notes"],
    }


def _launch(path):
    if sys.platform != "win32":
        raise UpdateError("Instalar atualizações só é suportado no Windows.")
    command = ["msiexec", "/i", str(path)] if str(path).lower().endswith(".msi") else [str(path)]
    subprocess.Popen(command, shell=False, close_fds=True)  # noqa: S603 - verified installer, reviewed


class AppUpdate:
    """Executor for ``app_update``: one reviewed, single-use start of a verified installer."""

    def __init__(
        self,
        data_dir,
        *,
        keys=None,
        current=CURRENT_VERSION,
        launcher=_launch,
        clock=time.monotonic,
    ):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.updates = data_dir / "updates"
        self._keys, self._current, self._launch, self._clock = keys, current, launcher, clock
        self._pending = {}

    def keys(self):
        return load_keys() if self._keys is None else self._keys

    def status(self):
        try:
            keys, problem = self.keys(), ""
        except UpdateError as error:
            keys, problem = {}, str(error)
        return {
            "current": self._current,
            "pinned_keys": sorted(keys),
            "problem": problem,
            "windows": sys.platform == "win32",
            "how": (
                "Escolha a pasta com update.json, update.json.sig e o instalador. O Jarvis "
                "confere a assinatura "
                "Ed25519 do manifesto com as chaves fixadas no programa, a versão e o SHA-256 do "
                "instalador e mostra "
                "tudo para revisão. Nada é baixado, e só a sua confirmação inicia o instalador."
            ),
        }

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if action != "install" or not isinstance(payload, dict):
            raise UpdateError("Ação inválida.")
        self._expire()
        if len(self._pending) >= 2:
            raise UpdateError("Descarte as revisões anteriores antes de preparar outra.")
        info = inspect(payload.get("folder"), keys=self.keys(), current=self._current)
        request_id = secrets.token_hex(16)
        signature = hashlib.sha256(
            json.dumps({"id": request_id, **info}, sort_keys=True).encode()
        ).hexdigest()
        self._pending[request_id] = {
            "info": info,
            "hash": signature,
            "expires": self._clock() + REVIEW_TTL,
        }
        return {
            "request_id": request_id,
            "payload_hash": signature,
            "expires_in": REVIEW_TTL,
            "preview": {
                **info,
                "effect": (
                    "Copia o instalador conferido para a pasta de atualizações do perfil, "
                    "confere o SHA-256 de novo e o "
                    "inicia. O instalador é outro programa: ele pode pedir permissões e fechar o "
                    "Jarvis. Nada é baixado."
                ),
            },
        }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if not item or item["hash"] != parameters.get("payload_hash"):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        self._draft(parameters)
        return "install"

    def summary(self, parameters):
        info = self._draft(parameters)["info"]
        return (
            f"Atualização: iniciar o instalador assinado da versão {info['version']} "
            f"(chave {info['signer']})."
        )

    def discard(self):
        self._pending.clear()

    reset = close = discard

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "app_update" or proposal.action != "install":
                raise ValueError("Ação inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
            # Everything is checked again right before the copy: files may have changed since.
            info = inspect(item["info"]["folder"], keys=self.keys(), current=self._current)
            if (
                info["sha256"] != item["info"]["sha256"]
                or info["version"] != item["info"]["version"]
            ):
                raise ValueError("A atualização mudou depois da revisão; nada foi iniciado.")
            self.updates.mkdir(parents=True, exist_ok=True)
            target = self.updates / info["file"]
            shutil.copyfile(info["installer"], target)
            if _sha256(target, MAX_INSTALLER)[0] != info["sha256"]:
                target.unlink(missing_ok=True)
                raise ValueError("A cópia do instalador não confere; nada foi iniciado.")
        except (ValueError, OSError, KeyError, TypeError) as error:
            message = (
                str(error)[:300]
                if isinstance(error, ValueError)
                else "Não foi possível preparar a atualização."
            )
            return ExecutionReceipt(EffectState.FAILED, message, skipped)
        try:
            self._launch(target)
        except (OSError, UpdateError) as error:
            message = (
                str(error)[:300]
                if isinstance(error, UpdateError)
                else "O instalador não pôde ser iniciado."
            )
            return ExecutionReceipt(EffectState.FAILED, message, {})
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            f"Instalador da versão {info['version']} iniciado. Confira a versão do Jarvis depois "
            "que ele terminar.",
            {"version": info["version"], "sha256": info["sha256"]},
        )
