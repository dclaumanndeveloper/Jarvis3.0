import io
import json
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from jarvis_core.profile_export import ExportError, export_profile
from regression_helpers import OfflineCase

NOW = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
SECRET = "sk-segredo-do-cofre-NUNCA-NO-ZIP"


class ProfileExportCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.base = self.root / "dados"
        self.profile = self.base / "profiles" / "0123456789abcdef"
        self.out = self.root / "externo"
        self.out.mkdir()
        self.make(self.profile, {"personal": "Pessoal", "p_abc": "Casa"})

    def make(self, root, projects):
        root.mkdir(parents=True, exist_ok=True)
        (root / "projects.json").write_text(
            json.dumps({"active_id": next(iter(projects)), "projects": [{"id": k, "name": v} for k, v in projects.items()]}),
            encoding="utf-8",
        )
        for identifier in projects:
            workspace = root / "projects" / identifier
            (workspace / "notes").mkdir(parents=True, exist_ok=True)
            (workspace / "notes" / "n1.txt").write_text(f"nota de {identifier}", encoding="utf-8")
            (workspace / "agenda.json").write_text("{}", encoding="utf-8")
            (workspace / "ignorado.log").write_text("fora da lista fixa", encoding="utf-8")
            (workspace / "tokens.env").write_text(SECRET, encoding="utf-8")

    def export(self, **overrides):
        arguments = dict(profile_id="0123456789abcdef", profile_name="Ana Maria", forbidden=[self.base], now=NOW)
        arguments.update(overrides)
        return export_profile(self.profile, self.out, **arguments)


class ExportContentTests(ProfileExportCase):
    def test_one_backup_per_project_plus_a_manifest_and_nothing_secret(self):
        (self.base / "profiles.json").write_text("{}", encoding="utf-8")
        result = self.export()
        self.assertEqual((result["projects"], result["skipped"]), (2, 0))
        self.assertEqual(result["file"], "jarvis-perfil-ana-maria-20300102-030405.zip")
        path = self.out / result["file"]
        self.assertEqual(result["bytes"], path.stat().st_size)
        with zipfile.ZipFile(path) as archive:
            names = sorted(archive.namelist())
            self.assertEqual(names, ["profile.json", "projects/p_abc.zip", "projects/personal.zip"])
            manifest = json.loads(archive.read("profile.json"))
            self.assertEqual(
                (manifest["format"], manifest["version"], manifest["id"], manifest["name"]),
                ("jarvis3-profile-export", 1, "0123456789abcdef", "Ana Maria"),
            )
            self.assertEqual([p["name"] for p in manifest["projects"]], ["Pessoal", "Casa"])
            self.assertIn("sem criptografia", manifest["notice"])
            blob = b"".join(archive.read(name) for name in names)
            self.assertNotIn(SECRET.encode(), blob)
            with zipfile.ZipFile(io.BytesIO(archive.read("projects/personal.zip"))) as inner:
                inner_names = inner.namelist()
                self.assertIn("manifest.json", inner_names)
                self.assertIn("notes/n1.txt", inner_names)
                self.assertNotIn("ignorado.log", inner_names)
                self.assertNotIn("tokens.env", inner_names)
                self.assertEqual(inner.read("notes/n1.txt").decode(), "nota de personal")
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [result["file"]], "no partial left")

    def test_the_profile_is_only_read_never_changed(self):
        def snapshot():
            return {p.relative_to(self.base).as_posix(): p.read_bytes() for p in self.base.rglob("*") if p.is_file()}

        before = snapshot()
        self.export()
        self.assertEqual(snapshot(), before)

    def test_missing_workspaces_are_reported_and_all_missing_is_refused(self):
        (self.profile / "projects" / "p_abc" / "notes" / "n1.txt").unlink()
        import shutil

        shutil.rmtree(self.profile / "projects" / "p_abc")
        result = self.export()
        self.assertEqual((result["projects"], result["skipped"]), (1, 1))
        with zipfile.ZipFile(self.out / result["file"]) as archive:
            self.assertEqual(json.loads(archive.read("profile.json"))["skipped_projects"], ["p_abc"])
        shutil.rmtree(self.profile / "projects")
        with self.assertRaises(ExportError):
            self.export(now=datetime(2031, 1, 1, tzinfo=timezone.utc))


class ExportRefusalTests(ProfileExportCase):
    def test_destination_must_be_outside_every_data_folder(self):
        for inside in (self.base, self.profile, self.profile / "projects", self.base / "exports", self.base.parent):
            inside.mkdir(parents=True, exist_ok=True)
            with self.assertRaises(ExportError, msg=str(inside)):
                export_profile(self.profile, inside, profile_id="0123456789abcdef", profile_name="Ana", forbidden=[self.base], now=NOW)
        self.assertEqual(list(self.base.glob("*.zip")), [])

    def test_never_overwrites_and_needs_an_existing_absolute_folder(self):
        first = self.export()
        with self.assertRaises(ExportError):
            self.export()
        self.assertTrue((self.out / first["file"]).is_file())
        for folder in (Path("relativa"), self.out / "inexistente", self.out / first["file"]):
            with self.assertRaises(ExportError, msg=str(folder)):
                export_profile(self.profile, folder, profile_id="0123456789abcdef", profile_name="Ana", forbidden=[self.base], now=NOW)

    def test_invalid_profiles_projects_and_names_are_refused(self):
        for broken in ("não é json", "{}", '{"projects": []}', '{"projects": [{"id": "a b", "name": "X"}]}',
                       '{"projects": [{"id": "ok", "name": ""}]}', '{"projects": [{"id": "ok", "name": "X"}, {"id": "ok", "name": "Y"}]}'):
            (self.profile / "projects.json").write_text(broken, encoding="utf-8")
            with self.assertRaises(ExportError, msg=broken):
                self.export()
        for kwargs in ({"profile_name": ""}, {"profile_name": "x" * 81}, {"profile_id": "../etc"}, {"profile_id": "ABCDEF0123456789"}):
            self.make(self.profile, {"personal": "Pessoal"})
            with self.assertRaises(ExportError, msg=str(kwargs)):
                self.export(**kwargs)
        with self.assertRaises(ExportError):
            export_profile(self.root / "nao-existe", self.out, profile_id="main", profile_name="Principal", forbidden=[], now=NOW)

    def test_a_failure_midway_keeps_no_partial_file(self):
        with patch("jarvis_core.profile_export.LocalBackupService") as service:
            service.return_value.create.side_effect = OSError("disco cheio")
            with self.assertRaises(ExportError) as raised:
                self.export()
        self.assertNotIn("disco", str(raised.exception))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_symlinked_profile_or_projects_file_is_refused(self):
        link = self.root / "link"
        try:
            link.symlink_to(self.profile, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ExportError):
            export_profile(link, self.out, profile_id="0123456789abcdef", profile_name="Ana", forbidden=[self.base], now=NOW)
        (self.profile / "projects.json").rename(self.profile / "real.json")
        (self.profile / "projects.json").symlink_to(self.profile / "real.json")
        with self.assertRaises(ExportError):
            self.export()


class WorkerTests(ProfileExportCase):
    def run_worker(self, request):
        source = Path(__file__).resolve().parents[1] / "src"
        completed = subprocess.run(
            [sys.executable, "-I", "-m", "jarvis_core.profile_export"],
            input=json.dumps(request).encode(), capture_output=True, timeout=60,
            env={"PYTHONPATH": str(source), "PATH": ""},
        )
        return json.loads(completed.stdout)

    def request(self, **overrides):
        value = {"root": str(self.profile), "folder": str(self.out), "id": "0123456789abcdef", "name": "Ana", "forbidden": [str(self.base)]}
        value.update(overrides)
        return value

    def test_the_worker_exports_and_reports_only_safe_fields(self):
        output = self.run_worker(self.request())
        self.assertTrue(output["ok"])
        self.assertEqual(output["projects"], 2)
        self.assertNotIn(str(self.out), json.dumps(output))
        self.assertTrue((self.out / output["file"]).is_file())

    def test_the_worker_refuses_bad_requests_without_paths_or_traces(self):
        for request in (self.request(folder=str(self.base)), {"root": "x"}, self.request(forbidden="x")):
            output = self.run_worker(request)
            self.assertFalse(output["ok"])
            self.assertNotIn("Traceback", output["error"])
            self.assertNotIn(str(self.root), output["error"])
        self.assertEqual(list(self.out.iterdir()), [])
