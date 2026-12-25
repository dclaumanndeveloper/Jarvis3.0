"""One read-only list of every model the Jarvis can use and how each one is installed (Phase 12c).

It replaces the 2.0's single installer with a catalog: fixed voice assets (download pinned by
URL and SHA-256, started only by an explicit confirmation in the panel), and pointers to the
reviewed flows that already exist for the other engines (GGUF import, Ollama pulls, manual paths).
Reading the catalog touches no network and installs nothing.
"""

from __future__ import annotations

from urllib.parse import urlparse

from .voice_download import CATALOG

VOICE = {
    "whisper_model": ("Modelo de transcrição whisper.cpp (ggml-base)", "Voz → whisper.cpp"),
    "piper": ("Programa de voz Piper (Windows x64)", "Voz → leitura em voz alta"),
    "piper_model": ("Voz Piper em português (faber, média)", "Voz → leitura em voz alta"),
    "piper_model_cadu": ("Voz Piper em português (cadu, média)", "Voz → leitura em voz alta"),
    "piper_model_edresson": ("Voz Piper em português (edresson, baixa qualidade)", "Voz → leitura em voz alta"),
    "piper_model_jeff": ("Voz Piper em português (jeff, média)", "Voz → leitura em voz alta"),
    "vad_model": ("Detector de fala Silero VAD", "Voz → detecção de fala"),
    "owner_voice_model": (
        "Modelo de voz do dono WeSpeaker ResNet34-LM (CC-BY-4.0)",
        "Voz do dono (só baixa e confere; ainda sem uso no app)",
    ),
}
OTHERS = (
    {
        "id": "gguf",
        "name": "Modelos GGUF locais",
        "engine": "llama.cpp",
        "how": (
            "Importe um arquivo .gguf que você já tem em Sistema → Modelos GGUF; o Jarvis "
            "confere o SHA-256 e copia com revisão. Nada é baixado."
        ),
    },
    {
        "id": "ollama",
        "name": "Modelos do Ollama (conversa, visão e busca semântica)",
        "engine": "Ollama",
        "how": (
            "Cada painel (IA local, Visão, Memória semântica) revisa o download do modelo salvo "
            "com /api/pull do seu Ollama local antes de confirmar."
        ),
    },
    {
        "id": "vosk",
        "name": "Modelos Vosk e faster-whisper",
        "engine": "Python opcional",
        "how": (
            "Informe em Sistema → Voz a pasta de um modelo que você baixou; o Jarvis só valida o "
            "caminho."
        ),
    },
    {
        "id": "wake",
        "name": "Palavra de ativação",
        "engine": "ONNX local",
        "how": "O modelo padrão vem com o aplicativo; treinar um novo é opcional e revisado.",
    },
)


def catalog():
    voice = []
    for asset, files in CATALOG.items():
        name, where = VOICE.get(asset, (asset, "Voz"))
        voice.append(
            {
                "asset": asset,
                "name": name,
                "where": where,
                "files": [
                    {"file": file, "host": urlparse(url).hostname, "sha256": digest}
                    for url, digest, file in files
                ],
            }
        )
    return {
        "voice": voice,
        "others": list(OTHERS),
        "how": (
            "Os arquivos de voz têm endereço e SHA-256 fixos no código: o download só começa "
            "quando você confirma "
            "no painel, é conferido pelo hash e só funciona no Windows x64. Os outros motores "
            "usam as revisões que "
            "já existem em cada painel. Consultar esta lista não acessa a rede."
        ),
    }
