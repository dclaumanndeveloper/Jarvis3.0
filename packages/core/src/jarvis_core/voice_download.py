"""Download explícito de assets fixos de voz; nunca executa os arquivos."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import zipfile

HF = "https://huggingface.co"
CATALOG = {
    "whisper": [("https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-bin-x64.zip", "49dcc16de826f20bd53d44f947a1ae49dfa81f86cad67a64d80820cb192d674a", "whisper.zip")],
    "piper": [("https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip", "f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea", "piper.zip")],
    "whisper_model": [(HF + "/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin", "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe", "ggml-base.bin")],
    "piper_model": [
        (HF + "/rhasspy/piper-voices/resolve/5041a7a49ae5b3a0f30e6837769eb03fdbb231bd/pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx", "858555e3a064209c57088fe6bd70c4c3dc54d03eaa00c45d5ecaf43a33f95aa7", "pt_BR-faber-medium.onnx"),
        (HF + "/rhasspy/piper-voices/resolve/5041a7a49ae5b3a0f30e6837769eb03fdbb231bd/pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx.json", "7e694de195ae3fc36dd732c445eb04fb49b649854893cb5506b978f0d50a1d6f", "pt_BR-faber-medium.onnx.json"),
    ],
}
EXPECTED = {"whisper": ("whisper_cli", "whisper-cli.exe"), "piper": ("piper_cli", "piper.exe"), "whisper_model": ("whisper_model", "ggml-base.bin"), "piper_model": ("piper_model", "pt_BR-faber-medium.onnx")}


def download(url, destination, expected_hash):
    digest, size = hashlib.sha256(), 0
    with urlopen(url, timeout=30) as response, destination.open("xb") as output:
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > 250 * 1024 * 1024:
                raise ValueError("Download excede o limite de 250 MB.")
            digest.update(chunk)
            output.write(chunk)
    if digest.hexdigest() != expected_hash:
        raise ValueError("Hash do download inválido; arquivo não será instalado.")


def extract(archive, destination):
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        if sum(item.file_size for item in members) > 500 * 1024 * 1024:
            raise ValueError("ZIP excede o limite de extração.")
        for item in members:
            path = PurePosixPath(item.filename.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts or ":" in item.filename or (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("ZIP contém caminho inválido.")
        source.extractall(destination)


def install(asset, root):
    if asset not in CATALOG or not root.is_absolute():
        raise ValueError("Asset ou diretório inválido.")
    root.mkdir(parents=True, exist_ok=True)
    target = root / (asset + "-pinned-v1")
    if not target.exists():
        with TemporaryDirectory(dir=root) as temporary:
            stage = Path(temporary)
            contents = stage / "contents"
            contents.mkdir()
            for url, digest, name in CATALOG[asset]:
                output = stage / name
                download(url, output, digest)
                if name.endswith(".zip"):
                    extract(output, contents)
                else:
                    output.replace(contents / name)
            key, name = EXPECTED[asset]
            if not list(contents.rglob(name)):
                raise ValueError("Pacote não contém o arquivo esperado.")
            contents.replace(target)
    key, name = EXPECTED[asset]
    candidates = [path for path in target.rglob(name) if path.is_file() and not path.is_symlink()]
    if len(candidates) != 1:
        raise ValueError("Instalação incompleta; revise os arquivos locais.")
    if asset == "piper_model" and not candidates[0].with_suffix(".onnx.json").is_file():
        raise ValueError("Configuração auxiliar da voz Piper ausente.")
    return {key: str(candidates[0])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--asset", choices=CATALOG, required=True)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps({"paths": install(args.asset, args.root)}))
    except Exception as exc:
        print(json.dumps({"error": f"Download não concluído: {exc}"}))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
