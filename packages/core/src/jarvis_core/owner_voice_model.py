"""Identidade fixa do modelo de voz do dono: WeSpeaker ResNet34-LM em ONNX (CC-BY-4.0).

Crédito: modelo oficial do projeto Wespeaker (https://github.com/wenet-e2e/wespeaker),
treinado no VoxCeleb2 Dev. Os termos de uso dos dados de treino (VoxCeleb) ainda não foram
decididos pelo dono do Jarvis; ver docs/OWNER_VOICE.md. Sem rede aqui: só constantes.
"""

MODEL_REVISION = "f0c48c298fd835726c27956a5d617bad7115627e"
MODEL_FILE = "voxceleb_resnet34_LM.onnx"
MODEL_SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
MODEL_SIZE = 26530309
MODEL_URL = (
    "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/"
    f"{MODEL_REVISION}/{MODEL_FILE}"
)
