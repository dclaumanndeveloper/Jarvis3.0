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
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt

GIT_TIMEOUT = 60
MAX_SESSIONS = 100
MAX_RECORD = 32 * 1024
REVIEW_TTL = 300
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

    def _execute(self, repository, arguments, timeout, allow):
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
                env=git_environment(),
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

    def __init__(self, data_dir, *, git=None, clock=time.monotonic, now=None):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.root = data_dir / "developer_worktrees"
        self._git, self._clock = git, clock
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._pending = {}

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
            self.git
            git_ready, message = True, "Git encontrado."
        except DeveloperError as error:
            git_ready, message = False, str(error)
        return {
            "git_ready": git_ready,
            "message": message,
            "folder": str(self.root),
            "sessions": sessions,
            "invalid_records": invalid,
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
        if action != "prepare" or not isinstance(payload, dict):
            raise DeveloperError("Ação do modo Desenvolvedor inválida.")
        self._expire()
        if len(self._pending) >= 2:
            raise DeveloperError("Descarte as revisões anteriores antes de preparar outra.")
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

    def summary(self, parameters):
        item = self._draft(parameters)["request"]
        return (
            f"Modo Desenvolvedor: criar a branch {item['branch']} e uma cópia Git do commit "
            f"{item['base'][:12]} em {item['worktree']}. Executar somente os dados da prévia."
        )

    def discard(self):
        self._pending.clear()

    reset = discard

    def close(self):
        self._pending.clear()

    # --- execution ----------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "developer" or proposal.action != "apply":
                raise ValueError("Ação do modo Desenvolvedor inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        request = item["request"]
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
