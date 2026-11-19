"""Portable, explicit development entrypoint. Bootstrap requires Python >=3.11."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "apps" / "desktop"
RUST = DESKTOP / "src-tauri"
VERSIONS = json.loads((ROOT / "devtools" / "toolchain.json").read_text(encoding="utf-8"))
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STEPS: list[dict] = []


def executable(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise ValueError(f"Missing {name}; see docs/DEVELOPMENT.md (do not bypass the check).")
    return found


def version(name: str) -> str:
    command = [str(PYTHON), "--version"] if name == "python" else [executable(name), "--version"]
    if name == "rustc":
        # Unlike the rustc shim, rustup run fails if absent rather than installing.
        command = [executable("rustup"), "run", VERSIONS["rust"], "rustc", "--version"]
    output = subprocess.check_output(command, text=True, cwd=ROOT, stderr=subprocess.STDOUT)
    return output.strip().split()[1 if name in {"python", "rustc", "uv"} else 0].lstrip("v")


def validate_versions(names: list[str]) -> None:
    for name in names:
        expected = VERSIONS["rust" if name == "rustc" else name]
        actual = version(name)
        if actual != expected:
            raise ValueError(
                f"{name}: expected {expected}, found {actual}. See docs/DEVELOPMENT.md."
            )
        print(f"{name}: {actual}", flush=True)


def contracts() -> None:
    """Prevent duplicated version declarations and manifests from drifting."""
    for filename, key in ((".python-version", "python"), (".node-version", "node")):
        if (ROOT / filename).read_text().strip() != VERSIONS[key]:
            raise ValueError(f"{filename} differs from devtools/toolchain.json")
    rust = tomllib.loads((ROOT / "rust-toolchain.toml").read_text())
    if rust["toolchain"]["channel"] != VERSIONS["rust"]:
        raise ValueError("Rust toolchain drift")
    package = json.loads((DESKTOP / "package.json").read_text())
    if package["engines"] != {key: VERSIONS[key] for key in ("node", "npm")}:
        raise ValueError("Node/npm engine drift")
    if package["packageManager"] != f"npm@{VERSIONS['npm']}":
        raise ValueError("npm packageManager drift")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    if project["tool"]["uv"]["required-version"] != f"=={VERSIONS['uv']}":
        raise ValueError("uv version drift")
    for relative in (
        "uv.lock",
        "apps/desktop/package-lock.json",
        "apps/desktop/src-tauri/Cargo.lock",
    ):
        if not (ROOT / relative).is_file():
            raise ValueError(f"Missing committed lockfile: {relative}")
    package_lock = json.loads((DESKTOP / "package-lock.json").read_text())
    root = package_lock["packages"][""]
    for key in ("dependencies", "devDependencies", "engines"):
        if root.get(key, {}) != package.get(key, {}):
            raise ValueError(f"npm lockfile drift: {key}")


def added_python_files() -> list[str]:
    """Python files added since the merge base with origin/main (committed, staged or untracked).

    New files must pass the full configured lint; older files only the correctness rules, because
    their style debt is not cleaned up yet. Without an origin/main (shallow checkout), nothing
    is selected.
    """
    try:
        base = subprocess.check_output(
            ["git", "merge-base", "HEAD", "origin/main"],
            cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        ).strip()
        added = subprocess.check_output(
            ["git", "diff", "--name-only", "--diff-filter=A", base], cwd=ROOT, text=True
        ).split()
        added += subprocess.check_output(
            ["git", "ls-files", "--others", "--exclude-standard"], cwd=ROOT, text=True
        ).split()
    except (subprocess.SubprocessError, OSError):
        return []
    return sorted(
        {
            name for name in added
            if name.endswith(".py") and name.startswith(("packages/core/", "scripts/"))
            and (ROOT / name).is_file()
        }
    )


def install_hooks() -> None:
    """Opt in to the versioned git hooks (a pre-push static check)."""
    run(["git", "config", "core.hooksPath", "scripts/hooks"])
    print("Hooks instalados: scripts/hooks (pre-push roda `dev.py check --scope core`).")


def run(command: list[str], cwd: Path = ROOT) -> None:
    # No shell interpolation; executable lookup resolves .cmd shims on Windows.
    command = [
        executable(command[0]) if not Path(command[0]).is_absolute() else command[0],
        *command[1:],
    ]
    print(f"[{cwd.relative_to(ROOT) or '.'}] {' '.join(command)}", flush=True)
    step = {"command": command, "directory": str(cwd.relative_to(ROOT)), "status": "failed"}
    STEPS.append(step)
    subprocess.run(command, cwd=cwd, check=True)
    step["status"] = "passed"


def selected(scope: str, part: str) -> bool:
    return scope in {"all", part}


def setup(scope: str) -> None:
    contracts()
    if selected(scope, "core"):
        validate_versions(["uv"])
        if PYTHON.exists() and version("python") != VERSIONS["python"]:
            raise ValueError(
                "Existing .venv has another Python. "
                "Preserve/rename it before setup; nothing removed."
            )
        if (ROOT / ".venv").exists() and not PYTHON.exists():
            raise ValueError(
                "Existing .venv is broken. Preserve/rename it before setup; nothing removed."
            )
        run(["uv", "python", "install", VERSIONS["python"]])
        run(["uv", "sync", "--locked", "--all-extras", "--python", VERSIONS["python"]])
    if selected(scope, "frontend"):
        validate_versions(["node", "npm"])
        # Dependency lifecycle scripts are not needed for these packages.
        run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], DESKTOP)
    if selected(scope, "rust"):
        run(["rustup", "show", "active-toolchain"])
        validate_versions(["rustc"])
        run(["cargo", "fetch", "--locked"], RUST)


def check(scope: str, tests: bool) -> None:
    contracts()
    run(["git", "diff", "--check"])
    if selected(scope, "core"):
        validate_versions(["python", "uv"])
        run(["uv", "lock", "--check"])
        run([str(PYTHON), "-m", "compileall", "-q", "packages/core/src", "scripts"])
        # Style debt in older files is not cleaned up yet (E501, import order), so across the
        # whole core and its tests the gate enforces correctness (pyflakes F, bugbear B); the
        # full configured rules apply to scripts/ and to every Python file added since main.
        run(
            [
                str(PYTHON), "-m", "ruff", "check", "--select", "F,B",
                "packages/core/src", "packages/core/tests",
            ]
        )
        run([str(PYTHON), "-m", "ruff", "check", "scripts"])
        added = [name for name in added_python_files() if not name.startswith("scripts/")]
        if added:
            run([str(PYTHON), "-m", "ruff", "check", *added])
        else:
            print("Nenhum arquivo Python novo desde main para o lint completo.", flush=True)
        if tests:
            run([str(PYTHON), "-m", "unittest", "discover", "-s", "packages/core/tests", "-v"])
    if selected(scope, "frontend"):
        validate_versions(["node", "npm"])
        run(["npm", "run", "build"], DESKTOP)
        if tests:
            run(["npm", "test"], DESKTOP)
            run(["npm", "run", "test:e2e"], DESKTOP)
    if selected(scope, "rust"):
        validate_versions(["rustc"])
        run(["cargo", "check", "--locked", "--all-targets"], RUST)
        if tests:
            run(["cargo", "test", "--locked", "--all-targets"], RUST)
    print(
        "Tests requested for selected scopes (Rust: all targets; frontend: Node and browser)."
        if tests
        else "Tests NOT run (static mode).",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("doctor", "setup", "check", "hooks"))
    parser.add_argument("--scope", choices=("all", "core", "frontend", "rust"), default="all")
    parser.add_argument(
        "--tests", action="store_true", help="Opt into core, frontend/browser and all Rust tests"
    )
    args = parser.parse_args()
    if args.tests and args.command != "check":
        parser.error("--tests is only valid with check")
    started = time.monotonic()
    report = {
        "command": args.command,
        "scope": args.scope,
        "tests_requested": args.tests,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "failed",
        "steps": STEPS,
    }
    try:
        if args.command == "doctor":
            contracts()
            names = []
            if selected(args.scope, "core"):
                names += ["python", "uv"]
            if selected(args.scope, "frontend"):
                names += ["node", "npm"]
            if selected(args.scope, "rust"):
                names += ["rustc"]
            validate_versions(names)
        elif args.command == "hooks":
            install_hooks()
        elif args.command == "setup":
            setup(args.scope)
        else:
            check(args.scope, args.tests)
        report["status"] = "passed"
        return 0
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        report["duration_seconds"] = round(time.monotonic() - started, 2)
        # Doctor is read-only. Setup/check write only disposable diagnostic metadata.
        if args.command not in {"doctor", "hooks"}:
            directory = ROOT / ".artifacts"
            directory.mkdir(exist_ok=True)
            output = directory / f"{args.command}-{args.scope}.json"
            output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(f"Report: {output.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
