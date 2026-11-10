"""Explicit offline WAV inference only. Never opens a microphone or dispatches a turn."""

import argparse
import json
from pathlib import Path

from .wake_engine import WakeModel, read_wav


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--wav", type=Path, required=True)
    parser.add_argument("--allow-experimental", action="store_true")
    args = parser.parse_args()
    if not args.allow_experimental:
        parser.error("Este modelo não foi validado para uso real; informe --allow-experimental.")
    model = WakeModel.load(args.model, args.sha256)
    audio = read_wav(args.wav)
    print(json.dumps({"experimental": True, "events_executed": 0,
                      "candidate_windows": model.scan(audio)}, allow_nan=False))


if __name__ == "__main__":
    main()
