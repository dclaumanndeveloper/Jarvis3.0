"""Publishing a developer branch to GitHub: what may be contacted and how credentials are used.

Only HTTPS github.com remotes are accepted. Git gets no credentials of its own: the GitHub CLI
(`gh`), already signed in by the user, acts as the credential helper for this single command.
Nothing is ever force-pushed.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

REMOTE = re.compile(r"https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})")
GH_ENV = (
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "GH_CONFIG_DIR",
    "HOMEDRIVE", "HOMEPATH", "SYSTEMDRIVE",
)


class PublishError(ValueError):
    """User-facing, safe message."""


class Publisher:
    """Strict default policy; tests substitute a lenient one for local bare repositories."""

    def check_remote(self, url) -> tuple[str, str, str]:
        if not isinstance(url, str) or len(url) > 300 or any(ord(c) < 33 for c in url):
            raise PublishError("O remoto 'origin' não é um endereço HTTPS do GitHub.")
        text = url[:-4] if url.endswith(".git") else url
        match = REMOTE.fullmatch(text)
        if not match or match.group(2) in {".", ".."} or match.group(2).endswith("."):
            raise PublishError(
                "O remoto 'origin' do repositório precisa ser https://github.com/<dono>/<repo> "
                "(SSH, outros hosts, portas e credenciais na URL não são aceitos)."
            )
        return f"https://github.com/{match.group(1)}/{match.group(2)}.git", match.group(1), match.group(2)

    def git_args(self) -> list[str]:
        gh = shutil.which("gh")
        if not gh or not Path(gh).is_absolute():
            raise PublishError(
                "O GitHub CLI (gh) não foi encontrado. Instale-o e rode `gh auth login` para publicar."
            )
        helper = '!"' + gh.replace("\\", "/") + '" auth git-credential'
        return [
            "-c", "credential.helper=",
            "-c", "credential.helper=" + helper,
            "-c", "protocol.allow=never",
            "-c", "protocol.https.allow=always",
            "-c", "http.followRedirects=false",
        ]

    def env(self) -> dict[str, str]:
        return {key: os.environ[key] for key in GH_ENV if key in os.environ}

    def gh(self, arguments, *, stdin=None):
        return run_gh(arguments, stdin=stdin)


BASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})/pull/([0-9]{1,9})")
GH_TIMEOUT = 60
GH_OUTPUT_LIMIT = 64 * 1024


def clean_base(value) -> str:
    if (
        not isinstance(value, str)
        or not BASE.fullmatch(value)
        or ".." in value
        or value.endswith(("/", ".lock", "."))
        or "//" in value
    ):
        raise PublishError("Informe o nome da branch de destino do PR (por exemplo, main).")
    return value


def clean_title(value) -> str:
    if not isinstance(value, str):
        raise PublishError("O título do PR é inválido.")
    text = value.strip()
    if not 1 <= len(text) <= 120 or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise PublishError("O título deve ter de 1 a 120 caracteres, em uma linha.")
    return text


def clean_body(value) -> str:
    text = "" if value in (None,) else value
    if not isinstance(text, str) or "\0" in text or len(text) > 4000:
        raise PublishError("A descrição do PR deve ter até 4.000 caracteres.")
    return text.replace("\r\n", "\n").strip()


def run_gh(arguments, *, stdin: bytes | None = None, timeout: float = GH_TIMEOUT) -> tuple[int, str]:
    """Run the GitHub CLI with a fixed executable, a list of arguments and a minimal environment."""
    import subprocess

    gh = shutil.which("gh")
    if not gh or not Path(gh).is_absolute():
        raise PublishError("O GitHub CLI (gh) não foi encontrado. Instale-o e rode `gh auth login`.")
    keep = ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "COMSPEC", "PATHEXT")
    env = {key: os.environ[key] for key in keep + GH_ENV if key in os.environ}
    env.update(GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", NO_COLOR="1", CLICOLOR="0")
    try:
        completed = subprocess.run(
            [gh, *arguments], input=stdin if stdin is not None else b"", capture_output=True, timeout=timeout,
            env=env, shell=False, check=False,
        )
    except subprocess.TimeoutExpired:
        raise PublishError("O GitHub CLI excedeu o prazo e foi encerrado; confira no GitHub antes de repetir.") from None
    except OSError:
        raise PublishError("Não foi possível executar o GitHub CLI.") from None
    return completed.returncode, completed.stdout[:GH_OUTPUT_LIMIT].decode("utf-8", "replace").strip()


CHECK_LIMIT = 50
_GOOD = {"SUCCESS"}
_BAD = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ACTION_REQUIRED"}
_NEUTRAL = {"NEUTRAL", "SKIPPED", "STALE"}
_CHECK_URL = re.compile(r"https://github\.com/[A-Za-z0-9._/#?=&%-]{1,300}")


def normalize_checks(rollup) -> dict:
    """Reduce a `statusCheckRollup` to safe, bounded data. Anything unexpected becomes 'pending'."""
    if not isinstance(rollup, list):
        raise ValueError("rollup")
    items = []
    for entry in rollup[:CHECK_LIMIT]:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") if isinstance(entry.get("name"), str) else entry.get("context")
        if not isinstance(name, str):
            continue
        name = "".join(c for c in name if c.isprintable())[:100]
        if not name:
            continue
        if entry.get("__typename") == "StatusContext" or "context" in entry:
            raw = entry.get("state")
        else:
            raw = entry.get("conclusion") if entry.get("status") == "COMPLETED" else None
        raw = raw.upper() if isinstance(raw, str) else ""
        state = "success" if raw in _GOOD else "failure" if raw in _BAD else "neutral" if raw in _NEUTRAL else "pending"
        link = entry.get("detailsUrl") or entry.get("targetUrl")
        items.append({
            "name": name,
            "state": state,
            "url": link if isinstance(link, str) and _CHECK_URL.fullmatch(link) else None,
        })
    counts = {key: sum(1 for item in items if item["state"] == key) for key in ("success", "failure", "pending", "neutral")}
    overall = "failure" if counts["failure"] else "pending" if counts["pending"] else "success" if counts["success"] else "none"
    return {"overall": overall, "counts": counts, "items": items, "truncated": len(rollup) > CHECK_LIMIT}
