"""Busca vetorial opt-in local, só com trechos selecionados do índice; recusa nuvem."""

from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
from threading import Event, RLock, Thread
import time

from . import ai_protocol, edit_model
from .local_ai_settings import LocalAISettings
from .ollama import OllamaClient, OllamaError
from .receipts import EffectState, ExecutionReceipt

_CLOUD_REFUSAL = (
    "Perfis em nuvem são recusados em Embeddings/Memória semântica: trechos pessoais de "
    "notas, tarefas e conversas não saem deste computador."
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def normalized(value):
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= 4096
        or any(type(item) not in (int, float) or not math.isfinite(item) for item in value)
    ):
        raise ValueError("Vetor inválido ou excede 4.096 dimensões.")
    norm = math.hypot(*value)
    if not norm or not math.isfinite(norm):
        raise ValueError("Vetor não normalizável.")
    return [item / norm for item in value]


class SemanticMemory:
    def __init__(self, workspace: Path, memory, *, profiles=None):
        self.path, self.memory = workspace / "semantic.sqlite3", memory
        self.profiles = profiles
        self._lock, self._cancel = RLock(), Event()
        self._pending, self._receipts = {}, deque()
        self._busy, self._closed, self._thread = False, False, None
        self._state = {
            "state": "idle",
            "message": "Busca semântica desativada inicialmente.",
            "done": 0,
            "total": 0,
            "results": [],
        }

    def _validated_profiles(self) -> list[dict]:
        if self.profiles is None:
            return []
        try:
            items = self.profiles()
        except (ValueError, OSError, TypeError, AttributeError):
            return []
        result = []
        for item in items:
            try:
                valid = ai_protocol.profile(item)
            except (ValueError, TypeError):
                continue
            result.append(valid)
        return result

    def ollama_profiles(self) -> list[dict]:
        """Local loopback Ollama profiles allowed for personal embeddings."""
        return [
            item
            for item in self._validated_profiles()
            if item["provider"] == "ollama" and "cloud" not in item["model"].casefold()
        ]

    def llama_profiles(self) -> list[dict]:
        """Local loopback llama.cpp profiles allowed for personal embeddings."""
        return [
            item
            for item in self._validated_profiles()
            if item["provider"] == "llama_cpp" and "cloud" not in item["model"].casefold()
        ]

    def blocked_cloud_count(self) -> int:
        """Number of cloud profiles in this project intentionally withheld from embeddings."""
        return sum(
            1
            for item in self._validated_profiles()
            if item["provider"] in ai_protocol.CLOUD or "cloud" in item["model"].casefold()
        )

    def _resolve_profile(self, identifier):
        if identifier is None or identifier == "":
            return "settings", None
        if self.profiles is None or not isinstance(identifier, str):
            raise ValueError("Perfil de embeddings indisponível.")
        try:
            found = self.profiles(identifier)
        except (ValueError, OSError, TypeError):
            found = None
        if not isinstance(found, dict):
            raise ValueError("Perfil de IA não encontrado neste projeto.")
        valid = ai_protocol.profile(found)
        consent = getattr(self, "nvidia_consent", None)
        if valid["provider"] == "nvidia" and consent is not None and consent.allowed("embeddings"):
            return "nvidia_profile", valid
        if valid["provider"] in ai_protocol.CLOUD or "cloud" in valid["model"].casefold():
            raise ValueError(_CLOUD_REFUSAL)
        return ("llama_cpp" if valid["provider"] == "llama_cpp" else "ollama_profile"), valid

    @contextmanager
    def connection(self, write=False):
        if (
            not self.path.is_absolute()
            or self.path.is_symlink()
            or self.path.exists()
            and self.path.stat().st_size > 64 * 1024 * 1024
        ):
            raise ValueError("Índice semântico inválido ou excede 64 MiB.")
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path if write else self.path.as_uri() + "?mode=ro", uri=not write)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (
                write
                and version == 0
                and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone()
            ):
                db.executescript(
                    "CREATE TABLE preferences (key TEXT PRIMARY KEY,value TEXT NOT NULL); "
                    "CREATE TABLE vectors (id TEXT PRIMARY KEY,binding TEXT NOT NULL,"
                    "content_hash TEXT NOT NULL,vector TEXT NOT NULL); PRAGMA user_version=1;"
                )
            elif version != 1:
                raise ValueError("Versão do índice semântico incompatível.")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def validate_settings(value):
        value = LocalAISettings.validate(value)
        if len(value["url"]) > 300:
            raise ValueError("Endereço local excede 300 caracteres.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}", value["model"]):
            raise ValueError("Nome de modelo inválido.")
        return value

    def settings(self):
        if not self.path.exists():
            return {"enabled": False, "url": "http://127.0.0.1:11434", "model": "nomic-embed-text"}
        with self.connection() as db:
            row = db.execute("SELECT value FROM preferences WHERE key='settings'").fetchone()
        return (
            self.validate_settings(json.loads(row[0]))
            if row
            else {"enabled": False, "url": "http://127.0.0.1:11434", "model": "nomic-embed-text"}
        )

    def status(self):
        settings, count = self.settings(), 0
        if self.path.exists():
            with self.connection() as db:
                count = db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
        with self._lock:
            return {
                **self._state,
                "busy": self._busy,
                "settings": settings,
                "configured": self.path.exists(),
                "count": count,
                "frozen": self.memory.snapshot_frozen(),
                "ollama_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self.ollama_profiles()
                ],
                "llama_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self.llama_profiles()
                ],
                "nvidia_profiles": [
                    {"id": item["id"], "name": item["name"], "model": item["model"]}
                    for item in self._validated_profiles()
                    if item["provider"] == "nvidia"
                ],
                "nvidia_embeddings_allowed": bool(
                    getattr(self, "nvidia_consent", None) and self.nvidia_consent.allowed("embeddings")
                ),
                "cloud_blocked": not (
                    getattr(self, "nvidia_consent", None) and self.nvidia_consent.allowed("embeddings")
                ),
                "blocked_cloud_count": self.blocked_cloud_count(),
            }

    @property
    def busy(self):
        with self._lock:
            return self._busy

    def entries(self, identifiers):
        if (
            not isinstance(identifiers, list)
            or not 1 <= len(identifiers) <= 100
            or any(not isinstance(item, str) or len(item) > 100 for item in identifiers)
            or len(set(identifiers)) != len(identifiers)
        ):
            raise ValueError("Selecione de um a cem IDs únicos do índice de memória.")
        entries = []
        for offset in range(0, len(identifiers), 8):
            entries.extend(self.memory.entries(identifiers[offset : offset + 8]))
        if len(entries) != len(identifiers):
            raise ValueError(
                "Um trecho foi alterado, excluído ou deixou de estar no índice; "
                "atualize a seleção."
            )
        return [asdict(item) for item in entries]

    @staticmethod
    def text(entry):
        return entry["title"] + "\n" + entry["excerpt"]

    def preview(self, action, value, profile_id=None):
        engine, selected = self._resolve_profile(profile_id)
        with self._lock:
            if self._busy or self._closed:
                raise ValueError("Aguarde o trabalho semântico atual.")
        settings = self.settings()
        if not settings["enabled"]:
            raise ValueError("Habilite e salve a busca semântica antes de usar.")
        target = selected if selected is not None else settings
        if engine == "nvidia_profile":
            identity = {"name": selected["model"], "digest": digest({"provider": "nvidia", "model": selected["model"]})}
            binding = digest({"provider": "nvidia", "url": selected["url"], **identity})
        elif engine == "llama_cpp":
            identity = edit_model.identity_info(edit_model.llama_identity(selected))
            binding = digest({"provider": "llama_cpp", "url": selected["url"], **identity})
        else:
            client = OllamaClient(target["url"], target["model"], timeout_s=5)
            identity = client.model_identity()
            binding = (
                digest({"provider": "ollama", "url": target["url"], **identity})
                if engine == "ollama_profile"
                else digest({"url": target["url"], **identity})
            )
        if action == "build":
            entries = self.entries(value)
            content = {"entries": entries}
        elif action == "query":
            if not isinstance(value, str) or not value.strip() or len(value) > 500:
                raise ValueError("Consulta de até 500 caracteres.")
            content = {"query": value}
        else:
            raise ValueError("Prévia inválida.")
        with self._lock:
            if self._busy or self._closed:
                raise ValueError("Aguarde o trabalho semântico atual.")
            if selected is not None:
                resolved_engine, resolved_profile = self._resolve_profile(selected["id"])
                if resolved_engine != engine or resolved_profile != selected:
                    raise ValueError("Perfil de IA mudou; revise nova prévia.")
            self._pending = {
                key: item for key, item in self._pending.items() if item["expires"] > time.monotonic()
            }
            if len(self._pending) >= 10:
                raise ValueError("Limite de revisões. Descarte ou aguarde cinco minutos.")
            identifier = secrets.token_hex(16)
            payload = {
                "action": action,
                "settings": settings,
                "engine": engine,
                "profile": deepcopy(selected),
                "target_url": target["url"],
                "target_model": target["model"],
                "profile_name": selected["name"] if selected is not None else None,
                "identity": identity,
                **content,
            }
            signature = digest(payload)
            self._pending[identifier] = {
                **payload,
                "hash": signature,
                "binding": binding,
                "expires": time.monotonic() + 300,
            }
            return {
                "request_id": identifier,
                "payload_hash": signature,
                "action": action,
                "settings": settings,
                "engine": engine,
                "profile_name": selected["name"] if selected is not None else None,
                "target_url": target["url"],
                "target_model": target["model"],
                "identity": identity,
                **content,
            }

    def summary(self, action, parameters):
        if action == "save":
            settings = self.validate_settings(parameters.get("settings"))
            return (
                f"Salvar preferências semânticas locais: {settings['url']}, modelo "
                f"{settings['model']}, {'habilitadas' if settings['enabled'] else 'desabilitadas'}. "
                "Não gerar embeddings; vetores antigos são preservados mas só usados se "
                "modelo/digest/conteúdo corresponderem."
            )
        if action == "clear":
            return (
                "Excluir os vetores derivados do índice semântico deste projeto, preservando "
                "notas/tarefas/conversas originais. Não apaga backups nem garante apagamento "
                "seguro em disco."
            )
        if action == "pull":
            if not self.path.exists():
                raise ValueError("Salve as preferências antes de baixar o modelo.")
            settings = self.settings()
            return (
                f"Solicitar ao Ollama {settings['url']} o download de {settings['model']} do "
                "registro de modelos. Requer internet/espaço no servidor Ollama. Não envia "
                "trechos de memória; cancelamento local pode não interromper o download no Ollama."
            )
        with self._lock:
            item = self._pending.get(parameters.get("request_id"))
            if (
                action not in {"build", "query"}
                or not item
                or item["action"] != action
                or item["expires"] <= time.monotonic()
                or item["hash"] != parameters.get("payload_hash")
            ):
                raise ValueError("Prévia expirada ou descartada. Faça nova revisão.")
            target_label = (
                f"perfil llama.cpp local {item['profile_name']} ({item['target_model']})"
                if item.get("engine") == "llama_cpp"
                else f"perfil Ollama local {item['profile_name']} ({item['target_model']})"
                if item.get("engine") == "ollama_profile"
                else "modelo local"
            )
            if action == "build":
                return (
                    f"Enviar somente {len(item['entries'])} trechos selecionados ao "
                    f"{target_label} para gerar vetores e atualizar o índice derivado. "
                    "Sem nuvem; nada é incluído automaticamente na conversa."
                )
            return (
                f"Enviar somente a consulta revisada ao {target_label} para comparar vetores "
                "compatíveis. Sem nuvem; resultados não são enviados à IA de conversa automaticamente."
            )

    def _verify_profile(self, item):
        if item.get("profile") is not None:
            resolved_engine, resolved_profile = self._resolve_profile(item["profile"]["id"])
            if resolved_engine != item["engine"] or resolved_profile != item["profile"]:
                raise ValueError("Perfil de IA mudou; revise nova prévia.")

    def __call__(self, proposal):
        if proposal.capability != "semantic" or proposal.action not in {
            "save",
            "clear",
            "pull",
            "build",
            "query",
        }:
            return ExecutionReceipt(
                EffectState.FAILED, "Proposta inválida.", {"execution_skipped": True}
            )
        try:
            with self._lock:
                if self._busy or self._closed:
                    raise ValueError("Trabalho semântico em andamento.")
                self.summary(proposal.action, proposal.parameters)
                if proposal.action == "save":
                    settings = self.validate_settings(proposal.parameters.get("settings"))
                    with self.connection(write=True) as db:
                        db.execute(
                            "INSERT OR REPLACE INTO preferences VALUES ('settings', ?)",
                            (json.dumps(settings),),
                        )
                    self._pending.clear()
                    self._state["results"] = []
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Preferências salvas. Nenhum trecho foi enviado ao modelo.",
                        {"state_verified": True},
                    )
                if proposal.action == "clear":
                    if self.path.exists():
                        with self.connection(write=True) as db:
                            db.execute("DELETE FROM vectors")
                    self._pending.clear()
                    self._state["results"] = []
                    return ExecutionReceipt(
                        EffectState.CONFIRMED,
                        "Vetores derivados removidos logicamente; originais e backups preservados.",
                        {"state_verified": True},
                    )
                settings = self.settings()
                if proposal.action == "pull" and proposal.parameters.get("settings_hash") != digest(
                    settings
                ):
                    raise ValueError("Preferências mudaram desde a revisão do download.")
                if proposal.action in {"build", "query"}:
                    item = self._pending.pop(proposal.parameters["request_id"])
                    if settings != item["settings"]:
                        raise ValueError("Preferências mudaram; revise nova prévia.")
                    self._verify_profile(item)
                    if (
                        proposal.action == "build"
                        and self.entries([entry["id"] for entry in item["entries"]])
                        != item["entries"]
                    ):
                        raise ValueError("Trechos mudaram; revise nova seleção.")
                else:
                    item = {"settings": settings}
                self._busy, self._cancel = True, Event()
                cancel = self._cancel
                self._state = {
                    "state": "running",
                    "message": "Processando localmente…",
                    "done": 0,
                    "total": len(item.get("entries", [])),
                    "results": [],
                }

                def run():
                    try:
                        if proposal.action == "pull":
                            client = OllamaClient(
                                settings["url"], settings["model"], timeout_s=600
                            )
                            client.pull()
                            if cancel.is_set():
                                raise InterruptedError()
                            message = (
                                "Download confirmado pelo Ollama; nenhum trecho enviado ou indexado."
                            )
                        else:
                            engine = item.get("engine", "settings")
                            profile = item.get("profile")
                            if engine == "nvidia_profile":
                                from .nvidia_cloud import embed_texts, profile_key

                                client = None
                                key = profile_key(str(self.path.parent), profile)

                                def verify_identity():
                                    self._verify_profile(item)
                                    return True

                                def embed_batch(texts, input_type="passage"):
                                    return embed_texts(
                                        key,
                                        texts,
                                        model=profile["model"],
                                        input_type=input_type,
                                    )

                            elif engine == "llama_cpp":
                                client = None

                                def verify_identity():
                                    self._verify_profile(item)
                                    return (
                                        edit_model.identity_info(edit_model.llama_identity(profile))
                                        == item["identity"]
                                    )

                                def embed_batch(texts):
                                    return edit_model.llama_embed(profile, texts, timeout=120)

                            else:
                                target = profile or settings
                                client = OllamaClient(target["url"], target["model"], timeout_s=120)

                                def verify_identity():
                                    self._verify_profile(item)
                                    return client.model_identity() == item["identity"]

                                def embed_batch(texts):
                                    return client.embed(texts)

                            if not verify_identity():
                                raise ValueError("Digest do modelo mudou; revise novamente.")
                            if proposal.action == "build":
                                prepared, dimensions = [], None
                                for offset in range(0, len(item["entries"]), 4):
                                    if cancel.is_set():
                                        raise InterruptedError()
                                    batch = item["entries"][offset : offset + 4]
                                    vectors = [
                                        normalized(value)
                                        for value in embed_batch(
                                            [self.text(entry) for entry in batch]
                                        )
                                    ]
                                    if dimensions is None:
                                        dimensions = len(vectors[0])
                                    if any(len(vector) != dimensions for vector in vectors):
                                        raise ValueError(
                                            "Dimensões inconsistentes; lote não gravado."
                                        )
                                    prepared.extend(
                                        (
                                            entry["id"],
                                            item["binding"],
                                            digest(entry),
                                            json.dumps(vector),
                                        )
                                        for entry, vector in zip(batch, vectors, strict=False)
                                    )
                                    with self._lock:
                                        self._state["done"] = len(prepared)
                                if not verify_identity() or cancel.is_set():
                                    raise ValueError(
                                        "Modelo mudou ou geração cancelada; lote não gravado."
                                    )
                                if (
                                    self.entries([entry["id"] for entry in item["entries"]])
                                    != item["entries"]
                                ):
                                    raise ValueError(
                                        "Trechos mudaram durante a geração; lote não gravado."
                                    )
                                with self.connection(write=True) as db:
                                    db.executemany(
                                        "INSERT OR REPLACE INTO vectors VALUES (?,?,?,?)", prepared
                                    )
                                    if (
                                        db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
                                        > 1000
                                        or db.execute("PRAGMA page_count").fetchone()[0]
                                        * db.execute("PRAGMA page_size").fetchone()[0]
                                        > 64 * 1024 * 1024
                                    ):
                                        raise ValueError(
                                            "Índice excederia 1.000 vetores/64 MiB. "
                                            "Nenhum lote foi confirmado."
                                        )
                                    if cancel.is_set():
                                        raise InterruptedError()
                                message = (
                                    f"Índice atualizado com {len(prepared)} vetores. "
                                    "Originais preservados."
                                )
                            else:
                                with self.connection() as db:
                                    rows = db.execute(
                                        "SELECT id,content_hash,vector FROM vectors "
                                        "WHERE binding=? ORDER BY id LIMIT 1001",
                                        (item["binding"],),
                                    ).fetchall()
                                if len(rows) > 1000:
                                    raise ValueError("Índice excede 1.000 vetores.")
                                if not rows:
                                    raise ValueError(
                                        "Sem vetores para este digest/modelo. "
                                        "Gere embeddings de trechos selecionados primeiro."
                                    )
                                if item.get("engine") == "nvidia_profile":
                                    query = normalized(embed_batch([item["query"]], "query")[0])
                                else:
                                    query = normalized(embed_batch([item["query"]])[0])
                                stored_dim = len(json.loads(rows[0][2]))
                                if len(query) != stored_dim:
                                    raise ValueError(
                                        "Dimensão do embedding mudou; reindexe os trechos antes de consultar."
                                    )
                                found = []
                                for offset in range(0, len(rows), 8):
                                    if cancel.is_set():
                                        raise InterruptedError()
                                    batch = rows[offset : offset + 8]
                                    current = {
                                        entry.id: asdict(entry)
                                        for entry in self.memory.entries([row[0] for row in batch])
                                    }
                                    for identifier, expected_hash, raw in batch:
                                        entry = current.get(identifier)
                                        if entry is None or digest(entry) != expected_hash:
                                            continue
                                        if not isinstance(raw, str) or len(raw) > 200000:
                                            raise ValueError(
                                                "Vetor armazenado excede limite seguro."
                                            )
                                        vector = normalized(json.loads(raw))
                                        if len(vector) != len(query):
                                            raise ValueError(
                                                "Dimensões incompatíveis; reconstrua o índice "
                                                "para este modelo."
                                            )
                                        score = max(
                                            -1.0,
                                            min(
                                                1.0,
                                                math.fsum(
                                                    a * b for a, b in zip(query, vector, strict=False)
                                                ),
                                            ),
                                        )
                                        found.append({**entry, "score": score})
                                if not verify_identity() or cancel.is_set():
                                    raise InterruptedError()
                                found.sort(key=lambda entry: (-entry["score"], entry["id"]))
                                with self._lock:
                                    if cancel.is_set():
                                        raise InterruptedError()
                                    self._state["results"] = found[:10]
                                message = (
                                    f"Busca concluída: {min(len(found), 10)} resultados compatíveis. "
                                    "Similaridade não é certeza nem autorização de contexto."
                                )
                        with self._lock:
                            self._state.update(state="completed", message=message)
                            self._receipts.append(
                                (
                                    "Operação semântica autorizada concluída",
                                    ExecutionReceipt(
                                        EffectState.CONFIRMED, message, {"state_verified": True}
                                    ),
                                )
                            )
                    except Exception as exc:
                        message = (
                            "Trabalho interrompido. Uma requisição já enviada ao servidor local "
                            "pode continuar; confira o estado antes de repetir."
                            if cancel.is_set()
                            else str(exc)[:400]
                            if isinstance(exc, (ValueError, OllamaError))
                            else "Índice/modelo indisponível; confira servidor local, espaço e "
                            "preferências. Nenhuma repetição automática."
                        )
                        with self._lock:
                            self._state.update(
                                state="cancelled" if cancel.is_set() else "failed",
                                message=message,
                                results=[],
                            )
                            self._receipts.append(
                                (
                                    "Operação semântica encerrada",
                                    ExecutionReceipt(
                                        EffectState.UNCERTAIN
                                        if proposal.action == "pull"
                                        else EffectState.FAILED,
                                        message,
                                        {},
                                    ),
                                )
                            )
                    finally:
                        with self._lock:
                            self._busy = False

                self._thread = Thread(target=run, daemon=True, name="jarvis-semantic-memory")
                try:
                    self._thread.start()
                except Exception:
                    self._busy = False
                    raise
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Trabalho semântico autorizado iniciado; acompanhe o resultado antes de repetir.",
            {},
        )

    def discard(self):
        with self._lock:
            self._pending.clear()
            self._cancel.set()
            self._state["results"] = []
            self._state["message"] = (
                "Revisões/resultados descartados. Requisição em andamento no servidor local "
                "pode continuar até retornar."
            )

    def drain_audit(self, callback):
        while self._receipts:
            callback(*self._receipts[0])
            self._receipts.popleft()

    def close(self):
        self._closed = True
        self.discard()
        if self._thread:
            self._thread.join(timeout=2)
