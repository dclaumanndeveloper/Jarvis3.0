"""Manual end-to-end check of the Earth panel workers against the real public providers.

Run it yourself, on a computer with normal DNS and internet access:

    python scripts/earth_smoke.py          # only shows what it would do; sends nothing
    python scripts/earth_smoke.py --yes    # one request per layer, plus one image per camera layer

It uses the same code path as the app (``geo_runner`` starting ``geo_worker`` in a subprocess,
with its own DNS resolution, pinned public IP, TLS, no redirects and bounded reads). Only
read-only GET requests to the fixed hosts below are made; the providers see this computer's IP
address and the time. The two points used are fixed public cities, never your location.
Nothing is written to disk or sent anywhere else.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core" / "src"))

from jarvis_core import geo, geo_image, geo_runner  # noqa: E402

HELSINKI, SAN_FRANCISCO = (60.17, 24.94), (37.77, -122.42)
SINGAPORE, LONDON = (1.35, 103.82), (51.51, -0.12)
POINTS = {"cameras_ca": SAN_FRANCISCO, "cameras_sg": SINGAPORE, "cameras_uk": LONDON}


def plan() -> list[str]:
    lines = []
    for layer in geo.LAYER_ORDER:
        source = geo.SOURCES[layer]
        extra = f" e {source['extra_path']}" if "extra_path" in source else ""
        path = source["path"].split("{")[0]
        lines.append(f"  {layer:<12} https://{source['host']}{path}{extra}")
    lines.append(
        "  imagem       uma imagem de cada fornecedor de câmera "
        "(weathercam.digitraffic.fi, cwwp2.dot.ca.gov, images.data.gov.sg, "
        "s3-eu-west-1.amazonaws.com)"
    )
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="faz as consultas reais (só leitura)")
    args = parser.parse_args()
    print("Consultas previstas (GET, HTTPS, só leitura; o provedor vê o seu IP e o horário):")
    print("\n".join(plan()))
    if not args.yes:
        print("\nNada foi enviado. Rode de novo com --yes para executar.")
        return 0
    failures = 0
    cameras: dict[str, str] = {}
    for layer in geo.LAYER_ORDER:
        latitude, longitude = POINTS.get(layer, HELSINKI)
        center = (latitude, longitude) if layer in geo.LOCAL_FILTER else None
        started = time.monotonic()
        try:
            now = time.time()
            raw = geo_runner.run_layer(layer, latitude, longitude, now)
            contacts = geo.validate_contacts(layer, raw, now, center)
            seconds = time.monotonic() - started
            print(f"OK    {layer:<12} {len(contacts):>4} contatos em {seconds:4.1f} s")
            if layer in geo.CAMERA_LAYERS and contacts:
                cameras[layer] = contacts[0]["id"]
        except (ValueError, OSError) as error:
            failures += 1
            print(f"FALHA {layer:<12} {str(error)[:160]}")
    for layer, identity in cameras.items():
        started = time.monotonic()
        try:
            data = geo_runner.run_image(identity)
            mime, width, height = geo_image.image_info(data)
            seconds = time.monotonic() - started
            size = f"{mime} {width}x{height}, {len(data)} bytes, {seconds:.1f} s"
            print(f"OK    imagem {layer:<10} {size}")
        except (ValueError, OSError) as error:
            failures += 1
            print(f"FALHA imagem {layer:<10} {str(error)[:160]}")
    print("\nResultado:", "tudo certo" if not failures else f"{failures} falha(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
