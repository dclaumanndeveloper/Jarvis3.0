"""No user audio, network, pretrained weights or microphone in these tests."""
import hashlib
import json
import sys
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.wake_engine import FEATURES, WINDOW, WakeModel, features
from jarvis_core.wake_training import fit, load_records, train


class WakeEngineTests(unittest.TestCase):
    def dataset(self, root):
        records = []
        for index, label in enumerate([0, 0, 1, 1]):
            samples = np.sin(np.arange(8000) * (.03 if label else .2) + index) * 5000
            path = root / f"{index}.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(samples.astype("<i2").tobytes())
            records.append({"file": path.name, "label": label, "split": "train",
                            "license": "test-synthetic", "group_id": f"group-{label}",
                            "reviewed": True,
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"records": records}))
        return manifest, records

    def test_features_are_finite_fixed_size_without_mutating_audio(self):
        for audio in [np.zeros(4000), np.ones(WINDOW), np.sin(np.arange(16000) * .2)]:
            original = audio.copy()
            result = features(audio)
            self.assertEqual(result.shape, (FEATURES,))
            self.assertTrue(np.isfinite(result).all())
            np.testing.assert_array_equal(audio, original)

    def test_invalid_feature_inputs_are_rejected(self):
        for audio in [[], np.zeros(WINDOW + 1), [np.nan], np.zeros((2, 2))]:
            with self.assertRaises(ValueError):
                features(audio)

    def test_class_imbalance_nonfinite_and_training_limits_rejected(self):
        for labels in [np.zeros(2), np.ones(2), np.array([0, 2])]:
            with self.assertRaises(ValueError):
                fit(np.zeros((2, FEATURES)), labels)
        with self.assertRaises(ValueError):
            fit(np.zeros((2, FEATURES)), np.array([0, 1]), epochs=301)
        with self.assertRaises(ValueError):
            fit(np.full((2, FEATURES), np.nan), np.array([0, 1]))

    def test_manifest_requires_both_classes_review_groups_license_and_hash(self):
        with TemporaryDirectory() as directory:
            manifest, records = self.dataset(Path(directory))
            self.assertEqual(len(load_records(manifest)), 4)
            for key, value in [("reviewed", False), ("group_id", ""), ("license", ""),
                               ("sha256", "bad"), ("split", "test")]:
                changed = [dict(record) for record in records]
                changed[0][key] = value
                manifest.write_text(json.dumps({"records": changed}))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    load_records(manifest)
            manifest.write_text(json.dumps({"records": records[:2]}))
            with self.assertRaises(ValueError):
                load_records(manifest)

    def test_path_escape_and_duplicate_hash_are_rejected(self):
        with TemporaryDirectory() as directory:
            manifest, records = self.dataset(Path(directory))
            records[0]["file"] = "../outside.wav"
            manifest.write_text(json.dumps({"records": records}))
            with self.assertRaises(ValueError):
                load_records(manifest)
            records[0] = records[1].copy()
            manifest.write_text(json.dumps({"records": records}))
            with self.assertRaises(ValueError):
                load_records(manifest)

    def test_opt_in_for_unreviewed_is_reported_and_never_means_evaluated(self):
        with TemporaryDirectory() as directory:
            manifest, records = self.dataset(Path(directory))
            records[0]["reviewed"] = False
            manifest.write_text(json.dumps({"records": records}))
            output = Path(directory) / "model"
            with self.assertRaises(ValueError):
                train(manifest, output, epochs=2)
            self.assertFalse(output.exists())
            report = train(manifest, output, allow_unreviewed=True, epochs=2)
            self.assertFalse(report["all_labels_reviewed"])
            self.assertFalse(report["deployment_approved"])
            self.assertIsNone(report["independent_evaluation"])
            self.assertIsNone(report["false_activations_per_hour"])
            with self.assertRaises(ValueError):
                train(manifest, output, epochs=2)

    def test_export_matches_numpy_and_model_is_tamper_checked(self):
        import onnxruntime as ort
        ort.disable_telemetry_events()
        with TemporaryDirectory() as directory:
            manifest, _ = self.dataset(Path(directory))
            output = Path(directory) / "model"
            report = train(manifest, output, epochs=3)
            model = WakeModel.load(output / "model.json", report["model_json_sha256"])
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            session = ort.InferenceSession(str(output / "model.onnx"),
                                          sess_options=options, providers=["CPUExecutionProvider"])
            matrix = np.stack([features(np.zeros(1000)), features(np.ones(2000) * .1)])
            numpy_scores = model.scores(matrix)
            onnx_scores = session.run(None, {"features": matrix})[0].reshape(-1)
            np.testing.assert_allclose(numpy_scores, onnx_scores, atol=1e-5)
            detections = model.scan(np.zeros(16000))
            self.assertIsInstance(detections, list)
            with self.assertRaises(ValueError):
                WakeModel.load(output / "model.json", "0" * 64)
            data = json.loads((output / "model.json").read_text())
            data["parameters"]["scale"][0] = 0
            with self.assertRaises(ValueError):
                WakeModel(data["parameters"], data["metadata"])
            data["parameters"]["scale"][0] = float("nan")
            with self.assertRaises(ValueError):
                WakeModel(data["parameters"], data["metadata"])


if __name__ == "__main__":
    unittest.main()
