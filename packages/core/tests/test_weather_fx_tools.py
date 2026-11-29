"""Testes das ferramentas somente leitura de clima e câmbio (Fase 24.10)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.backups import LocalBackupService  # noqa: E402
from jarvis_core.capabilities import CapabilityRegistry  # noqa: E402
from jarvis_core.local_api import LocalApiServer  # noqa: E402
from jarvis_core.projects import ProjectCatalog  # noqa: E402
from jarvis_core.runtime import CoreRuntime  # noqa: E402
from jarvis_core.weather_fx_tools import (  # noqa: E402
    WeatherFxToolError,
    WeatherFxToolsService,
    get_fx_rate,
    get_weather,
)


class WeatherFxToolsTests(unittest.TestCase):
    def test_weather_city_coords_and_cache(self) -> None:
        calls: list[str] = []
        clock = [100.0]

        def fake_fetch(url: str) -> dict:
            calls.append(url)
            if "geocoding-api.open-meteo.com" in url:
                return {"results": [{"name": "Curitiba", "latitude": -25.43, "longitude": -49.27}]}
            return {
                "current": {
                    "temperature_2m": 21.5,
                    "relative_humidity_2m": 64,
                    "wind_speed_10m": 12.0,
                    "weather_code": 2,
                }
            }

        svc = WeatherFxToolsService(fetcher=fake_fetch, mono=lambda: clock[0])
        res1 = svc.get_weather(city="Curitiba")
        self.assertTrue(res1["read_only"])
        self.assertTrue(res1["untrusted_content"])
        self.assertEqual(res1["location"], "Curitiba")
        self.assertEqual(res1["temperature_c"], 21.5)
        self.assertFalse(res1["cached"])
        self.assertEqual(len(calls), 2)

        res2 = svc.get_weather(city="Curitiba")
        self.assertTrue(res2["cached"])
        self.assertEqual(len(calls), 2)

        coord_res = get_weather(lat=-25.4, lon=-49.3, fetcher=fake_fetch)
        self.assertEqual(coord_res["temperature_c"], 21.5)

        with self.assertRaises(WeatherFxToolError):
            svc.get_weather(lat=120.0, lon=0.0)

    def test_fx_validation_conversion_and_cache(self) -> None:
        calls: list[str] = []

        def fake_fetch(url: str) -> dict:
            calls.append(url)
            return {"date": "2026-11-29", "rates": {"BRL": 5.5}}

        svc = WeatherFxToolsService(fetcher=fake_fetch)
        res1 = svc.get_fx_rate(base="usd", target="brl", amount=10.0)
        self.assertEqual(res1["base"], "USD")
        self.assertEqual(res1["target"], "BRL")
        self.assertEqual(res1["converted"], 55.0)
        self.assertFalse(res1["cached"])

        res2 = svc.get_fx_rate(base="USD", target="BRL", amount=20.0)
        self.assertTrue(res2["cached"])
        self.assertEqual(res2["converted"], 110.0)
        self.assertEqual(len(calls), 1)

        same = get_fx_rate(base="EUR", target="EUR", amount=5.0, fetcher=fake_fetch)
        self.assertEqual(same["rate"], 1.0)
        self.assertEqual(same["converted"], 5.0)

        for bad_base, bad_target in (("USD1", "BRL"), ("", "BRL"), ("USD", "XX")):
            with self.assertRaises(WeatherFxToolError):
                svc.get_fx_rate(base=bad_base, target=bad_target)

    def test_local_api_weather_and_fx_routes(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            runtime = CoreRuntime(root / "runtime.sqlite3")
            projects = ProjectCatalog(root)
            backups = LocalBackupService(root)
            api = LocalApiServer(
                runtime,
                CapabilityRegistry(),
                backups=backups,
                projects=projects,
            )
            api.start()
            try:
                headers = {"Authorization": f"Bearer {api.token}"}
                same_fx = Request(
                    f"{api.url}/v1/tools/fx?base=USD&target=USD&amount=4",
                    headers=headers,
                )
                with urlopen(same_fx) as resp:
                    fx_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(fx_data["converted"], 4.0)

                bad_fx = Request(f"{api.url}/v1/tools/fx?base=12&target=USD", headers=headers)
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad_fx)
                self.assertEqual(ctx.exception.code, 422)
                ctx.exception.close()

                bad_weather = Request(f"{api.url}/v1/tools/weather?lat=999&lon=0", headers=headers)
                with self.assertRaises(HTTPError) as ctx2:
                    urlopen(bad_weather)
                self.assertEqual(ctx2.exception.code, 422)
                ctx2.exception.close()
            finally:
                api.stop()


if __name__ == "__main__":
    unittest.main()
