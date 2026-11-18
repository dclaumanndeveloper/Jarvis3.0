import json
import os
from pathlib import Path
from unittest.mock import patch

from jarvis_core import plugins
from jarvis_core.plugins import PluginCatalog, PluginError, parse_manifest
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal

GOOD = '''PLUGIN = {
    "name": "Clima",
    "version": "1.0",
    "description": "Consulta o clima.",
    "author": "Eu",
    "permissions": ["network"],
    "commands": [
        {"name": "clima", "description": "Clima de uma cidade.",
         "parameters": [{"name": "cidade", "type": "str", "required": True, "description": "Nome"}]},
    ],
}


def clima(cidade):
    return "sol em " + cidade
'''


def manifest(**overrides):
    value = {"name": "X", "commands": [{"name": "a", "description": "d"}]}
    value.update(overrides)
    return "PLUGIN = " + repr(value) + "\n"


class PluginCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.data = self.root / "dados"
        self.data.mkdir()
        self.folder = self.data / "plugins"
        self.folder.mkdir()
        self.ticks = [0.0]
        self.catalog = PluginCatalog(self.data, clock=lambda: self.ticks[0])

    def write(self, name, source=GOOD):
        path = self.folder / (name + ".py")
        path.write_text(source, encoding="utf-8")
        return path

    def item(self, name):
        return next(p for p in self.catalog.status()["plugins"] if p["id"] == name)

    def review(self, action, name):
        return self.catalog.prepare(action, {"name": name})

    def confirm(self, review, action):
        return self.catalog(
            proposal("plugins", action, {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )

    def approve(self, name="clima"):
        receipt = self.confirm(self.review("approve", name), "approve")
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        return receipt


class ManifestTests(PluginCase):
    def test_a_valid_manifest_is_normalized(self):
        result = parse_manifest(GOOD)
        self.assertEqual(result["permissions"], ["network"])
        self.assertEqual(result["commands"][0]["parameters"][0], {"name": "cidade", "type": "str", "required": True, "description": "Nome"})

    def test_it_never_executes_the_file(self):
        marker = self.root / "executou"
        evil = f"open({str(marker)!r}, 'w').write('x')\nimport os\nos.system('echo oi')\n" + GOOD
        self.write("evil", evil)
        status = self.catalog.status()
        self.assertEqual(self.item("evil")["state"], "new")
        self.assertFalse(marker.exists(), "status must not run plugin code")
        self.review("approve", "evil")
        self.assertFalse(marker.exists(), "reviewing must not run plugin code")

    def test_code_instead_of_a_literal_is_refused(self):
        for source in (
            "import os\nPLUGIN = os.environ\n",
            "PLUGIN = dict(name='x', commands=[])\n",
            "PLUGIN = {'name': __import__('os').getcwd(), 'commands': []}\n",
            "X = {'commands': []}\nPLUGIN = X\n",
            "PLUGIN = {'name': 'a' + 'b', 'commands': []}\n",
        ):
            with self.assertRaises(PluginError, msg=source):
                parse_manifest(source)

    def test_structural_problems_are_refused(self):
        for source in (
            "def broken(:\n", "x = 1\n", GOOD + GOOD, "PLUGIN, OTHER = {}, {}\n", "PLUGIN = []\n",
            manifest(extra=1), manifest(permissions=["root"]), manifest(permissions=["network", "network"]),
            manifest(permissions="network"), manifest(commands="x"),
            manifest(commands=[{"name": "Bad-Name"}]), manifest(commands=[{"name": "a"}, {"name": "a"}]),
            manifest(commands=[{"name": "a", "extra": 1}]),
            manifest(commands=[{"name": "a", "parameters": [{"name": "p", "type": "list"}]}]),
            manifest(commands=[{"name": "a", "parameters": [{"name": "p", "type": "str", "required": "sim"}]}]),
            manifest(commands=[{"name": "a", "parameters": [{"name": "p", "type": "str"}, {"name": "p", "type": "int"}]}]),
            manifest(commands=[{"name": f"c{i}"} for i in range(21)]),
            manifest(commands=[{"name": "a", "parameters": [{"name": f"p{i}", "type": "str"} for i in range(9)]}]),
            manifest(name="x" * 81), manifest(description="y" * 301), manifest(name="a\x00b"),
            "PLUGIN = " + "[" * 5000 + "]" * 5000 + "\n",
        ):
            with self.assertRaises(PluginError, msg=source[:60]):
                parse_manifest(source)

    def test_a_plugin_without_commands_is_valid_metadata_only(self):
        self.assertEqual(parse_manifest("PLUGIN = {'commands': []}\n")["commands"], [])


class CatalogTests(PluginCase):
    def test_states_new_approved_changed_invalid_and_missing(self):
        self.write("clima")
        self.write("quebrado", "def x(:\n")
        self.assertEqual(self.item("clima")["state"], "new")
        self.assertEqual(self.item("quebrado")["state"], "invalid")
        self.assertTrue(self.item("quebrado")["reason"])
        self.approve()
        self.assertEqual(self.item("clima")["state"], "approved")
        self.write("clima", GOOD + "\n# edit\n")
        self.assertEqual(self.item("clima")["state"], "changed")
        (self.folder / "clima.py").unlink()
        self.assertEqual(self.item("clima")["state"], "missing")

    def test_odd_files_are_listed_as_invalid_or_ignored_never_read_blindly(self):
        self.write("grande", GOOD + "#" + "x" * 70_000)
        (self.folder / "binario.py").write_bytes(b"\xff\xfe\x00")
        (self.folder / "latin.py").write_bytes("# café\n".encode("latin-1"))
        (self.folder / "README.md").write_text("x", encoding="utf-8")
        (self.folder / "Maiuscula.py").write_text(GOOD, encoding="utf-8")
        (self.folder / "pasta.py").mkdir()
        status = self.catalog.status()
        for name in ("grande", "binario", "latin"):
            self.assertEqual(self.item(name)["state"], "invalid", name)
        self.assertEqual({p["id"] for p in status["plugins"]}, {"grande", "binario", "latin", "pasta"})
        self.assertEqual(self.item("pasta")["state"], "invalid")
        self.assertEqual(status["ignored_files"], 2)

    def test_symlinks_are_not_followed(self):
        target = self.root / "fora.py"
        target.write_text(GOOD, encoding="utf-8")
        try:
            (self.folder / "link.py").symlink_to(target)
        except OSError:
            self.skipTest("links simbólicos indisponíveis")
        self.assertEqual(self.item("link")["state"], "invalid")
        with self.assertRaises(PluginError):
            self.review("approve", "link")

    def test_a_missing_folder_is_just_empty_and_nothing_is_created(self):
        fresh = PluginCatalog(self.root / "outra")
        self.assertEqual(fresh.status()["plugins"], [])
        self.assertFalse((self.root / "outra").exists())


class ApprovalTests(PluginCase):
    def test_review_shows_the_whole_source_the_hash_and_the_permissions(self):
        self.write("clima")
        review = self.review("approve", "clima")
        preview = review["preview"]
        self.assertEqual(preview["source"], GOOD)
        self.assertEqual(len(preview["sha256"]), 64)
        self.assertEqual(preview["permission_labels"], {"network": "usar a rede"})
        self.assertIn("ESTE arquivo exato", preview["effect"])
        self.assertIn("não há sandbox", preview["effect"])
        self.assertFalse(preview["replaces"])
        self.assertFalse((self.data / "plugin_approvals.json").exists(), "a review changes nothing")
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.catalog.action(keys), "approve")
        self.assertIn("aprovar o plugin clima", self.catalog.summary(keys))

    def test_single_confirmation_writes_a_verified_strict_file(self):
        self.write("clima")
        review = self.review("approve", "clima")
        receipt = self.confirm(review, "approve")
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertTrue(receipt.evidence["state_verified"])
        saved = json.loads((self.data / "plugin_approvals.json").read_text(encoding="utf-8"))
        self.assertEqual(set(saved), {"version", "approved"})
        self.assertEqual(saved["approved"][0]["sha256"], self.item("clima")["sha256"])
        self.assertEqual(saved["approved"][0]["permissions"], ["network"])
        self.assertEqual(self.confirm(review, "approve").state, EffectState.FAILED)

    def test_a_file_changed_after_review_is_not_approved(self):
        self.write("clima")
        review = self.review("approve", "clima")
        self.write("clima", GOOD + "\nimport os\n")
        receipt = self.confirm(review, "approve")
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertFalse((self.data / "plugin_approvals.json").exists())

    def test_reapproving_a_changed_file_replaces_the_hash(self):
        self.write("clima")
        self.approve()
        old = self.item("clima")["sha256"]
        self.write("clima", GOOD + "\n# nova versão\n")
        review = self.review("approve", "clima")
        self.assertTrue(review["preview"]["replaces"])
        self.assertEqual(self.confirm(review, "approve").state, EffectState.CONFIRMED)
        self.assertNotEqual(self.item("clima")["sha256"], old)
        self.assertEqual(self.item("clima")["state"], "approved")

    def test_revoking_removes_only_the_approval(self):
        self.write("clima")
        self.approve()
        review = self.review("revoke", "clima")
        self.assertEqual(self.confirm(review, "revoke").state, EffectState.CONFIRMED)
        self.assertEqual(self.item("clima")["state"], "new")
        self.assertTrue((self.folder / "clima.py").exists())
        with self.assertRaises(PluginError):
            self.review("revoke", "clima")

    def test_invalid_or_unknown_plugins_cannot_be_approved(self):
        self.write("quebrado", "def x(:\n")
        for name in ("quebrado", "nao_existe", "Maiusc", "../x", 5, None):
            with self.assertRaises(PluginError, msg=str(name)):
                self.review("approve", name)
        with self.assertRaises(PluginError):
            self.catalog.prepare("run", {"name": "clima"})

    def test_approval_limit_and_review_limit(self):
        for index in range(51):
            self.write(f"p{index:02d}", manifest())
        for index in range(50):
            self.approve(f"p{index:02d}")
        with self.assertRaises(PluginError):
            self.review("approve", "p50")
        for _ in range(3):
            self.review("revoke", "p00")
        with self.assertRaises(PluginError):
            self.review("revoke", "p00")

    def test_a_corrupt_approvals_file_denies_everything_and_is_never_overwritten(self):
        self.write("clima")
        self.approve()
        path = self.data / "plugin_approvals.json"
        for broken in ("não é json", json.dumps({"version": 2, "approved": []}), json.dumps({"version": 1}),
                       json.dumps({"version": 1, "approved": [{"name": "clima"}]}), "x" * 40_000):
            path.write_text(broken, encoding="utf-8")
            status = self.catalog.status()
            self.assertFalse(status["approvals_ok"])
            self.assertEqual(self.item("clima")["state"], "new", "nothing stays approved")
            with self.assertRaises(PluginError):
                self.review("approve", "clima")
            self.assertEqual(path.read_text(encoding="utf-8"), broken)

    def test_a_failed_write_is_uncertain_and_reviews_expire_or_reset(self):
        self.write("clima")
        review = self.review("approve", "clima")
        with patch("jarvis_core.plugins.os.replace", side_effect=OSError("disco cheio")):
            receipt = self.confirm(review, "approve")
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertEqual(self.confirm(review, "approve").state, EffectState.FAILED, "never retried")
        review = self.review("approve", "clima")
        self.ticks[0] = 10_000
        self.assertEqual(self.confirm(review, "approve").state, EffectState.FAILED)
        review = self.review("approve", "clima")
        self.catalog.reset()
        self.assertEqual(self.confirm(review, "approve").state, EffectState.FAILED)
        self.assertFalse((self.data / "plugin_approvals.json").exists() and self.item("clima")["state"] == "approved")

    def test_action_and_kind_must_match(self):
        self.write("clima")
        review = self.review("approve", "clima")
        receipt = self.catalog(proposal("plugins", "revoke", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.item("clima")["state"], "new")

    def test_approvals_live_outside_the_project_data(self):
        self.assertEqual(self.catalog._approvals_path.parent, self.data)
        self.assertNotIn("projects", self.catalog._approvals_path.parts)
