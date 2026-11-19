"""Contracts that keep the repository navigable for people and agents.

They only read files and run the linter; nothing else executes.
"""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LINK = re.compile(r"\]\(([^)\s#]+)(#[^)]*)?\)")
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:")
MARKDOWN = [
    ROOT / "README.md",
    ROOT / "AGENTS.md",
    ROOT / "CLAUDE.md",
    *sorted((ROOT / "docs").glob("*.md")),
]


def links(path):
    text = path.read_text(encoding="utf-8")
    targets = (match.group(1) for match in LINK.finditer(text))
    return [target for target in targets if not SCHEME.match(target)]


class DocumentationContracts(unittest.TestCase):
    def test_every_guide_in_docs_is_listed_in_the_readme_index(self):
        listed = {
            Path(target).name for target in links(ROOT / "README.md") if target.startswith("docs/")
        }
        guides = (path.name for path in (ROOT / "docs").glob("*.md"))
        missing = sorted(name for name in guides if name not in listed)
        self.assertEqual(missing, [], f"Adicione ao índice do README: {missing}")

    def test_no_relative_markdown_link_is_broken(self):
        broken = [
            f"{path.relative_to(ROOT)} -> {target}"
            for path in MARKDOWN
            for target in links(path)
            if not (path.parent / target).exists()
        ]
        self.assertEqual(broken, [], "Links relativos quebrados")

    def test_the_agent_contract_points_to_its_references(self):
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        for reference in (
            "docs/DEVELOPMENT.md",
            "docs/ARCHITECTURE.md",
            "docs/CAPABILITY_PARITY.md",
            "docs/NEW_CAPABILITY.md",
        ):
            self.assertIn(reference, agents)
        self.assertIn("@AGENTS.md", (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_the_new_capability_guide_names_real_files(self):
        guide = (ROOT / "docs" / "NEW_CAPABILITY.md").read_text(encoding="utf-8")
        for name in (
            "packages/core/src/jarvis_core/server.py",
            "packages/core/src/jarvis_core/local_api.py",
            "apps/desktop/src-tauri/src/geo.rs",
            "apps/desktop/src-tauri/src/identity.rs",
            "packages/core/tests/test_identity_api.py",
            "apps/desktop/tests/e2e",
        ):
            self.assertTrue((ROOT / name).exists(), f"{name} não existe mais; atualize o roteiro")
            self.assertIn(name.split("/")[-1], guide, f"o roteiro não cita {name.split('/')[-1]}")


class DevelopmentEntrypointContracts(unittest.TestCase):
    def test_the_pre_push_hook_is_versioned_executable_and_runs_the_static_check(self):
        hook = ROOT / "scripts" / "hooks" / "pre-push"
        text = hook.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/bin/sh"))
        self.assertIn("scripts/dev.py check --scope core", text)
        self.assertNotIn("--tests", text, "the hook must stay fast and never run the suites")
        try:
            listing = subprocess.check_output(
                ["git", "ls-files", "-s", str(hook)], cwd=ROOT, text=True
            ).split()
            mode = listing[0]
        except (subprocess.SubprocessError, OSError, IndexError):
            self.skipTest("not a git checkout")
        self.assertEqual(mode, "100755", "git must track the hook as executable")

    def test_the_core_check_enforces_correctness_lint_over_src_and_tests(self):
        source = (ROOT / "scripts" / "dev.py").read_text(encoding="utf-8")
        self.assertIn('"F,B"', source)
        self.assertIn("packages/core/tests", source)
        self.assertIn("added_python_files", source)

    def test_core_passes_the_correctness_rules_that_the_gate_enforces(self):
        folder = "Scripts/python.exe" if (ROOT / ".venv" / "Scripts").exists() else "bin/python"
        python = ROOT / ".venv" / folder
        if not python.exists():
            self.skipTest("no project virtualenv")
        done = subprocess.run(
            [
                str(python), "-m", "ruff", "check", "--select", "F,B",
                "--output-format", "concise", "packages/core/src", "packages/core/tests",
            ],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stdout[-1500:] + done.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
