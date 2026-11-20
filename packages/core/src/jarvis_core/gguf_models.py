"""Local GGUF models: a reviewed import into the app's models folder, and a reviewed removal.

The user names a ``.gguf`` file they already have. The review shows what the program checked (a
real GGUF header, size, free space) and where the copy will go. Confirming copies the file in a
background thread that can be cancelled, hashes it with SHA-256, checks the header again and only
then moves it into place. Nothing is downloaded, nothing is sent anywhere, nothing runs, and a
model file is never trusted as more than data: this module does not load it, and a header check
says nothing about whether the model is safe, good or compatible with the installed llama.cpp.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import struct
import threading
import time
from collections import deque
from pathlib import Path

from .gguf_download import MAX_URL, DownloadError, download, file_name, parse_url
from .receipts import EffectState, ExecutionReceipt

FOLDER = "models"
SIDECAR = ".sha256"
PART = ".part"
MIN_SIZE = 1 << 20
MAX_SIZE = 64 << 30
MARGIN = 1 << 30  # free space that must remain after the copy
CHUNK = 4 << 20
REVIEW_TTL = 300
MAX_PENDING = 3
MAX_LISTED = 50
MAX_TENSORS = 1_000_000
MAX_METADATA = 100_000
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.gguf")
RESERVED = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


class GGUFError(ValueError):
    """Safe, user-facing message."""


def read_header(path):
    """Version and counts from the first 24 bytes, or GGUFError. The rest is not read."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(24)
    except OSError:
        raise GGUFError("Não foi possível ler o arquivo.") from None
    return parse_header(head)


def parse_header(head):
    if len(head) < 24 or head[:4] != b"GGUF":
        raise GGUFError("O arquivo não tem um cabeçalho GGUF.")
    (version,) = struct.unpack("<I", head[4:8])
    if version not in (2, 3):
        raise GGUFError(f"Versão {version} do GGUF não é suportada (aceitas: 2 e 3).")
    tensors, metadata = struct.unpack("<QQ", head[8:24])
    if not 1 <= tensors <= MAX_TENSORS or not 1 <= metadata <= MAX_METADATA:
        raise GGUFError("As contagens do cabeçalho GGUF estão fora do esperado.")
    return {"version": version, "tensors": tensors, "metadata": metadata}


def clean_name(value):
    if (
        not isinstance(value, str)
        or not NAME.fullmatch(value)
        or value.split(".")[0].casefold() in RESERVED
    ):
        raise GGUFError(
            "Nome inválido: use letras, números, ponto, hífen ou sublinhado, até 96 "
            "caracteres, terminando em .gguf."
        )
    return value


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def _gib(value):
    return f"{value / (1 << 30):.1f}".replace(".", ",") + " GiB"


class GGUFModels:
    """Executor for capability ``gguf``: reviewed import and removal of model files."""

    def __init__(
        self,
        data_dir,
        *,
        clock=time.monotonic,
        min_size=MIN_SIZE,
        margin=MARGIN,
        chunk=CHUNK,
        fetch=download,
    ):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.root, self.dir = data_dir, data_dir / FOLDER
        self._clock, self._min_size, self._margin, self._chunk = clock, min_size, margin, chunk
        self._fetch = fetch
        self._lock = threading.RLock()
        self._pending, self._receipts = {}, deque()
        self._cancel, self._thread, self._closed = threading.Event(), None, False
        self._job = {
            "state": "idle",
            "kind": "",
            "name": "",
            "host": "",
            "copied": 0,
            "total": 0,
            "message": "",
        }

    # --- reading -----------------------------------------------------------------

    def _scan(self):
        """(models, partial files). Links, odd names and anything else in the folder are ignored."""
        models, partials = [], []
        try:
            entries = sorted(os.scandir(self.dir), key=lambda item: item.name.casefold())
        except FileNotFoundError:
            return models, partials
        except OSError:
            return models, partials
        for entry in entries:
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                if entry.name.endswith(".gguf" + PART):
                    partials.append(entry.name)
                elif NAME.fullmatch(entry.name) and len(models) < MAX_LISTED:
                    stat = entry.stat(follow_symlinks=False)
                    models.append(
                        {
                            "name": entry.name,
                            "size": stat.st_size,
                            "modified": stat.st_mtime,
                            "sha256": self._sidecar(entry.name, stat.st_size),
                        }
                    )
            except OSError:
                continue
        return models, partials[:MAX_LISTED]

    def _sidecar(self, name, size):
        """The recorded SHA-256, only if the note still matches the file size; otherwise None."""
        try:
            path = self.dir / (name + SIDECAR)
            if path.is_symlink() or path.stat().st_size > 1024:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            digest = data.get("sha256") if isinstance(data, dict) else None
            if (
                data.get("size") == size
                and isinstance(digest, str)
                and re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                return digest
        except (OSError, ValueError, RecursionError):
            pass
        return None

    def find(self, name):
        """One installed model (name, size, SHA-256 note and full path), or None."""
        with self._lock:
            models, _ = self._scan()
        found = next((item for item in models if item["name"] == name), None)
        return None if found is None else {**found, "path": str(self.dir / found["name"])}

    def status(self):
        with self._lock:
            models, partials = self._scan()
            return {
                "models": models,
                "partials": partials,
                "job": dict(self._job),
                "folder": str(self.dir),
                "limits": {
                    "min_size": self._min_size,
                    "max_size": MAX_SIZE,
                    "margin": self._margin,
                    "name": 96,
                    "url": MAX_URL,
                },
                "notice": (
                    "Um cabeçalho GGUF válido não prova que o modelo é seguro, bom ou "
                    "compatível com o seu llama.cpp. "
                    "O Jarvis não carrega nem executa o arquivo."
                ),
            }

    # --- review ------------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def _free(self):
        target = self.dir
        while not target.exists() and target != target.parent:
            target = target.parent
        return shutil.disk_usage(target).free

    def _source(self, value):
        if not isinstance(value, str) or not value.strip() or len(value) > 1024 or "\0" in value:
            raise GGUFError("Informe o caminho completo do arquivo .gguf.")
        path = Path(value.strip())
        if not path.is_absolute():
            raise GGUFError("Use o caminho completo (absoluto) do arquivo.")
        try:
            if path.is_symlink():
                raise GGUFError("O arquivo é um link simbólico; informe o arquivo real.")
            if not path.is_file():
                raise GGUFError("Arquivo não encontrado.")
            stat = path.stat()
            if self.dir.exists() and path.resolve().parent == self.dir.resolve():
                raise GGUFError("O arquivo já está na pasta de modelos do Jarvis.")
        except OSError:
            raise GGUFError("Não foi possível acessar o arquivo.") from None
        if not self._min_size <= stat.st_size <= MAX_SIZE:
            raise GGUFError(
                f"Tamanho fora do aceito: de {_gib(self._min_size)} a {_gib(MAX_SIZE)}."
            )
        return path, stat, read_header(path)

    def prepare(self, action, payload):
        if action not in ("import", "remove", "download") or not isinstance(payload, dict):
            raise GGUFError("Ação inválida.")
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise GGUFError("Descarte as revisões anteriores antes de preparar outra.")
            if self._job["state"] == "running":
                raise GGUFError("Há uma cópia em andamento; aguarde ou cancele.")
            models, partials = self._scan()
            # The route adds ``action`` and ``project_id``; everything else must be exactly ours.
            payload = {k: v for k, v in payload.items() if k not in ("action", "project_id")}
            if action == "remove":
                return self._prepare_remove(payload, models, partials)
            if action == "download":
                return self._prepare_download(payload, models)
            if not set(payload) <= {"path", "name"} or "path" not in payload:
                raise GGUFError("Campos inesperados ou ausentes.")
            path, stat, header = self._source(payload["path"])
            name = clean_name(payload.get("name", path.name))
            self._check_free_name(name, models)
            free = self._free()
            if free < stat.st_size + self._margin:
                raise GGUFError(
                    f"Espaço livre insuficiente: a cópia precisa de {_gib(stat.st_size)} "
                    f"mais {_gib(self._margin)} de folga, "
                    f"e há {_gib(free)} livres."
                )
            request = {
                "kind": "import",
                "source": str(path),
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "name": name,
                "header": header,
            }
            return self._seal(
                request,
                {
                    "kind": "import",
                    "source": str(path),
                    "size": stat.st_size,
                    "header": header,
                    "name": name,
                    "target": str(self.dir / name),
                    "free": free,
                    "effect": (
                        "Copia o arquivo para a pasta de modelos do Jarvis, calcula o "
                        "SHA-256 e confere o cabeçalho de novo; "
                        "o original não é alterado. Nada é enviado pela rede e o modelo "
                        "não é carregado nem executado. "
                        "Pode levar vários minutos e pode ser cancelada."
                    ),
                },
            )

    def _check_free_name(self, name, models):
        if (
            any(item["name"].casefold() == name.casefold() for item in models)
            or (self.dir / (name + PART)).exists()
        ):
            raise GGUFError(
                "Já existe um modelo (ou resto de cópia) com esse nome na pasta de modelos."
            )

    def _prepare_download(self, payload, models):
        if not set(payload) <= {"url", "name", "sha256"} or "url" not in payload:
            raise GGUFError("Campos inesperados ou ausentes.")
        try:
            host, target, path = parse_url(payload["url"])
        except DownloadError as error:
            raise GGUFError(str(error)) from None
        given = payload.get("name")
        if given in (None, ""):
            derived = file_name(payload["url"])
            if not NAME.fullmatch(derived):
                raise GGUFError(
                    "O endereço não termina em um arquivo .gguf; informe o nome para salvar."
                )
            given = derived
        name = clean_name(given)
        expected = payload.get("sha256")
        if expected in (None, ""):
            expected = None
        elif not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            raise GGUFError("O SHA-256 esperado deve ter 64 caracteres hexadecimais.")
        else:
            expected = expected.lower()
        self._check_free_name(name, models)
        free = self._free()
        if free < self._margin + self._min_size:
            raise GGUFError(
                f"Espaço livre insuficiente: há {_gib(free)} livres e a pasta de modelos "
                f"precisa de pelo menos {_gib(self._margin + self._min_size)}."
            )
        request = {
            "kind": "download",
            "url": payload["url"].strip(),
            "name": name,
            "sha256": expected,
        }
        return self._seal(
            request,
            {
                "kind": "download",
                "host": host,
                "path": path,
                "has_query": "?" in target,
                "name": name,
                "target": str(self.dir / name),
                "free": free,
                "sha256": expected,
                "effect": (
                    f"Baixa o arquivo por HTTPS de {host}. O servidor pode redirecionar para "
                    f"outros servidores HTTPS públicos (no máximo 5 saltos, cada um conferido; "
                    f"o servidor final aparece no andamento). Sem cookies, login ou "
                    f"credenciais; o servidor vê o seu IP e o horário. O tamanho só é conhecido "
                    f"ao começar: limite de {_gib(MAX_SIZE)}, espaço livre conferido, cancelável. "
                    + (
                        "O SHA-256 informado será comparado ao do arquivo baixado."
                        if expected
                        else "Sem SHA-256 esperado: o do arquivo baixado será apenas registrado."
                    )
                    + " O modelo não é carregado nem executado."
                ),
            },
        )

    def _prepare_remove(self, payload, models, partials):
        if set(payload) != {"name"}:
            raise GGUFError("Campos inesperados ou ausentes.")
        raw = payload["name"]
        if isinstance(raw, str) and raw.endswith(PART):
            name = clean_name(raw[: -len(PART)]) + PART
            if name not in partials:
                raise GGUFError("Escolha um resto de cópia da lista.")
            try:
                found = {"size": (self.dir / name).stat().st_size}
            except OSError:
                raise GGUFError("Não foi possível acessar o arquivo.") from None
        else:
            name = clean_name(raw)
            found = next((item for item in models if item["name"] == name), None)
            if found is None:
                raise GGUFError("Escolha um modelo da lista.")
        request = {"kind": "remove", "name": name, "size": found["size"]}
        return self._seal(
            request,
            {
                "kind": "remove",
                "name": name,
                "size": found["size"],
                "target": str(self.dir / name),
                "effect": (
                    "Apaga este arquivo e a anotação do SHA-256, se houver. A remoção "
                    "não vai para a lixeira e não tem desfazer. "
                    "Perfis llama.cpp que apontem para ele deixarão de funcionar até "
                    "você instalar outro."
                ),
            },
        )

    def _seal(self, request, preview):
        request_id = secrets.token_hex(16)
        signature = _digest({"id": request_id, "request": request})
        self._pending[request_id] = {
            "request": request,
            "hash": signature,
            "expires": self._clock() + REVIEW_TTL,
        }
        return {
            "request_id": request_id,
            "payload_hash": signature,
            "expires_in": REVIEW_TTL,
            "preview": preview,
        }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != _digest({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        with self._lock:
            return self._draft(parameters)["request"]["kind"]

    def summary(self, parameters):
        with self._lock:
            request = self._draft(parameters)["request"]
        if request["kind"] == "remove":
            return f"Modelos GGUF: apagar «{request['name']}» da pasta de modelos."
        if request["kind"] == "download":
            host = parse_url(request["url"])[0]
            return (
                f"Modelos GGUF: baixar «{request['name']}» de {host} por HTTPS "
                "para a pasta de modelos."
            )
        return (
            f"Modelos GGUF: copiar «{request['name']}» ({_gib(request['size'])}) "
            "para a pasta de modelos e conferir o SHA-256."
        )

    def discard(self):
        """Drop the reviews and cancel a copy in progress; nothing half-copied stays."""
        with self._lock:
            self._pending.clear()
            if self._job["state"] == "running":
                self._cancel.set()

    def reset(self):
        """A project switch revokes reviews only; the models folder belongs to the profile."""
        with self._lock:
            self._pending.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self._pending.clear()
            self._cancel.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=10)

    def drain_audit(self, callback):
        with self._lock:
            while self._receipts:
                callback(*self._receipts[0])
                self._receipts.popleft()

    # --- execution ---------------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "gguf" or proposal.action not in (
                "import",
                "remove",
                "download",
            ):
                raise ValueError("Ação inválida.")
            with self._lock:
                item = self._draft(proposal.parameters)
                request = item["request"]
                if request["kind"] != proposal.action:
                    raise ValueError("Revisão inválida.")
                if self._closed or self._job["state"] == "running":
                    raise ValueError("Há uma cópia em andamento; nada foi iniciado.")
                self._pending.pop(proposal.parameters["request_id"])
                if request["kind"] == "remove":
                    return self._remove(request)
                if request["kind"] == "download":
                    parse_url(request["url"])
                    clean_name(request["name"])
                    if (self.dir / request["name"]).exists() or (
                        self.dir / (request["name"] + PART)
                    ).exists():
                        raise ValueError("O nome já existe na pasta de modelos; nada foi baixado.")
                    self._launch(request, self._download, 0, "Conectando…", "jarvis-gguf-download")
                    return ExecutionReceipt(
                        EffectState.DISPATCHED,
                        "Download iniciado em segundo plano; ainda não é resultado confirmado. "
                        "Acompanhe o andamento nesta tela.",
                        {},
                    )
                path, stat, header = self._source(request["source"])
                if (stat.st_size, stat.st_mtime_ns, header) != (
                    request["size"],
                    request["mtime_ns"],
                    request["header"],
                ):
                    raise ValueError("O arquivo mudou depois da revisão; nada foi copiado.")
                if (self.dir / request["name"]).exists() or (
                    self.dir / (request["name"] + PART)
                ).exists():
                    raise ValueError("O nome já existe na pasta de modelos; nada foi copiado.")
                self._launch(request, self._copy, request["size"], "Copiando…", "jarvis-gguf-copy")
        except (ValueError, TypeError, KeyError, OSError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Cópia iniciada em segundo plano; ainda não é resultado confirmado. "
            "Acompanhe o andamento nesta tela.",
            {},
        )

    def _launch(self, request, target, total, message, thread_name):
        """Start the one background job. The caller holds the lock."""
        kind = "download" if request["kind"] == "download" else "copy"
        self._cancel = threading.Event()
        self._job = {
            "state": "running",
            "kind": kind,
            "name": request["name"],
            "host": "",
            "copied": 0,
            "total": total,
            "message": message,
        }
        self._thread = threading.Thread(
            target=target, args=(request, self._cancel), daemon=True, name=thread_name
        )
        try:
            self._thread.start()
        except Exception:
            self._thread = None
            self._job = {**self._job, "state": "failed", "message": "Operação não iniciada."}
            raise

    def _remove(self, request):
        name, skipped = request["name"], {"execution_skipped": True}
        target = self.dir / name
        try:
            if (
                target.is_symlink()
                or not target.is_file()
                or target.stat().st_size != request["size"]
            ):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "O modelo mudou depois da revisão; nada foi apagado.",
                    skipped,
                )
        except OSError:
            return ExecutionReceipt(
                EffectState.FAILED, "Não foi possível acessar o modelo; nada foi apagado.", skipped
            )
        try:
            target.unlink()
            side = self.dir / (name + SIDECAR)
            if not name.endswith(PART) and side.is_file() and not side.is_symlink():
                side.unlink()
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar a remoção. Confira a lista antes de repetir. "
                "Sem nova tentativa automática.",
                {},
            )
        if not target.exists() and not (self.dir / (name + SIDECAR)).exists():
            return ExecutionReceipt(
                EffectState.CONFIRMED, f"Modelo «{name}» apagado.", {"state_verified": True}
            )
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "A remoção não confere na releitura. Confira a lista antes de repetir.",
            {},
        )

    def _finish(self, state, message, receipt, request):
        with self._lock:
            self._job = {**self._job, "state": state, "message": message}
            verb = "baixar" if request["kind"] == "download" else "copiar"
            self._receipts.append((f"Modelos GGUF: {verb} {request['name']}", receipt))

    def _copy(self, request, cancel):
        name, size = request["name"], request["size"]
        part, final = self.dir / (name + PART), self.dir / name
        digest, copied = hashlib.sha256(), 0
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(request["source"], "rb") as source, open(part, "xb") as target:
                info = os.fstat(source.fileno())
                if (info.st_size, info.st_mtime_ns) != (size, request["mtime_ns"]):
                    raise GGUFError("O arquivo mudou durante a revisão; nada foi instalado.")
                while True:
                    if cancel.is_set():
                        raise InterruptedError()
                    block = source.read(self._chunk)
                    if not block:
                        break
                    copied += len(block)
                    if copied > size:
                        raise GGUFError("O arquivo cresceu durante a cópia; nada foi instalado.")
                    digest.update(block)
                    target.write(block)
                    with self._lock:
                        self._job["copied"] = copied
                target.flush()
                os.fsync(target.fileno())
            if copied != size:
                raise GGUFError(
                    "A cópia ficou com tamanho diferente do original; nada foi instalado."
                )
            if read_header(part) != request["header"]:
                raise GGUFError("O cabeçalho da cópia não confere; nada foi instalado.")
            if final.exists():
                raise GGUFError("O nome passou a existir durante a cópia; nada foi instalado.")
            self._install(part, name, size, digest)
        except InterruptedError:
            self._cleanup(part, request, "cancelada", "Cópia cancelada; nada foi instalado.")
            return
        except GGUFError as error:
            self._cleanup(part, request, "failed", str(error))
            return
        except OSError:
            self._cleanup(
                part,
                request,
                "failed",
                "Falha ao copiar (disco, permissão ou arquivo). Nada foi instalado.",
            )
            return
        try:
            verified = (
                final.stat().st_size == size
                and self._sidecar(name, size) == digest.hexdigest()
                and read_header(final) == request["header"]
            )
        except (OSError, GGUFError):
            verified = False
        if verified:
            message = f"«{name}» instalado. SHA-256 {digest.hexdigest()[:16]}…"
            self._finish(
                "done",
                message,
                ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True}),
                request,
            )
        else:
            message = (
                "A cópia terminou, mas a releitura não confere. Confira a lista antes de repetir."
            )
            self._finish(
                "failed", message, ExecutionReceipt(EffectState.UNCERTAIN, message, {}), request
            )

    def _install(self, part, name, size, digest):
        """Move the checked partial file into place and write its SHA-256 note."""
        os.replace(part, self.dir / name)
        temporary = self.dir / (name + SIDECAR + ".tmp")
        temporary.write_text(
            json.dumps({"sha256": digest.hexdigest(), "size": size}), encoding="utf-8"
        )
        os.replace(temporary, self.dir / (name + SIDECAR))

    def _download(self, request, cancel):
        name = request["name"]
        part, final = self.dir / (name + PART), self.dir / name
        digest = hashlib.sha256()
        seen = {"copied": 0, "head": b"", "header": None, "checked": 0, "total": None}

        def refuse_if_full(needed):
            free = self._free()
            if free < needed + self._margin:
                raise GGUFError(
                    f"Espaço livre insuficiente: há {_gib(free)} livres e o download precisa "
                    f"de {_gib(needed)} mais {_gib(self._margin)} de folga."
                )

        def on_start(total, host):
            with self._lock:
                self._job = {**self._job, "host": host, "total": total or 0, "message": "Baixando…"}
            seen["total"] = total
            if total is not None:
                if total < self._min_size:
                    raise GGUFError("O arquivo anunciado é pequeno demais para ser um modelo.")
                refuse_if_full(total)

        def write(block):
            if seen["header"] is None:
                seen["head"] += block[: 24 - len(seen["head"])]
                if len(seen["head"]) >= 24:
                    seen["header"] = parse_header(seen["head"])
            digest.update(block)
            target.write(block)
            seen["copied"] += len(block)
            if seen["total"] is None and seen["copied"] - seen["checked"] >= (256 << 20):
                seen["checked"] = seen["copied"]
                refuse_if_full(0)
            with self._lock:
                self._job["copied"] = seen["copied"]

        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(part, "xb") as target:
                result = self._fetch(
                    request["url"], write, cancel=cancel, max_size=MAX_SIZE, on_start=on_start
                )
                target.flush()
                os.fsync(target.fileno())
            size, host = seen["copied"], result["host"]
            if size < self._min_size or seen["header"] is None:
                raise GGUFError("O arquivo baixado não tem o tamanho ou o cabeçalho de um GGUF.")
            if read_header(part) != seen["header"]:
                raise GGUFError("O cabeçalho do arquivo baixado não confere; nada foi instalado.")
            wanted = request["sha256"]
            if wanted and wanted != digest.hexdigest():
                raise GGUFError(
                    "O SHA-256 do arquivo baixado não confere com o informado; nada foi instalado."
                )
            if final.exists():
                raise GGUFError("O nome passou a existir durante o download; nada foi instalado.")
            self._install(part, name, size, digest)
        except InterruptedError:
            self._cleanup(part, request, "cancelada", "Download cancelado; nada foi instalado.")
            return
        except (GGUFError, DownloadError) as error:
            self._cleanup(part, request, "failed", str(error))
            return
        except OSError:
            self._cleanup(
                part,
                request,
                "failed",
                "Falha ao gravar o download (disco ou permissão). Nada foi instalado.",
            )
            return
        try:
            verified = (
                final.stat().st_size == size
                and self._sidecar(name, size) == digest.hexdigest()
                and read_header(final) == seen["header"]
            )
        except (OSError, GGUFError):
            verified = False
        if verified:
            message = f"«{name}» baixado de {host}. SHA-256 {digest.hexdigest()[:16]}…" + (
                " Conferido com o SHA-256 informado." if wanted else ""
            )
            self._finish(
                "done",
                message,
                ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True}),
                request,
            )
        else:
            message = (
                "O download terminou, mas a releitura não confere. "
                "Confira a lista antes de repetir."
            )
            self._finish(
                "failed", message, ExecutionReceipt(EffectState.UNCERTAIN, message, {}), request
            )

    def _cleanup(self, part, request, state, message):
        """Remove the partial file; if that fails the outcome is uncertain, never retried."""
        try:
            part.unlink(missing_ok=True)
            clean = True
        except OSError:
            clean = False
        if clean:
            receipt = ExecutionReceipt(EffectState.FAILED, message, {})
            self._finish(
                "cancelled" if state == "cancelada" else "failed", message, receipt, request
            )
        else:
            tail = (
                " O arquivo parcial não pôde ser removido; remova-o pela lista de restos de cópia."
            )
            self._finish(
                "failed",
                message + tail,
                ExecutionReceipt(EffectState.UNCERTAIN, message + tail, {}),
                request,
            )
