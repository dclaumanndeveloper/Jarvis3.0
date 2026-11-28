"""Phase 12b: signed, reviewed update from chosen files; nothing downloads or installs alone."""

import base64
import json

from jarvis_core import ed25519
from jarvis_core.app_update import AppUpdate, UpdateError, inspect, load_keys, version_tuple
from jarvis_core.receipts import EffectState
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase
from update_signing import public_key, sign, signed_folder

KEY = {"teste": public_key(b"\x01" * 32)}


class Ed25519Tests(OfflineCase):
    def test_rfc_8032_vectors_and_tampering(self):
        pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        )
        self.assertTrue(ed25519.verify(pk, b"", sig))
        self.assertFalse(ed25519.verify(pk, b"x", sig))
        self.assertFalse(ed25519.verify(pk, b"", sig[:-1] + bytes([sig[-1] ^ 1])))
        self.assertFalse(ed25519.verify(pk[:31], b"", sig))

    def test_the_test_signer_round_trips(self):
        message = b"manifesto"
        self.assertTrue(
            ed25519.verify(public_key(b"\x02" * 32), message, sign(b"\x02" * 32, message))
        )
        self.assertFalse(
            ed25519.verify(public_key(b"\x03" * 32), message, sign(b"\x02" * 32, message))
        )


class InspectTests(OfflineCase):
    def test_a_signed_newer_matching_update_is_described(self):
        info = inspect(str(signed_folder(self.root / "u")), keys=KEY)
        self.assertEqual(
            (info["version"], info["signer"], info["file"]), ("0.2.0", "teste", "Jarvis3-setup.exe")
        )

    def test_without_pinned_keys_everything_is_refused(self):
        with self.assertRaisesRegex(UpdateError, "Nenhuma chave"):
            inspect(str(signed_folder(self.root / "u")), keys={})
        self.assertEqual(load_keys(self.root / "missing.json"), {})

    def test_wrong_key_tampered_manifest_old_version_and_mismatched_installer_are_refused(self):
        with self.assertRaisesRegex(UpdateError, "não confere com nenhuma chave"):
            inspect(str(signed_folder(self.root / "a", seed=b"\x09" * 32)), keys=KEY)
        folder = signed_folder(self.root / "b")
        raw = json.loads((folder / "update.json").read_text())
        (folder / "update.json").write_text(json.dumps({**raw, "version": "9.9.9"}))
        with self.assertRaisesRegex(UpdateError, "assinatura"):
            inspect(str(folder), keys=KEY)
        with self.assertRaisesRegex(UpdateError, "não é mais nova"):
            inspect(str(signed_folder(self.root / "c", version="0.1.0")), keys=KEY)
        folder = signed_folder(self.root / "d")
        (folder / "Jarvis3-setup.exe").write_bytes(b"MZ outro conteudo")
        with self.assertRaisesRegex(UpdateError, "não confere com o manifesto"):
            inspect(str(folder), keys=KEY)
        with self.assertRaisesRegex(UpdateError, "Nome de instalador"):
            inspect(str(signed_folder(self.root / "e", name="..evil.bat")), keys=KEY)
        with self.assertRaisesRegex(UpdateError, "pasta absoluta"):
            inspect("relativa", keys=KEY)

    def test_version_format(self):
        self.assertEqual(version_tuple("1.2.3"), (1, 2, 3))
        with self.assertRaises(UpdateError):
            version_tuple("1.2")

    def test_key_file_validation(self):
        path = self.root / "keys.json"
        path.write_text(
            json.dumps(
                {
                    "keys": [
                        {"id": "principal", "public_key": base64.b64encode(KEY["teste"]).decode()}
                    ]
                }
            )
        )
        self.assertEqual(load_keys(path), {"principal": KEY["teste"]})
        path.write_text(json.dumps({"keys": [{"id": "x", "public_key": "curta"}]}))
        with self.assertRaises(UpdateError):
            load_keys(path)

    def test_the_shipped_key_file_pins_nothing_yet(self):
        self.assertEqual(load_keys(), {})


class ExecutionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.launched = []
        self.updater = AppUpdate(self.root / "dados", keys=KEY, launcher=self.launched.append)

    def confirm(self, review):
        parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        return self.updater(
            ActionProposal(
                "app_update",
                self.updater.action(parameters),
                parameters,
                self.updater.summary(parameters),
            )
        )

    def test_only_the_confirmation_copies_checks_and_starts_the_installer(self):
        folder = signed_folder(self.root / "u")
        review = self.updater.prepare("install", {"folder": str(folder)})
        self.assertEqual(self.launched, [])
        self.assertIn("Nada é baixado", review["preview"]["effect"])
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertEqual([path.name for path in self.launched], ["Jarvis3-setup.exe"])
        self.assertTrue(self.launched[0].is_relative_to(self.root / "dados" / "updates"))
        parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        second = self.updater(ActionProposal("app_update", "install", parameters, "De novo"))
        self.assertEqual(second.state, EffectState.FAILED)  # single use
        self.assertEqual(len(self.launched), 1)

    def test_files_changed_after_the_review_start_nothing(self):
        folder = signed_folder(self.root / "u")
        review = self.updater.prepare("install", {"folder": str(folder)})
        (folder / "Jarvis3-setup.exe").write_bytes(b"MZ trocado")
        receipt = self.confirm(review)
        self.assertEqual(
            (receipt.state, receipt.evidence.get("execution_skipped")), (EffectState.FAILED, True)
        )
        self.assertEqual(self.launched, [])

    def test_status_says_how_and_which_keys(self):
        status = self.updater.status()
        self.assertEqual(status["pinned_keys"], ["teste"])
        self.assertIn("Nada é baixado", status["how"])
