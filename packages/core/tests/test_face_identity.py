"""Phase 10: local, consent-based face templates; identification on request only."""

import json
import os
import random
import stat
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.face_identity import (
    CONSENT,
    DESCRIPTOR_LENGTH,
    FILE,
    MAX_PEOPLE,
    FaceError,
    FaceIdentity,
    similarity,
    validate_descriptor,
)
from jarvis_core.local_api import LocalApiServer
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase


def descriptor(seed, noise=0):
    rng = random.Random(seed)
    base = [rng.randint(0, 255) for _ in range(DESCRIPTOR_LENGTH)]
    if not noise:
        return base
    jitter = random.Random(seed * 1000 + noise)
    return [min(255, max(0, value + jitter.randint(-6, 6))) for value in base]


def samples(seed):
    return [descriptor(seed, noise) for noise in (1, 2, 3)]


class Fixture(OfflineCase):
    def setUp(self):
        super().setUp()
        self.clock = [0.0]
        self.faces = FaceIdentity(self.root, clock=lambda: self.clock[0])

    def run_review(self, action, **payload):
        review = self.faces.prepare(action, payload)
        parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        kind = self.faces.action(parameters)
        return review, self.faces(
            ActionProposal("face_identity", kind, parameters, self.faces.summary(parameters))
        )

    def enroll(self, label="Diego", seed=1):
        return self.run_review("enroll", label=label, consent=True, descriptors=samples(seed))[1]


class EnrolmentTests(Fixture):
    def test_nothing_is_stored_without_consent_and_confirmation(self):
        with self.assertRaisesRegex(FaceError, "consentimento"):
            self.faces.prepare(
                "enroll", {"label": "Diego", "consent": False, "descriptors": samples(1)}
            )
        review = self.faces.prepare(
            "enroll", {"label": "Diego", "consent": True, "descriptors": samples(1)}
        )
        self.assertFalse((self.root / FILE).exists())  # a review writes nothing
        self.assertEqual(review["preview"]["consent"], CONSENT)
        self.faces.discard()
        self.assertFalse((self.root / FILE).exists())

    def test_enrolment_writes_only_the_averaged_template_with_private_permissions(self):
        receipt = self.enroll()
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        data = json.loads((self.root / FILE).read_text())
        person = data["people"][0]
        self.assertEqual(set(person), {"id", "label", "created_at", "consent_at", "descriptor"})
        self.assertEqual(len(person["descriptor"]), DESCRIPTOR_LENGTH)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(os.stat(self.root / FILE).st_mode), 0o600)
        status = self.faces.status()
        self.assertEqual([item["label"] for item in status["people"]], ["Diego"])
        self.assertTrue(all("descriptor" not in item for item in status["people"]))

    def test_inconsistent_samples_duplicates_and_limits_are_refused(self):
        with self.assertRaisesRegex(FaceError, "muito diferentes"):
            self.faces.prepare(
                "enroll",
                {
                    "label": "X",
                    "consent": True,
                    "descriptors": [descriptor(1), descriptor(2), descriptor(3)],
                },
            )
        with self.assertRaisesRegex(FaceError, "exatamente 3"):
            self.faces.prepare(
                "enroll", {"label": "X", "consent": True, "descriptors": samples(1)[:2]}
            )
        self.enroll("Diego", 1)
        with self.assertRaisesRegex(FaceError, "Já existe"):
            self.faces.prepare(
                "enroll", {"label": "diego", "consent": True, "descriptors": samples(2)}
            )
        for index in range(2, MAX_PEOPLE + 1):
            self.assertEqual(self.enroll(f"Pessoa {index}", index).state, EffectState.CONFIRMED)
        with self.assertRaisesRegex(FaceError, "Limite"):
            self.faces.prepare(
                "enroll", {"label": "Mais", "consent": True, "descriptors": samples(9)}
            )

    def test_descriptor_validation(self):
        for bad in (
            None,
            [1] * 10,
            [256] * DESCRIPTOR_LENGTH,
            [0] * DESCRIPTOR_LENGTH,
            [True] * DESCRIPTOR_LENGTH,
            [1.5] * DESCRIPTOR_LENGTH,
        ):
            with self.assertRaises(FaceError):
                validate_descriptor(bad)

    def test_a_changed_file_or_a_tampered_review_writes_nothing(self):
        review = self.faces.prepare(
            "enroll", {"label": "Diego", "consent": True, "descriptors": samples(1)}
        )
        (self.root / FILE).write_text(json.dumps({"version": 1, "people": []}))
        parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        receipt = self.faces(ActionProposal("face_identity", "enroll", parameters, "x"))
        self.assertEqual(
            (receipt.state, receipt.evidence.get("execution_skipped")), (EffectState.FAILED, True)
        )
        receipt = self.faces(
            ActionProposal("face_identity", "enroll", {"request_id": "x", "payload_hash": "y"}, "x")
        )
        self.assertEqual(receipt.state, EffectState.FAILED)

    def test_reviews_expire(self):
        review = self.faces.prepare(
            "enroll", {"label": "Diego", "consent": True, "descriptors": samples(1)}
        )
        self.clock[0] += 301
        with self.assertRaises(ValueError):
            self.faces.action(
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
            )


class IdentifyTests(Fixture):
    def test_identification_compares_on_request_and_keeps_nothing(self):
        with self.assertRaisesRegex(FaceError, "Nenhum rosto"):
            self.faces.identify(descriptor(1))
        self.enroll("Diego", 1)
        before = (self.root / FILE).read_bytes()
        same = self.faces.identify(descriptor(1, 9))
        self.assertEqual(same["match"], "Diego")
        other = self.faces.identify(descriptor(42))
        self.assertIsNone(other["match"])
        self.assertIn("não prova identidade", other["note"])
        self.assertEqual((self.root / FILE).read_bytes(), before)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), [FILE])

    def test_identification_is_rate_limited(self):
        self.enroll()
        for _ in range(20):
            self.faces.identify(descriptor(1))
        with self.assertRaisesRegex(FaceError, "espere"):
            self.faces.identify(descriptor(1))
        self.clock[0] += 61
        self.faces.identify(descriptor(1))

    def test_similarity_is_cosine(self):
        self.assertAlmostEqual(similarity([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(similarity([1, 0], [0, 1]), 0.0)


class RemovalTests(Fixture):
    def test_delete_one_and_purge_all_including_an_invalid_file(self):
        self.enroll("A", 1)
        self.enroll("B", 2)
        person = self.faces.status()["people"][0]
        self.assertEqual(
            self.run_review("delete", person_id=person["id"])[1].state, EffectState.CONFIRMED
        )
        self.assertEqual([item["label"] for item in self.faces.status()["people"]], ["B"])
        (self.root / FILE).write_text("not json")
        self.assertIn("inválido", self.faces.status()["problem"])
        with self.assertRaises(FaceError):
            self.faces.identify(descriptor(2))
        self.assertEqual(self.run_review("purge")[1].state, EffectState.CONFIRMED)
        self.assertFalse((self.root / FILE).exists())
        with self.assertRaisesRegex(FaceError, "Não há"):
            self.faces.prepare("purge", {})

    def test_the_template_file_is_never_in_a_backup_zip(self):
        self.enroll()
        import zipfile

        archive = LocalBackupService(self.root).create(
            self.root.parent / f"{self.root.name}-backup.zip"
        )
        self.addCleanup(archive.unlink)
        with zipfile.ZipFile(archive) as bundle:
            self.assertFalse(any(FILE in name for name in bundle.namelist()))


class FaceAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("face_identity", CapabilityState.READY))
        self.faces = FaceIdentity(self.root)
        runtime = CoreRuntime(registry)
        runtime.register_executor("face_identity", self.faces)
        self.server = LocalApiServer(runtime, registry, face_identity=self.faces)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None):
        request = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_enrol_through_review_and_confirmation_then_identify(self):
        status, review = self.request(
            "/v1/face_identity/preview",
            {"action": "enroll", "label": "Diego", "consent": True, "descriptors": samples(1)},
        )
        self.assertEqual(status, 200, review)
        status, approval = self.request(
            "/v1/face_identity/proposals",
            {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
        )
        self.assertEqual(status, 201, approval)
        self.assertFalse((self.root / FILE).exists())
        status, receipt = self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt["state"], "confirmed")
        status, match = self.request("/v1/face_identity/identify", {"descriptor": descriptor(1, 5)})
        self.assertEqual((status, match["match"]), (200, "Diego"))
        status, error = self.request("/v1/face_identity/identify", {"descriptor": [1, 2]})
        self.assertEqual(status, 422, error)
        status, info = self.request("/v1/face_identity")
        self.assertEqual([item["label"] for item in info["people"]], ["Diego"])
