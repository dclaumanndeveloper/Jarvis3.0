import json
import os
import random
import zipfile

from jarvis_core import owner_voice as ov
from jarvis_core.backups import LocalBackupService
from jarvis_core.owner_voice import DIMENSION, OwnerVoice, OwnerVoiceError
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal


def vector(seed):
    rng = random.Random(seed)
    return [rng.uniform(-1, 1) for _ in range(DIMENSION)]


def near(base, seed, noise=0.15):
    rng = random.Random(seed)
    return [item + rng.uniform(-noise, noise) for item in base]


OWNER = vector(1)
SAMPLES = [near(OWNER, 10), near(OWNER, 11), near(OWNER, 12)]


class ValidateTests(OfflineCase):
    def test_a_valid_embedding_is_accepted_and_copied(self):
        value = [1] * DIMENSION
        result = ov.validate_embedding(value)
        self.assertEqual(result, [1.0] * DIMENSION)
        self.assertIsNot(result, value)

    def test_exact_length_types_and_values_are_enforced(self):
        bad = [
            None,
            "texto",
            [],
            {},
            vector(1)[:-1],
            vector(1) + [0.5],
            [0] * DIMENSION,
            [True] + [0.5] * (DIMENSION - 1),
            ["a"] + [0.5] * (DIMENSION - 1),
            [float("nan")] + [0.5] * (DIMENSION - 1),
            [float("inf")] + [0.5] * (DIMENSION - 1),
            [1001.0] + [0.5] * (DIMENSION - 1),
        ]
        for value in bad:
            with self.assertRaises(OwnerVoiceError, msg=str(value)[:60]):
                ov.validate_embedding(value)

    def test_similarity_of_equal_and_opposite_vectors(self):
        self.assertAlmostEqual(ov.similarity(OWNER, OWNER), 1.0)
        self.assertAlmostEqual(ov.similarity(OWNER, [-x for x in OWNER]), -1.0)
        self.assertEqual(ov.similarity([0.0, 0.0], [1.0, 1.0]), 0.0)


class StoreTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.data = self.root / "dados"
        self.data.mkdir()
        self.ticks = [0.0]
        self.store = OwnerVoice(self.data, clock=lambda: self.ticks[0])

    def keys(self, review):
        return {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}

    def enroll(self, **overrides):
        payload = {"consent": True, "embeddings": SAMPLES, **overrides}
        return self.store.prepare("enroll", payload)

    def confirm(self, review, action="enroll"):
        return self.store(proposal("owner_voice", action, self.keys(review)))

    def enrolled(self):
        receipt = self.confirm(self.enroll())
        self.assertEqual(receipt.state, EffectState.CONFIRMED)

    def test_nothing_exists_until_the_owner_enrolls(self):
        status = self.store.status()
        self.assertEqual((status["enrolled"], status["problem"]), (False, ""))
        self.assertIn("nem libera nenhuma ação", status["statement"])
        self.assertFalse((self.data / ov.FILE).exists())
        with self.assertRaises(OwnerVoiceError):
            self.store.verify(OWNER)

    def test_review_states_the_consent_and_writes_nothing(self):
        review = self.enroll()
        self.assertEqual(review["preview"]["consent"], ov.CONSENT)
        self.assertIn("Nada é enviado", review["preview"]["effect"])
        self.assertEqual(self.store.action(self.keys(review)), "enroll")
        self.assertIn("só neste computador", self.store.summary(self.keys(review)))
        self.assertFalse((self.data / ov.FILE).exists())

    def test_enrolling_needs_consent_and_three_similar_samples(self):
        for overrides in (
            {"consent": False},
            {"consent": 1},
            {"consent": None},
            {"embeddings": SAMPLES[:2]},
            {"embeddings": SAMPLES + [OWNER]},
            {"embeddings": "texto"},
            {"embeddings": [SAMPLES[0], SAMPLES[1], vector(99)]},
            {"embeddings": [SAMPLES[0], SAMPLES[1], [1.0] * 10]},
        ):
            with self.assertRaises(OwnerVoiceError, msg=str(overrides)[:60]):
                self.enroll(**overrides)
        with self.assertRaises(OwnerVoiceError):
            self.store.prepare("enroll", {"embeddings": SAMPLES})
        self.assertFalse((self.data / ov.FILE).exists())

    def test_confirming_stores_one_unit_template_and_no_audio(self):
        self.enrolled()
        raw = (self.data / ov.FILE).read_text(encoding="utf-8")
        saved = json.loads(raw)
        self.assertEqual(set(saved), {"version", "model", "owner"})
        self.assertEqual(saved["model"], ov.MODEL_ID)
        self.assertEqual(len(saved["owner"]["embedding"]), DIMENSION)
        self.assertAlmostEqual(sum(x * x for x in saved["owner"]["embedding"]), 1.0, places=3)
        self.assertEqual(set(saved["owner"]), {"id", "created_at", "consent_at", "embedding"})
        if os.name != "nt":
            self.assertEqual((self.data / ov.FILE).stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.store.status()["enrolled"])

    def test_a_second_enrolment_is_refused_until_the_first_is_deleted(self):
        self.enrolled()
        with self.assertRaises(OwnerVoiceError):
            self.enroll()

    def test_a_confirmation_is_single_use(self):
        review = self.enroll()
        self.assertEqual(self.confirm(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)

    def test_verify_accepts_the_owner_and_rejects_others(self):
        self.enrolled()
        mine = self.store.verify(near(OWNER, 50))
        self.assertTrue(mine["match"])
        self.assertGreaterEqual(mine["similarity"], ov.THRESHOLD)
        other = self.store.verify(vector(777))
        self.assertFalse(other["match"])
        self.assertLess(other["similarity"], ov.THRESHOLD)
        self.assertIn("não libera ações", other["note"])
        self.assertIn("nada desta verificação é guardado", other["note"])

    def test_verify_keeps_nothing_and_is_rate_limited(self):
        self.enrolled()
        before = (self.data / ov.FILE).read_bytes()
        for _ in range(ov.MAX_VERIFY_PER_MINUTE):
            self.store.verify(OWNER)
        with self.assertRaises(OwnerVoiceError):
            self.store.verify(OWNER)
        self.assertEqual((self.data / ov.FILE).read_bytes(), before)
        self.assertEqual(sorted(path.name for path in self.data.iterdir()), [ov.FILE])
        self.ticks[0] = 61.0
        self.assertTrue(self.store.verify(OWNER)["match"])

    def test_verify_refuses_an_invalid_vector(self):
        self.enrolled()
        for value in (None, [1.0] * 3, [0.0] * DIMENSION):
            with self.assertRaises(OwnerVoiceError):
                self.store.verify(value)

    def test_delete_is_reviewed_and_removes_the_file(self):
        self.enrolled()
        review = self.store.prepare("delete", {})
        self.assertTrue((self.data / ov.FILE).exists())
        self.assertEqual(self.confirm(review, "delete").state, EffectState.CONFIRMED)
        self.assertFalse((self.data / ov.FILE).exists())
        with self.assertRaises(OwnerVoiceError):
            self.store.prepare("delete", {})

    def test_an_invalid_file_is_never_compared_and_can_be_deleted(self):
        path = self.data / ov.FILE
        for content in (
            "não é json",
            "{}",
            json.dumps({"version": 1, "model": "outro", "owner": {}}),
        ):
            path.write_text(content, encoding="utf-8")
            status = self.store.status()
            self.assertFalse(status["enrolled"])
            self.assertTrue(status["problem"])
            with self.assertRaises(OwnerVoiceError):
                self.store.verify(OWNER)
            with self.assertRaises(OwnerVoiceError):
                self.enroll()
            self.assertEqual(
                self.confirm(self.store.prepare("delete", {}), "delete").state,
                EffectState.CONFIRMED,
            )
            self.assertFalse(path.exists())

    def test_a_symlink_is_ignored_and_oversized_files_are_refused(self):
        target = self.root / "alvo.json"
        target.write_text("{}", encoding="utf-8")
        link = self.data / ov.FILE
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("links simbólicos indisponíveis")
        self.assertIn("link simbólico", self.store.status()["problem"])
        link.unlink()
        link.write_text(" " * (ov.MAX_FILE + 1), encoding="utf-8")
        self.assertIn("16 KB", self.store.status()["problem"])

    def test_the_file_changing_after_review_cancels_the_write(self):
        self.enrolled()
        review = self.store.prepare("delete", {})
        path = self.data / ov.FILE
        path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        receipt = self.confirm(review, "delete")
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(path.exists())

    def test_reviews_expire_are_limited_and_tamper_proof(self):
        review = self.enroll()
        self.ticks[0] = ov.REVIEW_TTL + 1
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        for _ in range(3):
            self.enroll()
        with self.assertRaises(OwnerVoiceError):
            self.enroll()
        self.store.discard()
        review = self.enroll()
        forged = {"request_id": review["request_id"], "payload_hash": "0" * 64}
        self.assertEqual(
            self.store(proposal("owner_voice", "enroll", forged)).state, EffectState.FAILED
        )
        self.assertEqual(self.confirm(review, "delete").state, EffectState.FAILED)
        with self.assertRaises(OwnerVoiceError):
            self.store.prepare("remove", {})
        self.assertFalse((self.data / ov.FILE).exists())

    def test_the_voice_file_is_never_part_of_the_project_backup(self):
        self.enrolled()
        (self.data / "notes").mkdir()
        (self.data / "notes" / "a.md").write_text("nota", encoding="utf-8")
        archive = LocalBackupService(self.data).create(self.root / "backup.zip")
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
        self.assertIn("notes/a.md", names)
        self.assertFalse([name for name in names if "owner-voice" in name])

    def test_the_data_folder_must_be_absolute(self):
        with self.assertRaises(ValueError):
            OwnerVoice("relativo")
