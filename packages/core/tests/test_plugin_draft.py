import ast
import hashlib

from jarvis_core import plugin_draft
from jarvis_core.plugins import PluginError, parse_manifest, validate_manifest
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_plugins import PluginCase

MANIFEST = {
    "name": "Clima", "version": "0.1", "description": "Consulta o clima.", "author": "Eu", "permissions": ["network"],
    "commands": [{
        "name": "clima", "description": "Clima de uma cidade.",
        "parameters": [
            {"name": "cidade", "type": "str", "required": True, "description": "Nome"},
            {"name": "dias", "type": "int", "required": False, "description": "Dias"},
        ],
    }],
}


def command(name="clima", parameters=()):
    return {"name": name, "description": "d", "parameters": list(parameters)}


class RenderTests(PluginCase):
    def test_the_draft_is_a_valid_module_with_exactly_the_reviewed_manifest_and_stub_functions(self):
        source = plugin_draft.render("clima", MANIFEST)
        self.assertEqual(parse_manifest(source), validate_manifest(MANIFEST))
        self.assertEqual(parse_manifest(source)["commands"][0]["name"], "clima")
        tree = ast.parse(source)
        function = [node for node in tree.body if isinstance(node, ast.FunctionDef)][0]
        self.assertEqual((function.name, [a.arg for a in function.args.args], len(function.args.defaults)), ("clima", ["cidade", "dias"], 1))
        self.assertIn("NotImplementedError", source)
        self.assertIn("NÃO foi aprovado nem executado", source)
        self.assertEqual(source, plugin_draft.render("clima", MANIFEST), "rendering is deterministic")

    def test_hostile_text_stays_data_and_never_becomes_code(self):
        nasty = {**MANIFEST, "description": 'x"""\nimport os; os.system("calc")\n#', "name": "N'\\"}
        source = plugin_draft.render("clima", nasty)
        tree = ast.parse(source)
        self.assertEqual([type(node).__name__ for node in tree.body], ["Assign", "FunctionDef"])
        self.assertEqual(parse_manifest(source)["description"], nasty["description"].strip())
        self.assertNotIn("\nimport os", source)

    def test_python_keywords_and_bad_names_are_refused(self):
        for bad in ({"commands": [command("class")]}, {"commands": [command("a", [{"name": "if", "type": "str"}])]},
                    {"commands": [command("a", [{"name": "x", "type": "str"}, {"name": "x", "type": "int"}])]},
                    {"commands": []}, {"commands": [command(f"c{i}") for i in range(6)]}, {"commands": [command("A")]},
                    {"permissions": ["root"]}, {"extra": 1}):
            with self.assertRaises(PluginError, msg=str(bad)[:60]):
                plugin_draft.render("clima", {**MANIFEST, **bad})
        for name in ("Clima", "../x", "a b", "", None, "x" * 41, "1a"):
            with self.assertRaises(PluginError, msg=str(name)):
                plugin_draft.render(name, MANIFEST)

    def test_the_size_limit_and_the_post_checks_hold(self):
        with self.assertRaises(PluginError):
            plugin_draft.check("x" * 70_000, MANIFEST)
        with self.assertRaises(PluginError):
            plugin_draft.check("def (:", MANIFEST)
        good = plugin_draft.render("clima", MANIFEST)
        with self.assertRaises(PluginError):
            plugin_draft.check(good.replace("def clima", "def outra"), parse_manifest(good))
        other = dict(parse_manifest(good), version="9")
        with self.assertRaises(PluginError):
            plugin_draft.check(good, other)


class DraftFlowTests(PluginCase):
    def review(self, file="clima", manifest=MANIFEST):
        return self.catalog.prepare("draft", {"file": file, "manifest": manifest})

    def confirm(self, review):
        return self.catalog(proposal("plugins", "draft", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))

    def test_review_shows_the_whole_source_and_creates_nothing(self):
        review = self.review()
        preview = review["preview"]
        self.assertEqual((preview["kind"], preview["name"]), ("draft", "clima"))
        self.assertEqual(hashlib.sha256(preview["source"].encode()).hexdigest(), preview["sha256"])
        self.assertTrue(preview["target"].endswith("clima.py"))
        self.assertIn("não é carregada, aprovada nem executada", preview["effect"])
        self.assertFalse(self.catalog.drafts_folder.exists(), "a review creates nothing")
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.catalog.action(keys), "draft")
        self.assertIn("clima.py", self.catalog.summary(keys))

    def test_confirming_creates_the_file_once_and_never_loads_or_approves_it(self):
        review = self.review()
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertTrue(receipt.evidence["state_verified"])
        written = (self.catalog.drafts_folder / "clima.py").read_bytes()
        self.assertEqual(hashlib.sha256(written).hexdigest(), review["preview"]["sha256"])
        status = self.catalog.status()
        self.assertEqual(status["drafts"], [{"id": "clima", "size": len(written)}])
        self.assertEqual(status["plugins"], [], "a draft is not in the plugin catalog")
        self.assertEqual(self.confirm(review).state, EffectState.FAILED, "one use")

    def test_an_existing_draft_or_plugin_is_never_overwritten(self):
        self.assertEqual(self.confirm(self.review()).state, EffectState.CONFIRMED)
        before = (self.catalog.drafts_folder / "clima.py").read_bytes()
        with self.assertRaises(PluginError):
            self.review()
        self.write("outro")
        with self.assertRaises(PluginError):
            self.review("outro")
        review = self.review("novo")
        (self.catalog.drafts_folder / "novo.py").write_text("# alguém criou antes\n", encoding="utf-8")
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual((self.catalog.drafts_folder / "novo.py").read_text(encoding="utf-8"), "# alguém criou antes\n")
        self.assertEqual((self.catalog.drafts_folder / "clima.py").read_bytes(), before)

    def test_a_symlinked_folder_and_the_draft_limit_are_refused(self):
        import os

        outside = self.root / "fora"
        outside.mkdir()
        try:
            os.symlink(outside, self.catalog.drafts_folder, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        receipt = self.confirm(self.review())
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(list(outside.iterdir()), [], "nothing is written through the link")

    def test_the_draft_limit_blocks_new_reviews(self):
        folder = self.catalog.drafts_folder
        folder.mkdir()
        for index in range(50):
            (folder / f"d{index}.py").write_text("x", encoding="utf-8")
        with self.assertRaises(PluginError):
            self.review("novo")

    def test_bad_input_is_refused_at_review_and_a_discarded_review_does_nothing(self):
        for payload in ({"file": "clima"}, {"file": "clima", "manifest": "x"}, {"manifest": MANIFEST}, {"file": "Clima", "manifest": MANIFEST}):
            with self.assertRaises(PluginError, msg=str(payload)[:50]):
                self.catalog.prepare("draft", payload)
        review = self.review()
        self.catalog.discard()
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        self.assertFalse(self.catalog.drafts_folder.exists())
