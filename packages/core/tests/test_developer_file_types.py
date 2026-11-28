from jarvis_core import developer_edit as edit
from jarvis_core.receipts import EffectState
from test_developer_edit import EditCase


class FileTypeEditTests(EditCase):
    def test_allowed_code_and_config_types_edit_and_apply(self):
        samples = {
            "src/widget.ts": ("export const v = 1;\n", "export const v = 2;\n"),
            "src/View.tsx": (
                "export const A = () => <div />;\n",
                "export const A = () => <p />;\n",
            ),
            "scripts/build.js": ("console.log(1);\n", "console.log(2);\n"),
            "config.json": ('{"v": 1}\n', '{"v": 2}\n'),
            "deploy.yaml": ("replicas: 1\n", "replicas: 2\n"),
            "src/lib.rs": ("pub fn n() -> u8 { 1 }\n", "pub fn n() -> u8 { 2 }\n"),
            "styles.css": ("body { margin: 0; }\n", "body { margin: 8px; }\n"),
            "index.html": ("<h1>v1</h1>\n", "<h1>v2</h1>\n"),
            "schema.sql": ("SELECT 1;\n", "SELECT 2;\n"),
            "run.sh": ("#!/bin/sh\necho 1\n", "#!/bin/sh\necho 2\n"),
            "Dockerfile": ("FROM python:3.14\n", "FROM python:3.14-slim\n"),
            "Makefile": ("all:\n\techo 1\n", "all:\n\techo 2\n"),
            ".gitignore": ("*.pyc\n", "*.pyc\n.venv/\n"),
            "README": ("v1\n", "v2\n"),
            "Cargo.TOML": ('version = "0.1.0"\n', 'version = "0.2.0"\n'),
        }
        for rel, (before, after) in samples.items():
            target = self.copy / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(before, encoding="utf-8")
            self.answer = {"files": [{"path": rel, "content": after}]}
            _, receipt = self.generate(paths=(rel,), instruction=f"atualizar {rel}")
            self.assertEqual(receipt.state, EffectState.CONFIRMED, msg=rel)
            review = self.mode.prepare("apply_edit", {"edit_id": self.proposal_id()})
            self.assertEqual(review["preview"]["files"][0]["path"], rel)
            written = self.run_step("apply_edit", review)
            self.assertEqual(written.state, EffectState.CONFIRMED, msg=rel)
            self.assertEqual(target.read_text(encoding="utf-8"), after)
            self.assertFalse((self.repo / rel).exists(), msg=f"{rel} leaked to repo")

    def test_crlf_preserved_for_typescript_and_json(self):
        cases = (
            (
                "win.ts",
                b"const a = 1;\r\nconst b = 2;\r\n",
                "const a = 1;\nconst b = 3;\n",
                b"const a = 1;\r\nconst b = 3;\r\n",
            ),
            (
                "win.json",
                b'{\r\n  "a": 1\r\n}\r\n',
                '{\n  "a": 2\n}\n',
                b'{\r\n  "a": 2\r\n}\r\n',
            ),
        )
        for rel, before, model_out, expected in cases:
            (self.copy / rel).write_bytes(before)
            self.answer = {"files": [{"path": rel, "content": model_out}]}
            _, receipt = self.generate(paths=(rel,))
            self.assertEqual(receipt.state, EffectState.CONFIRMED)
            review = self.mode.prepare("apply_edit", {"edit_id": self.proposal_id()})
            self.assertEqual(self.run_step("apply_edit", review).state, EffectState.CONFIRMED)
            self.assertEqual((self.copy / rel).read_bytes(), expected)

    def test_secret_files_and_sensitive_dirs_are_refused_before_send(self):
        secret_paths = (
            ".env",
            ".env.local",
            ".env.py",
            ".env.json",
            "sub/.env.prod",
            "credentials.json",
            "credentials.yaml",
            "credentials.toml",
            "credentials.txt",
            "id_rsa",
            "id_ed25519",
            "id_ecdsa",
            "cert.pem",
            "private.key",
            "store.p12",
            "vault.kdbx",
            "keystore.jks",
            ".npmrc",
            ".netrc",
            ".pypirc",
            ".ssh/config",
            ".aws/config",
            ".kube/config",
            ".git/config",
        )
        for rel in secret_paths:
            path = self.copy / rel
            if not rel.startswith(".git/"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("SECRET=1\n", encoding="utf-8")
            with self.assertRaises(edit.EditError, msg=rel):
                edit.clean_path(rel)
            with self.assertRaises(ValueError, msg=rel):
                self.edit_review((rel,))
        self.assertEqual(self.sent, [])

    def test_unsupported_control_binary_size_and_symlinks_are_refused(self):
        for bad in ("app.exe", "blob.bin", "photo.png", "bad\nname.py", "nested/file.dll"):
            with self.assertRaises(edit.EditError, msg=bad):
                edit.clean_path(bad)
        (self.copy / "app.exe").write_text("x", encoding="utf-8")
        (self.copy / "bad_utf8.json").write_bytes(b"\xff\xfe{}")
        (self.copy / "nullbyte.ts").write_bytes(b"export const x = 1;\x00\n")
        (self.copy / "huge.json").write_text(
            '{"x":"' + ("a" * 20_000) + '"}', encoding="utf-8"
        )
        for idx in range(3):
            (self.copy / f"chunk{idx}.yaml").write_text(
                "k: " + ("v" * 19_000), encoding="utf-8"
            )
        for rel in ("app.exe", "bad_utf8.json", "nullbyte.ts", "huge.json"):
            with self.assertRaises(ValueError, msg=rel):
                self.edit_review((rel,))
        with self.assertRaises(ValueError):
            self.edit_review(("chunk0.yaml", "chunk1.yaml", "chunk2.yaml"))

        outside = self.root / "outside.ts"
        outside.write_text("export const secret = 1;\n", encoding="utf-8")
        link = self.copy / "linked.ts"
        try:
            link.symlink_to(outside)
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(ValueError):
                self.edit_review(("linked.ts",))
        self.assertEqual(self.sent, [])
