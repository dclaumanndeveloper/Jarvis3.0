"""Explicit CPU training/export CLI. No downloads, microphone or provider calls."""

import argparse
import hashlib
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .wake_engine import FEATURES, SCHEMA, WINDOW, WakeModel, features, read_wav, sigmoid


def load_records(manifest: Path, allow_unreviewed=False):
    if manifest.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Manifesto muito grande.")
    records = json.loads(manifest.read_text(encoding="utf-8"))["records"]
    if not isinstance(records, list) or not 2 <= len(records) <= 1000:
        raise ValueError("Use entre 2 e 1000 arquivos por treinamento.")
    output, seen = [], set()
    for record in records:
        relative = Path(record["file"])
        path = (manifest.parent / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(manifest.parent.resolve()):
            raise ValueError("Caminho fora do dataset.")
        if record["label"] not in (0, 1) or record.get("split") != "train":
            raise ValueError("Somente dados de treino são aceitos pelo treinador.")
        if not record.get("group_id") or not record.get("license"):
            raise ValueError("Grupo e licença são obrigatórios.")
        if record.get("reviewed") is not True and not allow_unreviewed:
            raise ValueError(
                "Rótulos não revisados. Revise ou use --allow-unreviewed para protótipo.")
        samples = read_wav(path, maximum_seconds=3)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != record["sha256"] or digest in seen:
            raise ValueError("Arquivo alterado ou duplicado.")
        seen.add(digest)
        output.append((record, samples))
    if {record["label"] for record, _ in output} != {0, 1}:
        raise ValueError("É obrigatório fornecer positivos e negativos.")
    return output


def augment(samples, rng):
    speed = rng.uniform(.9, 1.1)
    shifted = np.interp(np.arange(0, len(samples), speed), np.arange(len(samples)), samples)
    shifted = shifted[:WINDOW]
    before = int(rng.integers(0, min(4000, WINDOW - len(shifted)) + 1))
    output = np.zeros(WINDOW, np.float32)
    output[before:before + len(shifted)] = shifted * rng.uniform(.6, 1.15)
    output += rng.normal(0, rng.uniform(0, .003), WINDOW).astype(np.float32)
    return np.clip(output, -1, 1)


def fit(matrix, labels, *, epochs=150, seed=42):
    if (not 1 <= epochs <= 300 or matrix.shape != (len(labels), FEATURES)
            or not 2 <= len(labels) <= 1000 or set(labels.tolist()) != {0, 1}
            or not np.isfinite(matrix).all()):
        raise ValueError("Limites de treinamento inválidos.")
    rng = np.random.default_rng(seed)
    mean = matrix.mean(axis=0)
    scale = np.maximum(matrix.std(axis=0), .1)
    x, y = (matrix - mean) / scale, labels.reshape(-1, 1)
    parameters = {
        "w1": rng.normal(0, np.sqrt(2 / FEATURES), (FEATURES, 32)).astype(np.float32),
        "b1": np.zeros(32, np.float32),
        "w2": rng.normal(0, .1, (32, 1)).astype(np.float32), "b2": np.zeros(1, np.float32),
    }
    # Class weighting avoids equating many negative clips with many independent positives.
    weights = np.where(y == 1, len(y) / (2 * y.sum()), len(y) / (2 * (1-y).sum()))
    momentum = {key: np.zeros_like(value) for key, value in parameters.items()}
    variance = {key: np.zeros_like(value) for key, value in parameters.items()}
    started = time.monotonic()
    for epoch in range(1, epochs + 1):
        if time.monotonic() - started > 180:
            raise TimeoutError("Treinamento excedeu 180 segundos; nenhum modelo publicado.")
        h = np.maximum(0, x @ parameters["w1"] + parameters["b1"])
        pred = sigmoid(h @ parameters["w2"] + parameters["b2"])
        delta = (pred - y) * weights / len(y)
        hidden_delta = (delta @ parameters["w2"].T) * (h > 0)
        gradients = {
            "w2": h.T @ delta + .001 * parameters["w2"], "b2": delta.sum(axis=0),
            "w1": x.T @ hidden_delta + .001 * parameters["w1"],
            "b1": hidden_delta.sum(axis=0),
        }
        for key, gradient in gradients.items():
            momentum[key] = .9 * momentum[key] + .1 * gradient
            variance[key] = .999 * variance[key] + .001 * gradient ** 2
            parameters[key] -= .003 * (momentum[key] / (1 - .9 ** epoch)) / (
                np.sqrt(variance[key] / (1 - .999 ** epoch)) + 1e-8)
    return {"mean": mean, "scale": scale, **parameters}


def export_onnx(model, path):
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    nodes = [
        helper.make_node("Sub", ["features", "mean"], ["centered"]),
        helper.make_node("Div", ["centered", "scale"], ["normalized"]),
        helper.make_node("MatMul", ["normalized", "w1"], ["hidden_linear"]),
        helper.make_node("Add", ["hidden_linear", "b1"], ["hidden_bias"]),
        helper.make_node("Relu", ["hidden_bias"], ["hidden"]),
        helper.make_node("MatMul", ["hidden", "w2"], ["linear"]),
        helper.make_node("Add", ["linear", "b2"], ["logit"]),
        helper.make_node("Sigmoid", ["logit"], ["score"]),
    ]
    graph = helper.make_graph(nodes, SCHEMA,
        [helper.make_tensor_value_info("features", TensorProto.FLOAT, [None, FEATURES])],
        [helper.make_tensor_value_info("score", TensorProto.FLOAT, [None, 1])],
        initializer=[numpy_helper.from_array(value, name=key)
                     for key, value in model.parameters.items()])
    exported = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    exported.ir_version = 10
    helper.set_model_props(exported, {"experimental": "true", "schema": SCHEMA})
    onnx.checker.check_model(exported)
    path.write_bytes(exported.SerializeToString())


def train(manifest, destination, *, allow_unreviewed=False, epochs=150):
    if destination.exists():
        raise ValueError("Escolha uma pasta nova: treinamento nunca sobrescreve modelos.")
    records = load_records(manifest, allow_unreviewed)
    if sum(8 if record["label"] else 1 for record, _ in records) + 40 > 1000:
        raise ValueError("Reduza a amostra: máximo de 1000 vetores após aumentos.")
    rng, vectors, labels = np.random.default_rng(42), [], []
    for record, samples in records:
        for index in range(8 if record["label"] else 1):
            vectors.append(features(samples if index == 0 else augment(samples, rng)))
            labels.append(record["label"])
    for _ in range(40):
        vectors.append(features(rng.normal(0, .002, WINDOW).astype(np.float32)))
        labels.append(0)
    matrix, labels = np.array(vectors, dtype=np.float32), np.array(labels, dtype=np.float32)
    parameters = fit(matrix, labels, epochs=epochs)
    metadata = {
        "experimental": True, "phrase": "Olá, Jarvis", "pretrained_weights": False,
        "epochs": epochs, "seed": 42, "training_input_files": len(records),
        "positive_originals": sum(record["label"] for record, _ in records),
        "positive_groups": len({r["group_id"] for r, _ in records if r["label"]}),
        "training_vectors": len(matrix),
        "all_labels_reviewed": all(r.get("reviewed") is True for r, _ in records),
        "independent_evaluation": None, "false_activations_per_hour": None,
        "deployment_approved": False,
        "data_licenses": sorted({r["license"] for r, _ in records}),
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
    }
    model = WakeModel(parameters, metadata)
    scores = model.scores(matrix)
    report = {**metadata, "training_only_threshold": .8,
              "training_only_positive_hits": int(((scores >= .8) & (labels == 1)).sum()),
              "training_only_negative_hits": int(((scores >= .8) & (labels == 0)).sum()),
              "warning": "Training fit only; no independent accuracy or speaker generalization."}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        stage = Path(directory) / "model"
        stage.mkdir()
        data = {"schema": SCHEMA, "metadata": metadata,
                "parameters": {key: value.tolist() for key, value in parameters.items()}}
        (stage / "model.json").write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
        export_onnx(model, stage / "model.onnx")
        for name in ("json", "onnx"):
            report[f"model_{name}_sha256"] = hashlib.sha256(
                (stage / f"model.{name}").read_bytes()).hexdigest()
        (stage / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        stage.rename(destination)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=150)
    parser.add_argument("--allow-unreviewed", action="store_true")
    args = parser.parse_args()
    print(json.dumps(train(args.manifest, args.output,
                           allow_unreviewed=args.allow_unreviewed, epochs=args.epochs)))


if __name__ == "__main__":
    main()
