"""Phase 14 helper: run everything that can be checked automatically on this computer.

Run from the repository root after ``python scripts/dev.py setup``::

    python scripts/windows_validation.py

It runs ``dev.py doctor`` and ``dev.py check --tests`` for each scope, then a few read-only probes
that only exist on Windows (the foreground application name, the Windows credential vault backend
and the plugin Job Object). It writes one Markdown report under ``.artifacts/`` with the results
and the manual checklist from docs/VALIDATION.md, to be filled in and sent back.

Nothing is installed, no personal data is read, and nothing is sent anywhere: the tests use
temporary folders, and the probes only report names, never window titles or secrets.
"""

from __future__ import annotations

import argparse
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.executable)
TAIL = 40

MANUAL = (
    ("Olho de Deus", "python scripts/earth_smoke.py --yes (rede real; relate a saída inteira)"),
    ("Cofre", "perfil de IA de teste: chave aparece nas Credenciais do Windows e some ao remover"),
    ("F8 global", "segurar F8 em outra janela grava e gera rascunho"),
    ("Controle do computador", "volume 30, silenciar, abrir downloads e bloquear a tela"),
    ("Notificações", "aviso de uma tarefa com prazo hoje"),
    ("Modelos locais", "Ollama, whisper.cpp, Vosk, faster-whisper e Piper reais (seção 4)"),
    ("Tempo de tela", "ligar, usar dois apps, conferir só nomes de aplicativo, apagar tudo"),
    ("Visão", "câmera e tela uma vez; visão contínua para na hora; janela ativa sem título"),
    ("Identificação facial", "cadastrar com consentimento, identificar, apagar"),
    ("Janelas e telas", "abrir Tarefas e Conversa em janelas na outra tela; confirmar numa delas"),
    ("Atualização", "fixar chave de teste, instalar pela revisão, recusar instalador trocado"),
    ("Plugins", "plugin que tenta rede, arquivos e programas: tudo negado, job_object"),
    ("Importar do 2.0", "importar %APPDATA%\\Jarvis2.0 num projeto de teste; repetir não duplica"),
    ("Senha e troca de perfil", "senha pedida ao abrir; Trocar agora isola notas e aprovações"),
    ("Contas externas", "Telegram, Google/Outlook e GitHub com contas de teste (seção 5)"),
    ("CI", "liberar a cobrança do GitHub Actions e rodar Development checks no main"),
)


def run(command, cwd=ROOT, timeout=3600):
    started = time.monotonic()
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        code, output = result.returncode, (result.stdout or "") + (result.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as error:
        code, output = -1, f"{type(error).__name__}: {error}"
    lines = output.strip().splitlines()
    return {
        # Shown without the absolute paths, which name the person's folders.
        "command": " ".join(
            [
                "python",
                *(
                    Path(part).relative_to(ROOT).as_posix()
                    if str(part).startswith(str(ROOT))
                    else str(part)
                    for part in command[1:]
                ),
            ]
        ),
        "code": code,
        "seconds": round(time.monotonic() - started, 1),
        "tail": "\n".join(lines[-TAIL:]),
    }


def probes():
    """Read-only checks that only make sense on Windows. Each returns (name, ok, detail)."""
    if sys.platform != "win32":
        return [("Sondas do Windows", None, "não executadas: este computador não é Windows")]
    sys.path.insert(0, str(ROOT / "packages" / "core" / "src"))
    found = []
    try:
        from jarvis_core.screen_time import windows_foreground

        name = windows_foreground()
        found.append(("Aplicativo em primeiro plano", bool(name), f"nome lido: {name!r}"))
    except Exception as error:  # noqa: BLE001 - a probe reports, never crashes the report
        found.append(("Aplicativo em primeiro plano", False, type(error).__name__))
    try:
        from keyring.backends.Windows import WinVaultKeyring

        found.append(("Cofre do Windows", True, f"backend disponível: {WinVaultKeyring.__name__}"))
    except Exception as error:  # noqa: BLE001
        found.append(("Cofre do Windows", False, type(error).__name__))
    try:
        from jarvis_core.plugin_runner import run_plugin

        with tempfile.TemporaryDirectory() as folder:
            source = "def ok():\n    return 'ok'\n"
            result = run_plugin(folder, "sonda", "ok", source, {}, (), timeout=60)
        isolation = result.get("isolation", []) if isinstance(result, dict) else []
        detail = f"isolamento: {isolation}"
        found.append(("Job Object do plugin", "job_object" in isolation, detail))
    except Exception as error:  # noqa: BLE001
        found.append(("Job Object do plugin", False, f"{type(error).__name__}: {error}"[:200]))
    return found


def report(results, found, path):
    lines = [
        "# Validação no computador real (Fase 14)",
        "",
        f"- Data: {datetime.now().isoformat(timespec='seconds')}",
        f"- Sistema: {platform.platform()}",
        f"- Python: {platform.python_version()}",
        "",
        "## Verificações automáticas",
        "",
        "| Etapa | Resultado | Tempo |",
        "| --- | --- | --- |",
    ]
    for item in results:
        state = "passou" if item["code"] == 0 else f"falhou (código {item['code']})"
        lines.append(f"| `{item['command']}` | {state} | {item['seconds']} s |")
    lines += ["", "## Sondas do Windows (somente leitura)", ""]
    for name, ok, detail in found:
        if ok is None:
            lines.append(f"- **{name}:** {detail}")
        else:
            lines.append(f"- **{name}:** {'ok' if ok else 'falhou'} ({detail})")
    lines += ["", "## Saída das etapas que falharam", ""]
    failed = [item for item in results if item["code"] != 0]
    if not failed:
        lines.append("Nenhuma.")
    for item in failed:
        lines += [f"### `{item['command']}`", "", "```text", item["tail"], "```", ""]
    lines += ["", "## Roteiro manual (marque e anote o que viu)", ""]
    for name, how in MANUAL:
        lines.append(f"- [ ] **{name}:** {how}. Resultado:")
    lines += ["", "Veja os passos completos em docs/VALIDATION.md.", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--scope",
        action="append",
        choices=("core", "frontend", "rust"),
        help="Limita a uma ou mais partes (padrão: todas).",
    )
    args = parser.parse_args(argv)
    scopes = args.scope or ["core", "frontend", "rust"]
    dev = [str(PYTHON), str(ROOT / "scripts" / "dev.py")]
    results = [run([*dev, "doctor"], timeout=300)]
    for scope in scopes:
        print(f"Verificando {scope}…", flush=True)
        results.append(run([*dev, "check", "--scope", scope, "--tests"]))
    found = probes()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = report(results, found, ROOT / ".artifacts" / f"validacao-windows-{stamp}.md")
    print(f"Relatório: {path}")
    return 0 if all(item["code"] == 0 for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
