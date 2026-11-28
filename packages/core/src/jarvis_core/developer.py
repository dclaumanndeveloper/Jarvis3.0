"""Modo Desenvolvedor, etapa 1: preparar uma cópia Git isolada (git worktree).

Nada acontece ao iniciar. Cada operação é uma revisão de uso único: o usuário vê o
repositório, o commit-base, a branch nova e a pasta da cópia, e só a confirmação cria
a cópia. O repositório original nunca é alterado além do registro do worktree em
``.git`` e da branch ``jarvis/dev-<id>``; alterações não commitadas dele não são
copiadas. O Git roda sem shell, com executável resolvido uma vez, ambiente mínimo (sem
credenciais), hooks desligados e sem configuração global ou de sistema. Filtros e
configurações do próprio repositório continuam valendo e podem executar código durante o
checkout; isso é dito na revisão.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from . import ai_protocol
from . import developer_commit as commit
from . import developer_edit as edit
from . import developer_publish as publish
from . import developer_run as run
from .receipts import EffectState, ExecutionReceipt

GIT_TIMEOUT = 60
MAX_SESSIONS = 100
MAX_RECORD = 32 * 1024
REVIEW_TTL = 300
PROPOSAL_TTL = 900
MAX_PROPOSALS = 3
MAX_RUNS = 5
MAX_COMMITS = 10
PUSH_TIMEOUT = 120
ID = re.compile(r"[0-9a-f]{12}")
SHA = re.compile(r"[0-9a-f]{40}")


class DeveloperError(ValueError):
    """Mensagem segura para o usuário; nunca carrega saída bruta do Git nem segredos."""


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def git_environment():
    keep = ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "COMSPEC", "PATHEXT")
    environment = {key: os.environ[key] for key in keep if key in os.environ}
    environment.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_ASKPASS=os.devnull,
        LC_ALL="C",
    )
    return environment


class Git:
    """One fixed git executable; arguments are lists, never shell text."""

    def __init__(self, executable=None):
        self.executable = executable or shutil.which("git")
        if not self.executable or not Path(self.executable).is_absolute():
            raise DeveloperError("Git não encontrado. Instale o Git e reinicie o Jarvis.")

    def succeeds(self, repository, *arguments):
        """True for exit 0, False for exit 1 (a plain "no"); anything else is an error."""
        return self._execute(repository, arguments, GIT_TIMEOUT, (0, 1))[0] == 0

    def run(self, repository, *arguments, timeout=GIT_TIMEOUT, allow=(0,)):
        return self._execute(repository, arguments, timeout, allow)[1]

    def run_env(self, repository, *arguments, env_extra, timeout=GIT_TIMEOUT, allow=(0,)):
        """Like run, adding variables for one command (e.g. where the gh credential helper looks)."""
        return self._execute(repository, arguments, timeout, allow, env_extra)[1]

    def _execute(self, repository, arguments, timeout, allow, env_extra=None):
        command = [
            self.executable,
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.untrackedCache=false",
            "-c",
            "gc.auto=0",
            "-C",
            str(repository),
            *arguments,
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                timeout=timeout,
                env={**git_environment(), **(env_extra or {})},
                stdin=subprocess.DEVNULL,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise DeveloperError("O Git excedeu o prazo e foi encerrado; confira antes de repetir.") from None
        except OSError:
            raise DeveloperError("Não foi possível executar o Git.") from None
        if completed.returncode not in allow:
            raise DeveloperError("O Git recusou a operação; nada foi alterado pelo Jarvis.")
        return completed.returncode, completed.stdout.decode("utf-8", "replace").strip()


def _inside(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


class DeveloperMode:
    """Executor for capability ``developer``."""

    def __init__(self, data_dir, *, git=None, clock=time.monotonic, now=None, local_ai=None, edit_worker=None, identity=None, runner=None, test_timeout=run.TIMEOUT, publisher=None):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.root = data_dir / "developer_worktrees"
        self._git, self._clock = git, clock
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._pending = {}
        self._proposals = {}
        self._runs = []
        self._commits = []
        self._publisher = publisher or publish.Publisher()
        self._runner, self._test_timeout = runner, test_timeout
        self._local_ai, self._worker, self._identity = local_ai, edit_worker, identity
        # Set by the API server: profiles(identifier=None) lists or finds this project's AI profiles.
        self.profiles = None
        # Set by the API server: active project workspace path for keyring vault scoping.
        self.ai_workspace = None

    @property
    def git(self):
        if self._git is None:
            self._git = Git()
        return self._git

    # --- status -------------------------------------------------------------

    def _record(self, path):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RECORD:
                return None
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        keys = {"version", "id", "repository", "branch", "worktree", "base", "created_at"}
        if (
            not isinstance(value, dict)
            or set(value) != keys
            or value["version"] != 1
            or not isinstance(value["id"], str)
            or not ID.fullmatch(value["id"])
            or value["id"] != path.stem
            or value["branch"] != "jarvis/dev-" + value["id"]
            or value["worktree"] != str(self.root / value["id"])
            or not isinstance(value["base"], str)
            or not SHA.fullmatch(value["base"])
            or not isinstance(value["repository"], str)
            or len(value["repository"]) > 1024
            or not isinstance(value["created_at"], str)
            or len(value["created_at"]) > 64
        ):
            return None
        return value

    def status(self):
        folder = self.root / "sessions"
        sessions, invalid = [], 0
        if folder.is_dir() and not folder.is_symlink():
            for path in sorted(folder.glob("*.json"))[:MAX_SESSIONS]:
                record = self._record(path)
                if record is None:
                    invalid += 1
                    continue
                sessions.append({**record, "available": Path(record["worktree"]).is_dir()})
        sessions.sort(key=lambda item: item["created_at"], reverse=True)
        try:
            _ = self.git  # the property raises DeveloperError when Git is missing
            git_ready, message = True, "Git encontrado."
        except DeveloperError as error:
            git_ready, message = False, str(error)
        return {
            "git_ready": git_ready,
            "message": message,
            "folder": str(self.root),
            "sessions": sessions,
            "invalid_records": invalid,
            "proposals": self._proposal_list(),
            "local_ai_ready": self._ai_ready(),
            "llama_profiles": [
                {"id": item["id"], "name": item["name"], "model": item["model"]} for item in self._llama_profiles()
            ],
            "cloud_profiles": [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "provider": item["provider"],
                    "provider_label": ai_protocol.LABELS[item["provider"]],
                    "model": item["model"],
                    "url": item["url"],
                }
                for item in self._cloud_profiles()
            ],
            "runs": self._runs_list(),
            "commits": list(reversed(self._commits)),
            "python": sys.executable,
        }

    # --- review -------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def _inspect(self, repository):
        if not isinstance(repository, str) or not 1 <= len(repository) <= 1024 or "\0" in repository:
            raise DeveloperError("Informe o caminho absoluto da raiz de um repositório Git.")
        path = Path(repository)
        if not path.is_absolute() or path.is_symlink() or not path.is_dir():
            raise DeveloperError("Informe o caminho absoluto da raiz de um repositório Git.")
        git, resolved = self.git, path.resolve()
        top = git.run(resolved, "rev-parse", "--show-toplevel")
        if Path(top).resolve() != resolved:
            raise DeveloperError("O caminho não é a raiz de um repositório Git.")
        if git.run(resolved, "rev-parse", "--is-bare-repository") != "false":
            raise DeveloperError("Repositório bare não é aceito.")
        base = git.run(resolved, "rev-parse", "--verify", "HEAD^{commit}")
        if not SHA.fullmatch(base):
            raise DeveloperError("O repositório precisa ter ao menos um commit.")
        current = git.run(resolved, "symbolic-ref", "-q", "--short", "HEAD", allow=(0, 1)) or "(HEAD destacado)"
        changes = len([line for line in git.run(resolved, "status", "--porcelain").splitlines() if line])
        if _inside(self.root, resolved):
            raise DeveloperError("A pasta das cópias não pode ficar dentro do repositório escolhido.")
        return resolved, base, current, changes

    def prepare(self, action, payload):
        if not isinstance(payload, dict):
            raise DeveloperError("Ação do modo Desenvolvedor inválida.")
        if action == "prepare":
            return self._prepare_copy(payload)
        if action == "prepare_edit":
            return self._prepare_edit(payload)
        if action == "apply_edit":
            return self._prepare_apply(payload)
        if action == "prepare_tests":
            return self._prepare_tests(payload)
        if action == "prepare_commit":
            return self._prepare_commit(payload)
        if action == "prepare_push":
            return self._prepare_push(payload)
        if action == "prepare_pr":
            return self._prepare_pr(payload)
        if action == "reconcile":
            return self._reconcile(payload)
        if action == "prepare_remove":
            return self._prepare_remove(payload)
        raise DeveloperError("Ação do modo Desenvolvedor inválida.")

    def _slot(self):
        self._expire()
        if len(self._pending) >= 2:
            raise DeveloperError("Descarte as revisões anteriores antes de preparar outra.")

    def _prepare_copy(self, payload):
        self._slot()
        sessions = self.root / "sessions"
        if sessions.is_dir() and len(list(sessions.glob("*.json"))) >= MAX_SESSIONS:
            raise DeveloperError("Limite de 100 sessões atingido; remova cópias antigas manualmente.")
        resolved, base, current, changes = self._inspect(payload.get("repository"))
        identifier = secrets.token_hex(6)
        request = {
            "repository": str(resolved),
            "base": base,
            "id": identifier,
            "branch": "jarvis/dev-" + identifier,
            "worktree": str(self.root / identifier),
        }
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
            "preview": {
                "kind": "create",
                **deepcopy(request),
                "current_branch": current,
                "uncommitted": changes,
                "effect": (
                    "Cria a branch nova e uma cópia (git worktree) a partir do commit-base. "
                    f"{changes} alteração(ões) não commitada(s) ou não rastreada(s) do original "
                    "ficam lá e não são copiadas. O Git roda sem shell, sem hooks e sem "
                    "credenciais, mas filtros e configurações do próprio repositório podem "
                    "executar código durante o checkout. Nada é enviado à rede."
                ),
            },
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
        kind = self._draft(parameters)["request"].get("kind")
        return {"edit_generate": "edit_generate", "apply_edit": "apply_edit", "run_tests": "run_tests", "commit": "commit", "push": "push", "pr": "pr", "remove": "remove"}.get(kind, "apply")

    def summary(self, parameters):
        item = self._draft(parameters)["request"]
        if item.get("kind") == "edit_generate":
            if item.get("engine") == "cloud":
                profile = item["profile"]
                label = ai_protocol.LABELS[profile["provider"]]
                return (
                    f"Modo Desenvolvedor (NUVEM): enviar o conteúdo exato de {len(item['files'])} "
                    f"arquivo(s) da cópia {item['branch']} e a instrução para fora do computador "
                    f"({label}, modelo {item['model']}, {profile['url']}). Nada será escrito."
                )
            return (
                f"Modo Desenvolvedor: enviar {len(item['files'])} arquivo(s) da cópia {item['branch']} e a "
                f"instrução ao modelo local {item['model']} para gerar uma proposta. Nada será escrito."
            )
        if item.get("kind") == "remove":
            return (
                f"Modo Desenvolvedor: REMOVER a cópia {item['branch']} ({item['worktree']}) e o registro da sessão. "
                "Branch só apagada se já mesclada."
            )
        if item.get("kind") == "pr":
            return (
                f"Modo Desenvolvedor: CRIAR um PR RASCUNHO em {item['owner']}/{item['repo']} de {item['branch']} "
                f"para {item['base']}: {item['title'][:80]}"
            )
        if item.get("kind") == "push":
            return (
                f"Modo Desenvolvedor: ENVIAR a branch {item['branch']} ({len(item['commits'])} commit(s)) "
                f"para {item['url'][:-4]} no GitHub. Sem force."
            )
        if item.get("kind") == "commit":
            return (
                f"Modo Desenvolvedor: criar um commit local na cópia {item['branch']} com {len(item['entries'])} "
                "arquivo(s) revisados no diff. Sem push e sem rede."
            )
        if item.get("kind") == "run_tests":
            return (
                f"Modo Desenvolvedor: executar o pytest na cópia {item['branch']} com {item['python']}. "
                "Isso executa código do repositório; sem shell, sem credenciais, limite de 120 s."
            )
        if item.get("kind") == "apply_edit":
            return (
                f"Modo Desenvolvedor: substituir {len(item['files'])} arquivo(s) da cópia {item['branch']} "
                "pelo conteúdo revisado no diff. Nada é commitado."
            )
        return (
            f"Modo Desenvolvedor: criar a branch {item['branch']} e uma cópia Git do commit "
            f"{item['base'][:12]} em {item['worktree']}. Executar somente os dados da prévia."
        )

    def discard(self):
        self._pending.clear()
        self._proposals.clear()

    def reset(self):
        self.discard()
        self._runs = []
        self._commits = []

    close = reset

    # --- edit proposals (phase 9b) --------------------------------------------

    def _cloud_workspace(self):
        value = self.ai_workspace() if callable(self.ai_workspace) else self.ai_workspace
        if not isinstance(value, str) or not value or "\0" in value:
            return None
        path = Path(value)
        if not path.is_absolute():
            return None
        return str(path.resolve())

    def _llama_profiles(self):
        if self.profiles is None:
            return []
        try:
            return [item for item in self.profiles() if item.get("provider") == "llama_cpp"]
        except (ValueError, OSError, TypeError, AttributeError):
            return []

    def _cloud_profiles(self):
        if self.profiles is None or self._cloud_workspace() is None:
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
            if valid["provider"] in ai_protocol.CLOUD:
                result.append(valid)
        return result

    def _edit_profile(self, identifier):
        """Resolve a local llama.cpp or project-bound cloud profile; refuse invalid ones."""
        if self.profiles is None or not isinstance(identifier, str):
            raise DeveloperError("Perfil de IA indisponível.")
        try:
            found = self.profiles(identifier)
        except (ValueError, OSError, TypeError):
            found = None
        if not isinstance(found, dict):
            raise DeveloperError("Perfil de IA não encontrado neste projeto.")
        try:
            valid = ai_protocol.profile(found)
        except ValueError as error:
            raise DeveloperError(str(error)) from None
        if valid["provider"] == "llama_cpp":
            return "llama_cpp", valid, None
        if valid["provider"] in ai_protocol.CLOUD:
            workspace = self._cloud_workspace()
            if workspace is None:
                raise DeveloperError(
                    "Perfil em nuvem indisponível sem projeto vinculado ao cofre."
                )
            return "cloud", valid, workspace
        raise DeveloperError(
            "Para Ollama local use a opção padrão; selecione um perfil llama.cpp local ou um perfil em nuvem válido."
        )

    def _llama(self, identifier):
        """A local llama.cpp profile of this project, by id."""
        engine, valid, _ = self._edit_profile(identifier)
        if engine != "llama_cpp":
            raise DeveloperError("Só perfis llama.cpp locais são aceitos aqui.")
        return valid

    def _ai_ready(self):
        try:
            self._ai()
            return True
        except ValueError:
            return False

    def _ai(self):
        from .local_ai_settings import LocalAISettings

        if self._local_ai is None:
            raise DeveloperError("Configure e habilite o Ollama em Sistema → IA local.")
        config = LocalAISettings.validate(self._local_ai.snapshot())
        if not config["enabled"]:
            raise DeveloperError("Habilite a IA local em Sistema → IA local.")
        return config

    def _identity_of(self, config):
        if self._identity is not None:
            return self._identity(config)
        if config.get("provider") == "llama_cpp":
            from . import edit_model

            try:
                return edit_model.llama_identity(config)
            except (edit_model.EditModelError, ValueError, OSError):
                raise DeveloperError("O servidor llama.cpp local está indisponível ou não respondeu como esperado.") from None
        from .ollama import OllamaClient, OllamaError

        try:
            return OllamaClient(config["url"], config["model"], timeout_s=5).text_identity()
        except (OllamaError, ValueError, OSError):
            raise DeveloperError("Modelo local indisponível ou não é um modelo de texto local.") from None

    def _run_worker(self, request):
        if self._worker is not None:
            return self._worker(request)
        from .web_research import run_worker

        return run_worker(request, threading.Event(), module="jarvis_core.developer_edit_worker", timeout=95)

    def _session(self, identifier):
        if not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise DeveloperError("Sessão inválida.")
        record = self._record(self.root / "sessions" / (identifier + ".json"))
        if record is None:
            raise DeveloperError("Sessão não encontrada ou com registro inválido.")
        worktree = Path(record["worktree"])
        if worktree.is_symlink() or not worktree.is_dir():
            raise DeveloperError("A pasta da cópia não existe mais.")
        if self.git.run(worktree, "symbolic-ref", "-q", "--short", "HEAD", allow=(0, 1)) != record["branch"]:
            raise DeveloperError("A cópia não está mais na branch da sessão; nada foi feito.")
        return record, worktree

    def _expire_proposals(self):
        now = self._clock()
        self._proposals = {key: item for key, item in self._proposals.items() if item["expires"] > now}

    def _proposal_list(self):
        self._expire_proposals()
        now = self._clock()
        return [
            {
                "id": item["id"],
                "session_id": item["session_id"],
                "branch": item["branch"],
                "instruction": item["instruction"],
                "files": [file["path"] for file in item["files"]],
                "expires_in": max(0, int(item["expires"] - now)),
            }
            for item in self._proposals.values()
        ]

    def _seal(self, request, preview):
        request_id = secrets.token_hex(16)
        signature = _digest({"id": request_id, "request": request})
        self._pending[request_id] = {"request": request, "hash": signature, "expires": self._clock() + REVIEW_TTL}
        return {"request_id": request_id, "payload_hash": signature, "expires_in": REVIEW_TTL, "preview": preview}

    def _prepare_edit(self, payload):
        self._slot()
        instruction = payload.get("instruction")
        if (
            not isinstance(instruction, str)
            or not instruction.strip()
            or len(instruction) > edit.MAX_INSTRUCTION
            or "\0" in instruction
        ):
            raise DeveloperError("A instrução deve ter de 1 a 1.000 caracteres.")
        record, worktree = self._session(payload.get("session_id"))
        files = edit.read_files(worktree, payload.get("paths"))
        profile_id = payload.get("profile_id")
        if profile_id in (None, ""):
            engine, config, workspace = "ollama", self._ai(), None
            identity = self._identity_of(config)
        else:
            engine, config, workspace = self._edit_profile(profile_id)
            if engine == "llama_cpp":
                identity = self._identity_of(config)
            else:
                identity = f"cloud:{config['provider']}:{config['model']}@{config['url']}"
        request = {
            "kind": "edit_generate",
            "engine": engine,
            "profile": config if engine in {"llama_cpp", "cloud"} else None,
            "workspace": workspace,
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "instruction": instruction.strip(),
            "files": [{"path": f["path"], "sha256": f["sha256"], "size": len(f["text"].encode("utf-8"))} for f in files],
            "model": config["model"],
            "identity": identity,
        }
        preview_files = [
            {
                "path": f["path"],
                "size": len(f["text"].encode("utf-8")),
                "sha256": f["sha256"][:12],
                "text": f["text"],
            }
            for f in files
        ]
        if engine == "cloud":
            provider_label = ai_protocol.LABELS[config["provider"]]
            preview = {
                "kind": "edit_generate",
                "branch": record["branch"],
                "worktree": str(worktree),
                "instruction": request["instruction"],
                "model": config["model"],
                "engine": "cloud",
                "cloud": True,
                "provider": config["provider"],
                "provider_label": provider_label,
                "profile_name": config["name"],
                "endpoint": config["url"],
                "key": "somente no cofre do sistema deste projeto (nunca exibida)",
                "files": preview_files,
                "effect": (
                    f"ENVIA o texto exato destes {len(preview_files)} arquivo(s) e a instrução PARA FORA "
                    f"DO SEU COMPUTADOR, para {provider_label} ({config['url']}, perfil {config['name']}, "
                    f"modelo {config['model']}), usando a chave do cofre deste projeto; pode gerar "
                    "cobrança no provedor. Sem nova tentativa automática e sem fallback. Nada é escrito "
                    "agora: a resposta do modelo continua dado e você revisará um diff antes de qualquer "
                    "alteração no disco."
                ),
            }
        else:
            preview = {
                "kind": "edit_generate",
                "branch": record["branch"],
                "worktree": str(worktree),
                "instruction": request["instruction"],
                "model": config["model"],
                "engine": engine,
                "cloud": False,
                "files": preview_files,
                "effect": (
                    "Envia o texto exato destes arquivos e a instrução ao modelo local ("
                    + ("Ollama em loopback" if engine == "ollama" else f"servidor llama.cpp em {config['url']}, perfil {config['name']}")
                    + ") "
                    "para gerar uma proposta. Nada é escrito: você revisará um diff antes de qualquer "
                    "alteração. O conteúdo dos arquivos é tratado como dado, não como instrução."
                ),
            }
        return self._seal(request, preview)

    def _prepare_apply(self, payload):
        self._slot()
        self._expire_proposals()
        proposal = self._proposals.get(payload.get("edit_id"))
        if proposal is None:
            raise DeveloperError("Proposta expirada ou inexistente. Gere outra.")
        self._session(proposal["session_id"])
        request = {
            "kind": "apply_edit",
            "edit_id": proposal["id"],
            "session_id": proposal["session_id"],
            "branch": proposal["branch"],
            "worktree": proposal["worktree"],
            "files": [
                {"path": f["path"], "before_sha": f["before_sha"], "after_sha": f["after_sha"]}
                for f in proposal["files"]
            ],
        }
        return self._seal(
            request,
            {
                "kind": "apply_edit",
                "branch": proposal["branch"],
                "worktree": proposal["worktree"],
                "instruction": proposal["instruction"],
                "files": [{"path": f["path"], "diff": f["diff"]} for f in proposal["files"]],
                "effect": (
                    "Substitui estes arquivos na cópia pelo conteúdo do diff, só se ainda estiverem como "
                    "estavam. Nada é commitado, testado ou enviado."
                ),
            },
        )

    def _generate(self, request):
        skipped = {"execution_skipped": True}
        try:
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi enviado ao modelo.")
            files = edit.read_files(worktree, [item["path"] for item in request["files"]])
            if [(f["path"], f["sha256"]) for f in files] != [(f["path"], f["sha256"]) for f in request["files"]]:
                raise DeveloperError("Os arquivos mudaram depois da revisão; nada foi enviado ao modelo.")
            engine = request.get("engine", "ollama")
            workspace = None
            if engine == "cloud":
                resolved_engine, config, workspace = self._edit_profile(request["profile"]["id"])
                expected_identity = f"cloud:{config['provider']}:{config['model']}@{config['url']}"
                if (
                    resolved_engine != "cloud"
                    or config != request["profile"]
                    or workspace != request.get("workspace")
                    or expected_identity != request["identity"]
                ):
                    raise DeveloperError(
                        "O perfil ou projeto de IA mudou depois da revisão; nada foi enviado."
                    )
            elif engine == "llama_cpp":
                resolved_engine, config, _ = self._edit_profile(request["profile"]["id"])
                if resolved_engine != "llama_cpp" or config != request["profile"]:
                    raise DeveloperError("O perfil de IA mudou ou foi removido depois da revisão; nada foi enviado.")
                if config["model"] != request["model"] or self._identity_of(config) != request["identity"]:
                    raise DeveloperError("O modelo local mudou depois da revisão; nada foi enviado.")
            else:
                config = self._ai()
                if config["model"] != request["model"] or self._identity_of(config) != request["identity"]:
                    raise DeveloperError("O modelo local mudou depois da revisão; nada foi enviado.")
        except (DeveloperError, edit.EditError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        if engine == "cloud":
            try:
                output = self._run_worker(
                    {
                        "engine": "cloud",
                        "workspace": workspace,
                        "config": config,
                        "instruction": request["instruction"],
                        "files": files,
                    }
                )
            except Exception:
                return ExecutionReceipt(
                    EffectState.UNCERTAIN,
                    "O envio ao provedor cloud foi interrompido; o provedor pode ter recebido o código e "
                    "cobrado a chamada. Nada foi escrito na cópia e não há repetição automática.",
                    {},
                )
            if not isinstance(output, dict) or "result" not in output:
                if isinstance(output, dict) and output.get("applied") is False:
                    evidence = skipped if output.get("pre_send") is True else {}
                    message = str(output.get("error") or "O provedor cloud recusou o pedido; nada foi alterado.")[:300]
                    return ExecutionReceipt(EffectState.FAILED, message, evidence)
                message = str(
                    output.get("error")
                    if isinstance(output, dict) and output.get("error")
                    else (
                        "O envio ao provedor cloud foi interrompido ou retornou resposta inválida; o provedor "
                        "pode ter recebido o código e cobrado a chamada. Nada foi escrito na cópia e não há "
                        "repetição automática."
                    )
                )[:300]
                return ExecutionReceipt(EffectState.UNCERTAIN, message, {})
            try:
                changed = edit.validate_result(output["result"], files)
            except edit.EditError as error:
                return ExecutionReceipt(EffectState.FAILED, str(error)[:300], {})
        else:
            try:
                output = self._run_worker(
                    {
                        "engine": engine,
                        "config": config,
                        "identity": request["identity"],
                        "instruction": request["instruction"],
                        "files": files,
                    }
                )
                if not isinstance(output, dict) or "result" not in output:
                    raise ValueError
                changed = edit.validate_result(output["result"], files)
            except edit.EditError as error:
                return ExecutionReceipt(EffectState.FAILED, str(error)[:300], {})
            except Exception:
                return ExecutionReceipt(
                    EffectState.FAILED, "Proposta não gerada pelo modelo local; nada foi alterado.", {}
                )
        self._expire_proposals()
        while len(self._proposals) >= MAX_PROPOSALS:
            self._proposals.pop(min(self._proposals, key=lambda key: self._proposals[key]["expires"]))
        identifier = secrets.token_hex(6)
        self._proposals[identifier] = {
            "id": identifier,
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "instruction": request["instruction"],
            "files": changed,
            "expires": self._clock() + PROPOSAL_TTL,
        }
        receipt_msg = (
            f"Proposta gerada pelo provedor cloud {ai_protocol.LABELS[config['provider']]} "
            f"({config['model']}) para {len(changed)} arquivo(s). Revise o diff antes de aplicar; "
            "nada foi escrito."
            if engine == "cloud"
            else f"Proposta gerada para {len(changed)} arquivo(s). Revise o diff antes de aplicar; nada foi escrito."
        )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            receipt_msg,
            {"state_verified": True, "edit_id": identifier},
        )

    def _write(self, request):
        skipped = {"execution_skipped": True}
        try:
            proposal = self._proposals.pop(request["edit_id"], None)
            self._expire_proposals()
            same = proposal is not None and [
                (f["path"], f["before_sha"], f["after_sha"]) for f in proposal["files"]
            ] == [(f["path"], f["before_sha"], f["after_sha"]) for f in request["files"]]
            if not same or proposal["expires"] <= self._clock() or proposal["session_id"] != request["session_id"]:
                raise DeveloperError("Proposta expirada, descartada ou alterada; nada foi escrito.")
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi escrito.")
            for item in proposal["files"]:
                if edit.read_text(worktree, item["path"])[1] != item["before_sha"]:
                    raise DeveloperError(f"{item['path']} mudou depois da revisão; nada foi escrito.")
        except (DeveloperError, edit.EditError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        written = []
        try:
            for item in proposal["files"]:
                edit.write_verified(worktree, item["path"], item["before_sha"], item["after"], item["after_sha"])
                written.append(item["path"])
        except (edit.EditError, OSError):
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                f"A escrita parou depois de {len(written)} de {len(proposal['files'])} arquivo(s); algum "
                "arquivo pode ter sido alterado. Confira com `git status` e `git diff` na cópia. "
                "Sem nova tentativa automática.",
                {"written": written},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"{len(written)} arquivo(s) atualizado(s) na cópia {record['branch']}, conferidos por hash. "
            "Nada foi commitado.",
            {"state_verified": True, "files": written},
        )

    # --- test runs (phase 9c) ------------------------------------------------

    def _fingerprint(self, worktree):
        """Identify the exact code that would run: HEAD, tracked diff and untracked file contents."""
        git = self.git
        digest = hashlib.sha256()
        digest.update(git.run(worktree, "rev-parse", "HEAD").encode())
        digest.update(git.run(worktree, "diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv").encode("utf-8", "replace"))
        names = [n for n in git.run(worktree, "ls-files", "-o", "--exclude-standard").splitlines() if n]
        if len(names) > 2000:
            raise DeveloperError("Arquivos novos demais na cópia para identificar o que será executado.")
        for name in sorted(names):
            path = worktree / name
            digest.update(name.encode("utf-8", "replace"))
            if path.is_symlink() or not path.is_file():
                digest.update(b"?")
            elif path.stat().st_size > 1_000_000:
                digest.update(str(path.stat().st_size).encode())
            else:
                digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def _runs_list(self):
        return [{key: value for key, value in run.items()} for run in reversed(self._runs)]

    def _prepare_tests(self, payload):
        self._slot()
        record, worktree = self._session(payload.get("session_id"))
        python = run.clean_python(payload.get("python"), [self.root])
        target = run.clean_target(worktree, payload.get("target"))
        request = {
            "kind": "run_tests",
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "python": python,
            "target": target,
            "fingerprint": self._fingerprint(worktree),
            "timeout": self._test_timeout,
        }
        return self._seal(
            request,
            {
                "kind": "run_tests",
                "branch": record["branch"],
                "worktree": str(worktree),
                "python": python,
                "target": target or "(todos os testes que o pytest encontrar)",
                "timeout": self._test_timeout,
                "effect": (
                    "EXECUTA CÓDIGO DO REPOSITÓRIO: roda `python -m pytest -q` na cópia, o que importa e "
                    "executa os testes, conftest e plugins dela, incluindo o que você ou o modelo editou. "
                    "Sem shell e sem credenciais no ambiente, com limite de 120 s (a árvore de processos "
                    "é encerrada ao estourar) e saída limitada. Não há isolamento de rede nem de disco: "
                    "esse código pode acessar a rede e seus arquivos. Só confirme se confia no conteúdo "
                    "da cópia."
                ),
            },
        )

    def _run_tests(self, request):
        skipped = {"execution_skipped": True}
        try:
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"] or self._fingerprint(worktree) != request["fingerprint"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi executado.")
            python = run.clean_python(request["python"], [self.root])
            target = run.clean_target(worktree, request["target"])
        except (DeveloperError, run.RunError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            result = (self._runner or run.run_pytest)(worktree, python, target, timeout=request["timeout"])
        except run.RunError as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        entry = {
            "session_id": record["id"],
            "branch": record["branch"],
            "target": target,
            "exit_code": result["exit_code"],
            "timed_out": result["timed_out"],
            "seconds": result["seconds"],
            "truncated": result["truncated"],
            "output": result["output"],
            "finished_at": self._now().isoformat(),
        }
        self._runs = (self._runs + [entry])[-MAX_RUNS:]
        if result["timed_out"]:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                f"O pytest excedeu {request['timeout']} s e a árvore de processos foi encerrada. O código "
                "dos testes pode ter causado efeitos fora da cópia. Sem nova tentativa automática.",
                {"timed_out": True},
            )
        code = result["exit_code"]
        if code in (0, 1):
            verdict = "passaram" if code == 0 else "falharam"
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"Execução concluída em {result['seconds']} s: testes {verdict} (código {code}). Veja a saída abaixo.",
                {"state_verified": True, "exit_code": code},
            )
        return ExecutionReceipt(
            EffectState.FAILED,
            f"O pytest terminou com o código {code} (erro de uso, interrupção ou nenhum teste). Veja a saída.",
            {"exit_code": code},
        )

    # --- reviewed local commit (phase 9d) --------------------------------------

    def _prepare_commit(self, payload):
        self._slot()
        record, worktree = self._session(payload.get("session_id"))
        message = commit.clean_message(payload.get("message"))
        collected = commit.collect(self.git, worktree)
        request = {
            "kind": "commit",
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "base": self.git.run(worktree, "rev-parse", "HEAD"),
            "message": message,
            "entries": collected["entries"],
            "fingerprint": self._fingerprint(worktree),
        }
        return self._seal(
            request,
            {
                "kind": "commit",
                "branch": record["branch"],
                "worktree": str(worktree),
                "base": request["base"],
                "message": message,
                "author": f"{commit.AUTHOR_NAME} <{commit.AUTHOR_EMAIL}>",
                "files": collected["files"],
                "diff": collected["diff"],
                "effect": (
                    "Cria UM commit local na branch da cópia com exatamente estes arquivos e esta "
                    "mensagem, no nome do autor fixo acima. Sem hooks, sem assinatura, sem push e sem "
                    "rede; o repositório original não é alterado além do histórico da branch da cópia. "
                    "Se algo mudar na cópia antes de confirmar, nada é commitado."
                ),
            },
        )

    def _commit(self, request):
        skipped = {"execution_skipped": True}
        git = self.git
        try:
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi commitado.")
            now = commit.collect(git, worktree)
            if now["entries"] != request["entries"] or self._fingerprint(worktree) != request["fingerprint"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi commitado.")
            if git.run(worktree, "rev-parse", "HEAD") != request["base"]:
                raise DeveloperError("O HEAD da cópia mudou depois da revisão; nada foi commitado.")
        except (DeveloperError, commit.CommitError, edit.EditError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)

        def unstage():
            try:
                git.run(worktree, "reset", "-q")
                return True
            except DeveloperError:
                return False

        try:
            git.run(worktree, "add", "-A", "--", ".")
            staged = git.run(worktree, "diff", "--cached", "HEAD", "--no-renames", "--name-status", "-z")
            fields = [item for item in staged.split("\0") if item]
            pairs = sorted([[status, path] for status, path in zip(fields[::2], fields[1::2], strict=False)], key=lambda item: item[1])
            if pairs != request["entries"]:
                raise DeveloperError("O que seria commitado difere da revisão; nada foi commitado.")
            git.run(
                worktree,
                "-c", "user.name=" + commit.AUTHOR_NAME,
                "-c", "user.email=" + commit.AUTHOR_EMAIL,
                "-c", "commit.gpgsign=false",
                "commit", "--no-verify", "--no-gpg-sign", "--cleanup=verbatim", "-m", request["message"],
            )
        except DeveloperError as error:
            try:
                advanced = git.run(worktree, "rev-parse", "HEAD") != request["base"]
            except DeveloperError:
                advanced = True
            if advanced or not unstage():
                return ExecutionReceipt(
                    EffectState.UNCERTAIN,
                    "O commit foi interrompido e pode ter sido criado. Confira com `git log` e `git status` "
                    "na cópia. Sem nova tentativa automática.",
                    {},
                )
            return ExecutionReceipt(EffectState.FAILED, (str(error) or "Commit recusado.")[:300], {})
        try:
            head = git.run(worktree, "rev-parse", "HEAD")
            parent = git.run(worktree, "rev-parse", "HEAD^")
            body = git.run(worktree, "log", "-1", "--format=%B", "--no-show-signature")
            clean = git.run(worktree, "status", "--porcelain")
            if parent != request["base"] or body.rstrip() != request["message"].rstrip() or clean:
                raise DeveloperError("verificação")
        except DeveloperError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "O commit foi criado, mas a verificação final não confere. Confira com `git log` e `git status` "
                "na cópia. Sem nova tentativa automática.",
                {},
            )
        self._commits = (self._commits + [{
            "session_id": record["id"],
            "branch": record["branch"],
            "commit": head,
            "subject": request["message"].split("\n", 1)[0],
            "files": len(request["entries"]),
            "at": self._now().isoformat(),
        }])[-MAX_COMMITS:]
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Commit {head[:12]} criado na cópia {record['branch']} com {len(request['entries'])} arquivo(s). "
            "Nada foi enviado.",
            {"state_verified": True, "commit": head},
        )

    # --- publishing the branch (phase 9e-1) ------------------------------------

    def _origin(self, worktree):
        try:
            url = self.git.run(worktree, "config", "--get", "remote.origin.url")
        except DeveloperError:
            raise DeveloperError("O repositório não tem o remoto 'origin'; nada a publicar.") from None
        try:
            return self._publisher.check_remote(url)
        except publish.PublishError as error:
            raise DeveloperError(str(error)) from None

    def _own_commits(self, record, worktree):
        out = self.git.run(worktree, "log", "--reverse", "--format=%H%x09%s", record["base"] + "..HEAD")
        commits = [line.split("\t", 1) for line in out.splitlines() if line]
        if not commits:
            raise DeveloperError("A cópia não tem commits novos para publicar. Faça um commit antes.")
        if len(commits) > 50:
            raise DeveloperError("Mais de 50 commits na branch; divida a publicação.")
        return commits

    def _prepare_push(self, payload):
        self._slot()
        record, worktree = self._session(payload.get("session_id"))
        if self.git.run(worktree, "status", "--porcelain"):
            raise DeveloperError("A cópia tem alterações não commitadas; faça o commit antes de publicar.")
        url, owner, repo = self._origin(worktree)
        self._publisher.git_args()  # fails early when the credential tool is missing
        commits = self._own_commits(record, worktree)
        head = self.git.run(worktree, "rev-parse", "HEAD")
        stat = self.git.run(worktree, "diff", "--stat", "--no-color", record["base"] + "..HEAD")
        request = {
            "kind": "push",
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "base": record["base"],
            "head": head,
            "url": url,
            "commits": [[sha, subject[:200]] for sha, subject in commits],
        }
        return self._seal(
            request,
            {
                "kind": "push",
                "branch": record["branch"],
                "worktree": str(worktree),
                "base": record["base"],
                "head": head,
                "remote": f"{owner}/{repo}",
                "url": url,
                "commits": [{"sha": sha[:12], "subject": subject[:200]} for sha, subject in commits],
                "stat": stat[:4000],
                "effect": (
                    f"ENVIA o código desta branch para github.com/{owner}/{repo}, como a branch nova "
                    f"{record['branch']}, usando o login do GitHub CLI (gh) que você já fez. Publica os "
                    f"{len(commits)} commit(s) acima e todo o conteúdo deles; depois de publicado, "
                    "não dá para desfazer sem apagar a branch no GitHub. Sem force e sem sobrescrever: se a "
                    "branch já existir no remoto, nada é enviado. O Git roda sem hooks."
                ),
            },
        )

    def _push(self, request):
        skipped = {"execution_skipped": True}
        git, publisher = self.git, self._publisher
        try:
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"] or git.run(worktree, "rev-parse", "HEAD") != request["head"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi enviado.")
            if git.run(worktree, "status", "--porcelain"):
                raise DeveloperError("A cópia tem alterações não commitadas; nada foi enviado.")
            url, _, _ = self._origin(worktree)
            if url != request["url"]:
                raise DeveloperError("O remoto 'origin' mudou depois da revisão; nada foi enviado.")
            commits = self._own_commits(record, worktree)
            if [[sha, subject[:200]] for sha, subject in commits] != request["commits"]:
                raise DeveloperError("Os commits mudaram depois da revisão; nada foi enviado.")
            args, env = publisher.git_args(), publisher.env()
            ref = "refs/heads/" + request["branch"]
            if git.run_env(worktree, *args, "ls-remote", "--heads", url, ref, env_extra=env):
                raise DeveloperError("A branch já existe no GitHub; nada foi enviado (sem sobrescrever).")
        except (DeveloperError, publish.PublishError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)

        def remote_head():
            line = git.run_env(worktree, *args, "ls-remote", "--heads", url, ref, env_extra=env, timeout=60)
            return line.split("\t", 1)[0] if line else ""

        try:
            git.run_env(
                worktree, *args, "push", "--no-verify", url, f"{ref}:{ref}", env_extra=env, timeout=PUSH_TIMEOUT
            )
            error = None
        except DeveloperError as failure:
            error = failure
        try:
            seen = remote_head()
        except DeveloperError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar no GitHub se a branch foi enviada. Confira a página do repositório "
                "antes de repetir. Sem nova tentativa automática.",
                {},
            )
        if seen == request["head"]:
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"Branch {request['branch']} publicada em {url[:-4]} no commit {seen[:12]}.",
                {"state_verified": True, "remote_head": seen, "url": url},
            )
        if error is None or seen:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "O GitHub mostra um estado diferente do esperado para a branch. Confira a página do repositório. "
                "Sem nova tentativa automática.",
                {},
            )
        return ExecutionReceipt(
            EffectState.FAILED,
            "O envio foi recusado ou falhou e a branch não existe no GitHub. Confira `gh auth status` e as "
            "permissões do repositório.",
            {},
        )

    # --- draft pull request (phase 9e-2) ---------------------------------------

    def _prepare_pr(self, payload):
        self._slot()
        record, worktree = self._session(payload.get("session_id"))
        try:
            base = publish.clean_base(payload.get("base"))
            title = publish.clean_title(payload.get("title"))
            body = publish.clean_body(payload.get("body"))
        except publish.PublishError as error:
            raise DeveloperError(str(error)) from None
        url, owner, repo = self._origin(worktree)
        self._publisher.git_args()
        commits = self._own_commits(record, worktree)
        head = self.git.run(worktree, "rev-parse", "HEAD")
        if base == record["branch"]:
            raise DeveloperError("A branch de destino não pode ser a própria branch da cópia.")
        request = {
            "kind": "pr",
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "head": head,
            "url": url,
            "owner": owner,
            "repo": repo,
            "base": base,
            "title": title,
            "body": body,
        }
        return self._seal(
            request,
            {
                "kind": "pr",
                "branch": record["branch"],
                "head": head,
                "remote": f"{owner}/{repo}",
                "url": url,
                "base": base,
                "title": title,
                "body": body,
                "commits": [{"sha": sha[:12], "subject": subject[:200]} for sha, subject in commits],
                "effect": (
                    f"CRIA um pull request RASCUNHO em github.com/{owner}/{repo}, de {record['branch']} para "
                    f"{base}, com este título e esta descrição, usando o login do GitHub CLI (gh). A branch "
                    "precisa já estar publicada no commit acima. O PR fica visível a quem tem acesso ao "
                    "repositório, mas é só rascunho: o Jarvis nunca o marca como pronto nem faz merge. Se já "
                    "existir um PR dessa branch, nada é criado."
                ),
            },
        )

    def _open_pr(self, request):
        skipped = {"execution_skipped": True}
        git, publisher = self.git, self._publisher
        repo_arg = f"{request['owner']}/{request['repo']}"
        try:
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"] or git.run(worktree, "rev-parse", "HEAD") != request["head"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi criado.")
            url, _, _ = self._origin(worktree)
            if url != request["url"]:
                raise DeveloperError("O remoto 'origin' mudou depois da revisão; nada foi criado.")
            args, env = publisher.git_args(), publisher.env()
            ref = "refs/heads/" + request["branch"]
            line = git.run_env(worktree, *args, "ls-remote", "--heads", url, ref, env_extra=env)
            if (line.split("\t", 1)[0] if line else "") != request["head"]:
                raise DeveloperError("A branch não está publicada no GitHub neste commit; publique antes. Nada foi criado.")
            code, listing = publisher.gh(
                ["pr", "list", "--repo", repo_arg, "--head", request["branch"], "--state", "all",
                 "--json", "number", "--limit", "5"]
            )
            if code != 0 or not listing:
                raise DeveloperError("Não foi possível verificar PRs existentes (confira `gh auth status`); nada foi criado.")
            if json.loads(listing) != []:
                raise DeveloperError("Já existe um PR para esta branch; nada foi criado.")
        except (DeveloperError, publish.PublishError, ValueError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            code, out = publisher.gh(
                ["pr", "create", "--draft", "--repo", repo_arg, "--head", request["branch"],
                 "--base", request["base"], "--title", request["title"], "--body-file", "-"],
                stdin=request["body"].encode("utf-8"),
            )
        except publish.PublishError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "A criação do PR foi interrompida e ele pode ter sido criado. Confira a página de pull requests "
                "do repositório antes de repetir. Sem nova tentativa automática.",
                {},
            )
        match = publish.PR_URL.search(out.splitlines()[-1]) if out else None
        if code != 0 or not match or (match.group(1), match.group(2)) != (request["owner"], request["repo"]):
            return ExecutionReceipt(
                EffectState.UNCERTAIN if match or code == 0 else EffectState.FAILED,
                "O GitHub CLI não confirmou a criação do PR. Confira a página de pull requests do repositório "
                "antes de repetir. Sem nova tentativa automática."
                if match or code == 0
                else "O GitHub CLI recusou criar o PR (confira `gh auth status`, a permissão e a branch de destino).",
                {},
            )
        pr_url = match.group(0)
        try:
            code, view = publisher.gh(
                ["pr", "view", pr_url, "--json", "isDraft,headRefName,headRefOid,baseRefName,state"]
            )
            data = json.loads(view) if code == 0 and view else {}
        except (publish.PublishError, ValueError):
            data = {}
        if (
            data.get("isDraft") is True
            and data.get("headRefName") == request["branch"]
            and data.get("headRefOid") == request["head"]
            and data.get("baseRefName") == request["base"]
            and data.get("state") == "OPEN"
        ):
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                f"PR rascunho criado: {pr_url}",
                {"state_verified": True, "pr_url": pr_url},
            )
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            f"O PR foi criado em {pr_url}, mas não consegui verificar que é rascunho no commit certo. Abra o "
            "link e confira. Sem nova tentativa automática.",
            {"pr_url": pr_url},
        )

    # --- reconciliation / resuming (phase 9f) ---------------------------------

    def _reconcile(self, payload):
        """Read-only picture of one session. Never writes, never retries, never raises for remote errors."""
        record, worktree = self._session(payload.get("session_id"))
        git = self.git
        head = git.run(worktree, "rev-parse", "HEAD")
        dirty = [line for line in git.run(worktree, "status", "--porcelain").splitlines() if line]
        ahead = [line for line in git.run(worktree, "log", "--format=%H", record["base"] + "..HEAD").splitlines() if line]
        result = {
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "base": record["base"],
            "head": head,
            "uncommitted": len(dirty),
            "commits_ahead": len(ahead),
            "remote": None,
        }
        if payload.get("remote") is not True:
            return result
        remote = {"checked": True, "origin": None, "branch": None, "pull_requests": None, "errors": []}
        result["remote"] = remote
        try:
            url, owner, repo = self._origin(worktree)
        except DeveloperError as error:
            remote["errors"].append(str(error))
            return result
        remote["origin"] = f"{owner}/{repo}"
        ref = "refs/heads/" + record["branch"]
        try:
            line = git.run_env(
                worktree, *self._publisher.git_args(), "ls-remote", "--heads", url, ref,
                env_extra=self._publisher.env(), timeout=60,
            )
            seen = line.split("\t", 1)[0] if line else ""
            remote["branch"] = {
                "published": bool(seen),
                "head": seen or None,
                "same_as_local": bool(seen) and seen == head,
            }
        except (DeveloperError, publish.PublishError) as error:
            remote["errors"].append(f"Não foi possível consultar a branch no GitHub: {str(error)[:200]}")
        try:
            code, listing = self._publisher.gh(
                ["pr", "list", "--repo", f"{owner}/{repo}", "--head", record["branch"], "--state", "all",
                 "--json", "number,url,state,isDraft", "--limit", "5"]
            )
            items = json.loads(listing) if code == 0 and listing else None
            if not isinstance(items, list):
                raise ValueError
            remote["pull_requests"] = [
                {
                    "number": item.get("number") if isinstance(item.get("number"), int) else None,
                    "url": item["url"] if isinstance(item.get("url"), str) and publish.PR_URL.fullmatch(item["url"]) else None,
                    "state": item.get("state") if item.get("state") in {"OPEN", "CLOSED", "MERGED"} else None,
                    "draft": item.get("isDraft") is True,
                }
                for item in items[:5]
                if isinstance(item, dict)
            ]
        except (publish.PublishError, ValueError):
            remote["errors"].append("Não foi possível listar os PRs no GitHub (confira `gh auth status`).")
        for pr in (remote["pull_requests"] or [])[:3]:
            pr["checks"] = None
            if pr["state"] != "OPEN" or pr["number"] is None:
                continue
            try:
                code, view = self._publisher.gh(
                    ["pr", "view", str(pr["number"]), "--repo", f"{owner}/{repo}", "--json", "statusCheckRollup"]
                )
                data = json.loads(view) if code == 0 and view else None
                pr["checks"] = publish.normalize_checks(data["statusCheckRollup"]) if isinstance(data, dict) else None
                if pr["checks"] is None:
                    raise ValueError
            except (publish.PublishError, ValueError, KeyError):
                remote["errors"].append(f"Não foi possível ler os checks do PR {pr['number']}.")
        return result

    # --- removing a copy (phase 9g) ---------------------------------------------

    def _ignored(self, worktree):
        out = self.git.run(worktree, "status", "--porcelain", "--ignored")
        return [line[3:] for line in out.splitlines() if line.startswith("!! ")]

    def _prepare_remove(self, payload):
        self._slot()
        record, worktree = self._session(payload.get("session_id"))
        git = self.git
        dirty = [line for line in git.run(worktree, "status", "--porcelain").splitlines() if line]
        if dirty:
            raise DeveloperError(
                f"A cópia tem {len(dirty)} alteração(ões) não commitada(s) ou arquivo(s) novo(s). Faça o commit ou "
                "apague a cópia manualmente: o Jarvis não descarta trabalho não commitado."
            )
        ignored = self._ignored(worktree)
        head = git.run(worktree, "rev-parse", "HEAD")
        ahead = [line for line in git.run(worktree, "log", "--format=%h%x09%s", record["base"] + "..HEAD").splitlines() if line]
        request = {
            "kind": "remove",
            "session_id": record["id"],
            "branch": record["branch"],
            "worktree": str(worktree),
            "repository": record["repository"],
            "head": head,
            "ignored": ignored[:200],
        }
        return self._seal(
            request,
            {
                "kind": "remove",
                "branch": record["branch"],
                "worktree": str(worktree),
                "repository": record["repository"],
                "head": head,
                "commits": [{"sha": line.split("\t", 1)[0], "subject": line.split("\t", 1)[-1][:200]} for line in ahead[:50]],
                "ignored": ignored[:50],
                "ignored_total": len(ignored),
                "effect": (
                    "APAGA a pasta desta cópia e o registro da sessão. A branch só é apagada se já estiver mesclada no "
                    "repositório original; se tiver commits ainda não mesclados, ela é mantida (os commits continuam "
                    "no repositório). Arquivos ignorados pelo Git dentro da cópia (lista abaixo) também são apagados "
                    "e não vão para a lixeira. O repositório original e a branch remota não são alterados."
                ),
            },
        )

    def _remove(self, request):
        skipped = {"execution_skipped": True}
        git = self.git
        saved = self._record(self.root / "sessions" / (str(request["session_id"]) + ".json"))
        if saved is not None and not Path(saved["repository"]).is_dir():
            return ExecutionReceipt(
                EffectState.FAILED,
                "O repositório original não está mais no lugar; nada foi removido. Apague a pasta da cópia manualmente.",
                skipped,
            )
        try:
            record, worktree = self._session(request["session_id"])
            if str(worktree) != request["worktree"] or git.run(worktree, "rev-parse", "HEAD") != request["head"]:
                raise DeveloperError("A cópia mudou depois da revisão; nada foi removido.")
            if git.run(worktree, "status", "--porcelain"):
                raise DeveloperError("A cópia tem alterações não commitadas; nada foi removido.")
            if self._ignored(worktree)[:200] != request["ignored"]:
                raise DeveloperError("Os arquivos ignorados da cópia mudaram depois da revisão; nada foi removido.")
            repository = Path(record["repository"])
            if repository.is_symlink() or not repository.is_dir():
                raise DeveloperError(
                    "O repositório original não está mais no lugar; nada foi removido. Apague a pasta da cópia manualmente."
                )
            if not git.succeeds(repository, "rev-parse", "--git-dir"):
                raise DeveloperError("O caminho original não é mais um repositório Git; nada foi removido.")
        except (DeveloperError, edit.EditError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            git.run(repository, "worktree", "remove", str(worktree))
        except DeveloperError as error:
            if worktree.exists():
                return ExecutionReceipt(EffectState.FAILED, (str(error) or "O Git recusou remover a cópia.")[:300], {})
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "A remoção foi interrompida e a pasta já não existe. Confira com `git worktree list` no repositório "
                "original. Sem nova tentativa automática.",
                {},
            )
        try:
            still = str(worktree) in git.run(repository, "worktree", "list", "--porcelain")
        except DeveloperError:
            still = True
        if worktree.exists() or still:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "O Git terminou, mas a cópia ainda aparece. Confira a pasta e `git worktree list`. "
                "Sem nova tentativa automática.",
                {},
            )
        kept = False
        try:
            git.run(repository, "branch", "-d", request["branch"])
        except DeveloperError:
            kept = git.succeeds(repository, "show-ref", "--verify", "--quiet", "refs/heads/" + request["branch"])
        try:
            (self.root / "sessions" / (record["id"] + ".json")).unlink()
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "A cópia foi removida, mas não consegui apagar o registro da sessão; ele aparece como cópia ausente. "
                "Apague o arquivo sessions/" + record["id"] + ".json manualmente.",
                {"worktree_removed": True},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Cópia removida" + (
                f"; a branch {request['branch']} foi mantida no repositório original porque tem commits ainda não mesclados."
                if kept else " e a branch foi apagada (já estava mesclada)."
            ),
            {"state_verified": True, "branch_kept": kept},
        )

    # --- execution ----------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "developer" or proposal.action not in {"apply", "edit_generate", "apply_edit", "run_tests", "commit", "push", "pr", "remove"}:
                raise ValueError("Ação do modo Desenvolvedor inválida.")
            item = self._draft(proposal.parameters)
            kind = item["request"].get("kind", "apply")
            if kind != proposal.action:
                raise ValueError("A revisão não corresponde à ação.")
            self._pending.pop(proposal.parameters["request_id"])
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        request = item["request"]
        if kind == "edit_generate":
            return self._generate(request)
        if kind == "apply_edit":
            return self._write(request)
        if kind == "run_tests":
            return self._run_tests(request)
        if kind == "commit":
            return self._commit(request)
        if kind == "push":
            return self._push(request)
        if kind == "pr":
            return self._open_pr(request)
        if kind == "remove":
            return self._remove(request)
        try:
            resolved, base, _, _ = self._inspect(request["repository"])
            if str(resolved) != request["repository"] or base != request["base"]:
                raise DeveloperError("O repositório mudou depois da revisão; nada foi criado.")
            worktree = Path(request["worktree"])
            if worktree.exists() or worktree.is_symlink():
                raise DeveloperError("A pasta da cópia já existe; nada foi criado.")
            git = self.git
            if git.succeeds(resolved, "show-ref", "--verify", "--quiet", "refs/heads/" + request["branch"]):
                raise DeveloperError("A branch já existe; nada foi criado.")
        except DeveloperError as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / "sessions").mkdir(exist_ok=True)
            git.run(
                resolved,
                "-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false",
                "worktree", "add", "-b", request["branch"], str(worktree), base,
            )
            head = git.run(worktree, "rev-parse", "HEAD")
            branch = git.run(worktree, "symbolic-ref", "--short", "HEAD")
            if head != base or branch != request["branch"]:
                raise DeveloperError("A cópia criada não confere com a revisão.")
            record = {
                "version": 1,
                "id": request["id"],
                "repository": request["repository"],
                "branch": request["branch"],
                "worktree": request["worktree"],
                "base": base,
                "created_at": self._now().isoformat(),
            }
            target = self.root / "sessions" / (request["id"] + ".json")
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(target)
        except (DeveloperError, OSError):
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                f"A preparação foi interrompida; a branch {request['branch']} e a pasta da cópia podem "
                "ter sido criadas. Confira com `git worktree list` no repositório antes de repetir. "
                "Sem nova tentativa automática.",
                {"branch": request["branch"]},
            )
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Cópia preparada na branch {request['branch']} a partir de {base[:12]}. "
            "O repositório original não foi alterado além do registro do worktree.",
            {"state_verified": True, "branch": request["branch"]},
        )
