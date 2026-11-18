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
