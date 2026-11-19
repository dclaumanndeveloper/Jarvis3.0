import copy
import json

from jarvis_core import identity as ident
from jarvis_core.identity import DEFAULT, IdentityError, IdentityStore
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal


def changed(**overrides):
    value = copy.deepcopy(DEFAULT)
    value.update(overrides)
    return value


class ValidateTests(OfflineCase):
    def test_the_default_is_valid_and_normalized(self):
        self.assertEqual(ident.validate(DEFAULT), DEFAULT)
        spaced = changed(name="  Ana  ", about="  sobre mim  ")
        result = ident.validate(spaced)
        self.assertEqual((result["name"], result["about"]), ("Ana", "sobre mim"))

    def test_exact_keys_types_and_ranges_are_enforced(self):
        bad = [
            {**DEFAULT, "extra": 1}, {k: v for k, v in DEFAULT.items() if k != "tone"}, changed(version=2), changed(version=True),
            changed(name=""), changed(name="x" * 41), changed(name="a\x00b"), changed(name=5), changed(tone="alegre"),
            changed(traits={**DEFAULT["traits"], "curioso": 101}), changed(traits={**DEFAULT["traits"], "curioso": -1}),
            changed(traits={**DEFAULT["traits"], "curioso": True}), changed(traits={**DEFAULT["traits"], "curioso": 50.5}),
            changed(traits={k: v for k, v in DEFAULT["traits"].items() if k != "crítico"}),
            changed(traits={**DEFAULT["traits"], "novo": 1}), changed(values=["a"] * 7), changed(values=["a", "A"]),
            changed(values=[""]), changed(values=["x" * 101]), changed(values="texto"), changed(limits=[1]),
            changed(about="x" * 401), changed(about="a\x00"), changed(about=3), "texto", None, [],
        ]
        for value in bad:
            with self.assertRaises(IdentityError, msg=str(value)[:80]):
                ident.validate(value)

    def test_the_style_preface_is_bounded_and_says_it_grants_nothing(self):
        text = ident.preface(ident.validate(DEFAULT))
        self.assertIn("Nome do assistente: Jarvis", text)
        self.assertIn("não concede permissões nem autoriza ações", text)
        long = changed(values=["v" * 100] * 6, limits=["l" * 99 + str(i) for i in range(6)], about="a" * 400)
        with self.assertRaises(IdentityError):
            ident.validate(long)


class StoreTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.data = self.root / "dados"
        self.data.mkdir()
        self.ticks = [0.0]
        self.store = IdentityStore(self.data, clock=lambda: self.ticks[0])

    def review(self, **overrides):
        return self.store.prepare("save", {"identity": changed(**overrides)})

    def confirm(self, review):
        return self.store(proposal("identity", "save", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))

    def test_without_a_file_the_default_is_shown_and_nothing_is_created(self):
        status = self.store.status()
        self.assertEqual((status["identity"], status["saved"], status["problem"]), (DEFAULT, False, ""))
        self.assertIn("não são sentimentos nem consciência", status["statement"])
        self.assertFalse((self.data / "identity.json").exists())

    def test_review_shows_what_changes_and_writes_nothing(self):
        review = self.review(name="Ana", tone="direto")
        fields = {item["field"]: item for item in review["preview"]["changes"]}
        self.assertEqual(set(fields), {"name", "tone"})
        self.assertEqual((fields["name"]["before"], fields["name"]["after"]), ("Jarvis", "Ana"))
        self.assertIn("Ana", review["preview"]["preface"])
        self.assertIn("nenhuma permissão muda", review["preview"]["effect"])
        self.assertFalse((self.data / "identity.json").exists())
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.store.action(keys), "save")
        self.assertIn("Ana", self.store.summary(keys))

    def test_confirming_saves_once_and_a_second_review_sees_the_new_base(self):
        review = self.review(name="Ana")
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertTrue(receipt.evidence["state_verified"])
        self.assertEqual(json.loads((self.data / "identity.json").read_text(encoding="utf-8"))["name"], "Ana")
        self.assertEqual(self.store.status()["identity"]["name"], "Ana")
        self.assertEqual(self.confirm(review).state, EffectState.FAILED, "one use")
        with self.assertRaises(IdentityError):
            self.review(name="Ana")  # nothing changed relative to what is saved
        self.assertEqual(self.confirm(self.review(name="Ana", tone="formal")).state, EffectState.CONFIRMED)

    def test_the_file_changing_after_the_review_writes_nothing(self):
        review = self.review(name="Ana")
        (self.data / "identity.json").write_text(json.dumps(changed(name="Outra")), encoding="utf-8")
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual(json.loads((self.data / "identity.json").read_text(encoding="utf-8"))["name"], "Outra")

    def test_an_invalid_or_oversized_or_linked_file_is_never_overwritten(self):
        path = self.data / "identity.json"
        for content in ("não é json", json.dumps({"version": 1}), "x" * 20_000):
            path.write_text(content, encoding="utf-8")
            status = self.store.status()
            self.assertEqual((status["identity"], status["saved"]), (DEFAULT, False))
            self.assertIn("padrão", status["problem"])
            with self.assertRaises(IdentityError):
                self.review(name="Ana")
            self.assertEqual(path.read_text(encoding="utf-8"), content)
        path.unlink()
        import os

        target = self.root / "outro.json"
        target.write_text("{}", encoding="utf-8")
        try:
            os.symlink(target, path)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertIn("link simbólico", self.store.status()["problem"])
        with self.assertRaises(IdentityError):
            self.review(name="Ana")

    def test_expiry_discard_limit_and_bad_input(self):
        review = self.review(name="Ana")
        self.ticks[0] = 301
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        review = self.review(name="Beto")
        self.store.discard()
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        for _ in range(3):
            self.review(name="Cris")
        with self.assertRaises(IdentityError):
            self.review(name="Cris")
        for payload in ({}, {"identity": "x"}, {"identity": {**DEFAULT, "tone": "x"}}):
            with self.assertRaises(IdentityError):
                IdentityStore(self.data).prepare("save", payload)
        with self.assertRaises(IdentityError):
            self.store.prepare("outra", {})
        self.assertFalse((self.data / "identity.json").exists())
