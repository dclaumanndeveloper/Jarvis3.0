import json

from jarvis_core import geo, geo_worker
from jarvis_core.geo import GeoError, GeoPanel, parse_contacts, validate_contacts
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal

NOW = 1_800_000_000.0


def quake(identity="q1", lon=-47.9, lat=-15.8, mag=4.5, time=NOW * 1000 - 5000, place="Brasília"):
    return {"id": identity, "geometry": {"coordinates": [lon, lat, 10]}, "properties": {"mag": mag, "time": time, "place": place}}


def aircraft(hex_="abc123", lat=-15.7, lon=-47.8, seen=3, flight="TAM123 "):
    return {"hex": hex_, "lat": lat, "lon": lon, "seen_pos": seen, "flight": flight}


def vessel(mmsi=230123456, lon=24.9, lat=60.1, sog=12.3, time=NOW * 1000 - 5000):
    return {"geometry": {"coordinates": [lon, lat]}, "properties": {"mmsi": mmsi, "sog": sog, "timestampExternal": time}}


def station(identity=23001, lon=24.9, lat=60.2, name="vt1_Helsinki", status="GATHERING"):
    return {"geometry": {"coordinates": [lon, lat, 0]}, "properties": {"id": identity, "name": name, "collectionStatus": status}}


def measurements(*rows):
    return {"stations": [{"id": identity, "sensorValues": values} for identity, values in rows]}


def speed(direction=1, value=82.0, when="2027-01-15T07:59:00Z", unit="km/h"):
    return {"name": f"KESKINOPEUS_5MIN_LIUKUVA_SUUNTA{direction}", "value": value, "unit": unit, "measuredTime": when}


HELSINKI = (60.17, 24.94)


class ParseTests(OfflineCase):
    def test_each_layer_is_normalized_with_a_source_and_untrusted_text_is_cleaned(self):
        contacts = parse_contacts("earthquakes", {"features": [quake(place="Rio\x00 \x1bde Janeiro")]}, NOW)
        self.assertEqual(contacts[0]["label"], "Rio de Janeiro")
        self.assertEqual((contacts[0]["layer"], contacts[0]["source"], contacts[0]["lat"]), ("earthquakes", "USGS", -15.8))
        self.assertIn("Magnitude 4.5", contacts[0]["detail"])
        flights = parse_contacts("flights", {"now": NOW * 1000, "ac": [aircraft()]}, NOW)
        self.assertEqual((flights[0]["id"], flights[0]["label"], flights[0]["observed_at"]), ("abc123", "TAM123", NOW - 3))
        iss = parse_contacts("satellites", {"id": 25544, "latitude": 10.0, "longitude": 20.0, "altitude": 420.5, "timestamp": NOW - 1}, NOW)
        self.assertEqual((iss[0]["label"], iss[0]["lat"]), ("ISS", 10.0))

    def test_malformed_records_are_omitted_one_by_one(self):
        features = [quake("ok"), "lixo", {"id": "x"}, quake("fora", lat=95), quake("nan", mag=float("nan")), quake("bool", lat=True),
                    quake("futuro", time=(NOW + 10_000) * 1000), quake("vazio", ), {"id": "", "geometry": {"coordinates": [1, 2]}, "properties": {"mag": 1, "time": 1}}]
        result = parse_contacts("earthquakes", {"features": features}, NOW)
        self.assertEqual([c["id"] for c in result], ["ok", "vazio"])

    def test_nothing_valid_or_a_wrong_shape_is_an_error(self):
        for layer, payload in (
            ("earthquakes", {"features": ["x"]}), ("earthquakes", {"features": "x"}), ("earthquakes", []),
            ("satellites", {"id": 1}), ("flights", {"ac": None}), ("outra", {}),
        ):
            with self.assertRaises(ValueError, msg=str((layer, payload))):
                parse_contacts(layer, payload, NOW)
        self.assertEqual(parse_contacts("earthquakes", {"features": []}, NOW), [], "an empty feed is valid")

    def test_contacts_are_capped(self):
        features = [quake(f"q{i}") for i in range(900)]
        self.assertEqual(len(parse_contacts("earthquakes", {"features": features}, NOW)), geo.MAX_CONTACTS)

    def test_the_core_revalidates_what_the_worker_returns(self):
        good = parse_contacts("earthquakes", {"features": [quake()]}, NOW)
        self.assertEqual(validate_contacts("earthquakes", good, NOW), good)
        for bad in (
            [{**good[0], "extra": 1}], [{**good[0], "layer": "flights"}], [{**good[0], "lat": 91}], [{**good[0], "lon": True}],
            "lista", [1], good * 600, [{k: v for k, v in good[0].items() if k != "id"}],
        ):
            with self.assertRaises(ValueError, msg=str(bad)[:50]):
                validate_contacts("earthquakes", bad, NOW)


class RegionalParseTests(OfflineCase):
    def test_ships_are_cut_to_the_radius_here_nearest_first_and_labelled_by_mmsi(self):
        features = [vessel(230000002, lon=26.0, lat=60.5), vessel(230000001), vessel(230000003, lon=-47.9, lat=-15.8)]
        ships = parse_contacts("ships", {"features": features}, NOW, center=HELSINKI)
        self.assertEqual([c["id"] for c in ships], ["230000001", "230000002"], "the far vessel is dropped")
        self.assertEqual((ships[0]["label"], ships[0]["source"], ships[0]["layer"]), ("MMSI 230000001", "Fintraffic AIS", "ships"))
        self.assertIn("12.3 nós", ships[0]["detail"])
        self.assertEqual(ships[0]["observed_at"], NOW - 5)

    def test_ships_with_broken_rows_are_skipped_and_everything_far_is_an_empty_valid_result(self):
        bad = [vessel(12), vessel("abc"), vessel(0), vessel(230000009, sog=500), vessel(230000009, sog=True), vessel(230000009, time=(NOW + 9999) * 1000), "x"]
        with self.assertRaises(ValueError):
            parse_contacts("ships", {"features": bad}, NOW, center=HELSINKI)
        self.assertEqual(parse_contacts("ships", {"features": [vessel(230000003, lon=-47.9, lat=-15.8)]}, NOW, center=HELSINKI), [])
        with self.assertRaises(ValueError):
            parse_contacts("ships", {"features": [vessel()]}, NOW)

    def test_regional_layers_are_capped_after_the_cut_not_before(self):
        features = [vessel(230000000 + i, lon=-47.9, lat=-15.8) for i in range(700)] + [vessel(240000000 + i) for i in range(600)]
        ships = parse_contacts("ships", {"features": features}, NOW, center=HELSINKI)
        self.assertEqual(len(ships), geo.MAX_CONTACTS)
        self.assertTrue(all(c["id"].startswith("24") for c in ships), "far vessels never took a slot")

    def test_traffic_joins_stations_with_measurements_and_ignores_the_rest(self):
        stations = {"features": [station(1), station(2, status="REMOVED_PERMANENTLY"), station(3), station(4), station(5, lon=-47.9, lat=-15.8)]}
        data = measurements(
            (1, [speed(1, 82), speed(2, 77.5, "2027-01-15T07:58:00Z"), speed(1, 5, unit="m/s"), {"name": "OUTRO", "value": 1, "unit": "km/h", "measuredTime": "2027-01-15T07:59:00Z"}]),
            (2, [speed()]), (3, [speed(1, 400)]), (5, [speed()]),
        )
        traffic = parse_contacts("traffic", stations, 2_000_000_000.0, extra=data, center=HELSINKI)
        self.assertEqual([c["id"] for c in traffic], ["1"], "removed, out-of-range, unmeasured and far stations are omitted")
        self.assertIn("1: 82 km/h", traffic[0]["detail"])
        self.assertIn("2: 77.5 km/h", traffic[0]["detail"])
        self.assertEqual((traffic[0]["source"], traffic[0]["label"]), ("Fintraffic TMS", "vt1_Helsinki"))

    def test_traffic_requires_valid_measurements_and_timezone_aware_times(self):
        stations = {"features": [station(1)]}
        for extra in (None, {}, {"stations": "x"}, []):
            with self.assertRaises(ValueError, msg=str(extra)):
                parse_contacts("traffic", stations, 2_000_000_000.0, extra=extra, center=HELSINKI)
        naive = measurements((1, [speed(when="2027-01-15T07:59:00")]))
        with self.assertRaises(ValueError):
            parse_contacts("traffic", stations, 2_000_000_000.0, extra=naive, center=HELSINKI)

    def test_the_core_rejects_regional_contacts_outside_the_radius_or_without_a_center(self):
        ships = parse_contacts("ships", {"features": [vessel()]}, NOW, center=HELSINKI)
        self.assertEqual(validate_contacts("ships", ships, NOW, HELSINKI), ships)
        far = [{**ships[0], "lat": -15.8, "lon": -47.9}]
        for center in (None, (60.17, 24.94)):
            with self.assertRaises(ValueError):
                validate_contacts("ships", far if center else ships, NOW, center)


class ReviewTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.ticks = [0.0]
        self.calls = []

        def runner(layer, latitude, longitude, now):
            self.calls.append((layer, latitude, longitude))
            return {
                "earthquakes": lambda: parse_contacts("earthquakes", {"features": [quake()]}, now),
                "satellites": lambda: parse_contacts("satellites", {"id": 25544, "latitude": 1.0, "longitude": 2.0, "altitude": 400, "timestamp": now}, now),
                "flights": lambda: parse_contacts("flights", {"now": now * 1000, "ac": [aircraft()]}, now),
                "ships": lambda: parse_contacts("ships", {"features": [vessel(lat=-15.8, lon=-47.9)]}, now, center=(latitude, longitude)),
                "traffic": lambda: parse_contacts(
                    "traffic", {"features": [station(lat=-15.8, lon=-47.9)]}, now,
                    extra=measurements((23001, [speed()])), center=(latitude, longitude),
                ),
            }[layer]()

        self.panel = GeoPanel(clock=lambda: self.ticks[0], now=lambda: NOW, runner=runner)

    def review(self, **payload):
        values = {"layers": ["flights", "earthquakes", "satellites"], "latitude": -15.8, "longitude": -47.9}
        values.update(payload)
        return self.panel.prepare("refresh", values)

    def confirm(self, review):
        return self.panel(proposal("geo", "refresh", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))

    def test_review_lists_exact_hosts_and_what_leaves_the_computer(self):
        review = self.review()
        preview = review["preview"]
        self.assertEqual([item["layer"] for item in preview["layers"]], ["earthquakes", "satellites", "flights"])
        urls = {item["layer"]: item["url"] for item in preview["layers"]}
        self.assertEqual(urls["flights"], "https://api.adsb.lol/v2/point/-15.80000/-47.90000/250")
        self.assertEqual(urls["earthquakes"], "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson")
        self.assertEqual(preview["center"], [-15.8, -47.9])
        self.assertIn("-15.8, -47.9", preview["effect"])
        self.assertIn("endereço IP", preview["effect"])
        self.assertIn("nunca é descoberta", preview["effect"])
        self.assertEqual(self.calls, [], "reviewing sends nothing")
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.panel.action(keys), "refresh")
        self.assertIn("USGS", self.panel.summary(keys))

    def test_ships_and_traffic_need_coordinates_but_the_provider_never_receives_them(self):
        review = self.review(layers=["ships", "traffic"])
        preview = review["preview"]
        self.assertEqual(preview["center"], [-15.8, -47.9])
        urls = {item["layer"]: (item["url"], item["extra_url"]) for item in preview["layers"]}
        self.assertEqual(urls["ships"], ("https://meri.digitraffic.fi/api/ais/v1/locations", None))
        self.assertEqual(
            urls["traffic"],
            ("https://tie.digitraffic.fi/api/tms/v1/stations", "https://tie.digitraffic.fi/api/tms/v1/stations/data"),
        )
        self.assertNotIn("os voos recebem", preview["effect"])
        self.assertIn("sem enviar as coordenadas", preview["effect"])
        for source in ("ships", "traffic"):
            self.assertNotIn("{", geo.SOURCES[source]["path"])
        with self.assertRaises(GeoError):
            self.review(layers=["ships"], latitude=None)
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertEqual(sorted(self.panel.status()["layers"]), ["ships", "traffic"])
        self.assertEqual(self.panel.status()["center"], [-15.8, -47.9])

    def test_coordinates_are_only_asked_for_and_sent_with_flights(self):
        review = self.review(layers=["earthquakes"], latitude=None, longitude=None)
        self.assertIsNone(review["preview"]["center"])
        self.assertNotIn("coordenadas", review["preview"]["effect"])
        self.confirm(review)
        self.assertEqual(self.calls, [("earthquakes", None, None)])
        for kwargs in ({"latitude": None}, {"latitude": 91}, {"longitude": -181}, {"latitude": True}, {"latitude": "1"}, {"longitude": float("inf")}):
            with self.assertRaises(GeoError, msg=str(kwargs)):
                self.review(layers=["flights"], **kwargs)
        self.assertEqual(self.review(layers=["flights"], latitude=-15.123456789, longitude=1)["preview"]["center"], [-15.12346, 1.0])

    def test_bad_layer_choices_and_the_review_limit(self):
        for layers in ([], ["outra"], ["flights", "flights"], "flights", ["windy"], None, ["a", "b", "c", "d", "e", "f"], list(geo.LAYER_ORDER) + ["earthquakes"]):
            with self.assertRaises(GeoError, msg=str(layers)):
                self.review(layers=layers)
        with self.assertRaises(GeoError):
            self.panel.prepare("outra", {})
        for _ in range(3):
            self.review()
        with self.assertRaises(GeoError):
            self.review()

    def test_a_single_confirmation_fetches_each_layer_once_and_keeps_data_in_memory(self):
        review = self.review()
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertTrue(receipt.evidence["state_verified"])
        self.assertEqual(self.calls, [("earthquakes", -15.8, -47.9), ("satellites", -15.8, -47.9), ("flights", -15.8, -47.9)])
        status = self.panel.status()
        self.assertEqual(sorted(status["layers"]), ["earthquakes", "flights", "satellites"])
        self.assertEqual(sorted(status["sources"]), sorted(geo.LAYER_ORDER))
        self.assertEqual(status["center"], [-15.8, -47.9])
        self.assertFalse(status["layers"]["flights"]["stale"])
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        self.assertEqual(len(self.calls), 3)

    def test_failures_keep_the_previous_data_and_are_reported(self):
        self.confirm(self.review(layers=["earthquakes", "satellites"]))
        original = self.panel._runner

        def flaky(layer, latitude, longitude, now):
            if layer == "satellites":
                raise ValueError("A fonte excedeu o prazo.")
            return original(layer, latitude, longitude, now)

        self.panel._runner = flaky
        receipt = self.confirm(self.review(layers=["earthquakes", "satellites"]))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("Where the ISS at?", receipt.message)
        self.assertIn("mantidos", receipt.message)
        self.assertEqual(sorted(self.panel.status()["layers"]), ["earthquakes", "satellites"])

        def broken(*args):
            raise OSError("sem rede")

        self.panel._runner = broken
        receipt = self.confirm(self.review(layers=["earthquakes"]))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("Nada foi mantido", receipt.message)
        self.assertEqual(sorted(self.panel.status()["layers"]), ["earthquakes", "satellites"], "old data survives")

    def test_worker_output_that_fails_validation_is_a_failure_not_data(self):
        self.panel._runner = lambda *a: [{"id": "x"}]
        receipt = self.confirm(self.review(layers=["earthquakes"]))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.panel.status()["layers"], {})

    def test_stale_data_is_flagged_and_reset_clears_everything(self):
        self.confirm(self.review(layers=["earthquakes"]))
        self.panel._now = lambda: NOW + geo.STALE_AFTER + 1
        self.assertTrue(self.panel.status()["layers"]["earthquakes"]["stale"])
        review = self.review()
        self.panel.reset()
        self.assertEqual(self.panel.status()["layers"], {})
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        review = self.review()
        self.ticks[0] = 10_000
        self.assertEqual(self.confirm(review).state, EffectState.FAILED, "reviews expire")

    def test_only_one_refresh_at_a_time_and_the_action_must_match(self):
        review = self.review()
        self.panel._busy = True
        self.assertEqual(self.confirm(review).state, EffectState.FAILED)
        self.panel._busy = False
        self.assertEqual(self.calls, [])
        receipt = self.panel(proposal("geo", "outra", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.panel.status()["layers"], {})


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"{}"):
        self.status, self._headers, self._body = status, ({"Content-Type": "application/json"} if headers is None else headers), body

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def read(self, limit):
        return self._body[:limit]


class FakeConnection:
    def __init__(self, response):
        self.response, self.requests, self.closed = response, [], False

    def request(self, method, path, headers=None):
        self.requests.append((method, path, headers))

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


def public(*a, **k):
    return [(0, 0, 0, "", ("93.184.216.34", 443))]


class WorkerTests(OfflineCase):
    def fetch(self, response, host="earthquake.usgs.gov", path="/x", resolve=public):
        connection = FakeConnection(response)
        return geo_worker.fetch_json(host, path, connect=lambda h: connection, resolve=resolve), connection

    def test_a_good_response_is_parsed_with_no_cookies_and_a_closed_connection(self):
        value, connection = self.fetch(FakeResponse(body=b'{"a": 1}'))
        self.assertEqual(value, {"a": 1})
        method, path, headers = connection.requests[0]
        self.assertEqual((method, path), ("GET", "/x"))
        self.assertEqual(headers["Accept-Encoding"], "identity")
        self.assertNotIn("Cookie", headers)
        self.assertTrue(connection.closed)

    def test_only_listed_hosts_and_absolute_paths_are_fetched(self):
        for host, path in (("example.com", "/x"), ("earthquake.usgs.gov.evil.com", "/x"), ("api.adsb.lol", "x"), ("", "/x")):
            with self.assertRaises(ValueError, msg=host + path):
                self.fetch(FakeResponse(), host=host, path=path)

    def test_non_public_dns_answers_are_refused_even_if_mixed(self):
        for answers in (["10.0.0.5"], ["127.0.0.1"], ["93.184.216.34", "192.168.1.1"], ["169.254.169.254"], ["::1"], ["fe80::1"], []):
            resolve = lambda *a, _a=answers, **k: [(0, 0, 0, "", (item, 443)) for item in _a]
            with self.assertRaises(ValueError, msg=str(answers)):
                self.fetch(FakeResponse(), resolve=resolve)

    def test_redirects_errors_encodings_types_size_and_bad_json_are_refused(self):
        for response in (
            FakeResponse(301, {"Location": "https://evil.example/"}), FakeResponse(404), FakeResponse(500),
            FakeResponse(headers={"Content-Type": "application/json", "Content-Encoding": "gzip"}),
            FakeResponse(headers={"Content-Type": "text/html"}), FakeResponse(headers={}),
            FakeResponse(body=b"x" * (geo_worker.MAX_BYTES + 1)), FakeResponse(body=b"nao json"),
        ):
            with self.assertRaises(ValueError):
                self.fetch(response)
        with self.assertRaises(ValueError) as caught:
            self.fetch(FakeResponse(body=b"nao json"))
        self.assertEqual(str(caught.exception), "A resposta não é JSON válido.", "no decoder internals leak")
        self.assertEqual(self.fetch(FakeResponse(headers={"Content-Type": "application/geo+json; charset=utf-8"}, body=b"[1]"))[0], [1])

    def test_digitraffic_needs_gzip_and_only_it_may_use_it_within_a_bounded_expansion(self):
        import gzip

        payload = json.dumps({"features": []}).encode()
        for host in ("meri.digitraffic.fi", "tie.digitraffic.fi"):
            value, connection = self.fetch(
                FakeResponse(headers={"Content-Type": "application/geo+json;charset=UTF-8", "Content-Encoding": "gzip"}, body=gzip.compress(payload)),
                host=host,
            )
            self.assertEqual(value, {"features": []})
            headers = connection.requests[0][2]
            self.assertEqual((headers["Accept-Encoding"], headers["Digitraffic-User"]), ("gzip", "Jarvis3-EarthPanel"))
        plain, _ = self.fetch(FakeResponse(body=payload), host="meri.digitraffic.fi")
        self.assertEqual(plain, {"features": []}, "an uncompressed answer is fine too")
        other, connection = self.fetch(FakeResponse(body=payload), host="earthquake.usgs.gov")
        self.assertEqual(connection.requests[0][2]["Accept-Encoding"], "identity")
        self.assertNotIn("Digitraffic-User", connection.requests[0][2])
        bomb = gzip.compress(b"0" * (geo_worker.MAX_BYTES + 1))
        good = gzip.compress(payload)
        for host, body, encoding in (
            ("earthquake.usgs.gov", good, "gzip"), ("meri.digitraffic.fi", bomb, "gzip"), ("meri.digitraffic.fi", good[:-6], "gzip"),
            ("meri.digitraffic.fi", good + b"junk", "gzip"), ("meri.digitraffic.fi", b"nao e gzip", "gzip"),
            ("meri.digitraffic.fi", good, "br"), ("meri.digitraffic.fi", good, "deflate"),
        ):
            with self.assertRaises(ValueError, msg=f"{host} {encoding} {len(body)}"):
                self.fetch(FakeResponse(headers={"Content-Type": "application/json", "Content-Encoding": encoding}, body=body), host=host)

    def test_urls_come_from_the_table_never_from_the_request(self):
        connection = FakeConnection(FakeResponse(body=json.dumps({"features": [quake()]}).encode()))
        request = {"layer": "earthquakes", "latitude": 0, "longitude": 0, "now": NOW, "url": "https://evil.example/x", "host": "evil.example"}
        contacts = geo_worker.fetch_layer(request, connect=lambda host: connection, resolve=public)
        self.assertEqual(contacts[0]["id"], "q1")
        self.assertEqual(connection.requests[0][1], "/earthquakes/feed/v1.0/summary/all_day.geojson")
        with self.assertRaises(ValueError):
            geo_worker.fetch_layer({**request, "layer": "windy"}, connect=lambda h: connection, resolve=public)

    def test_regional_coordinates_are_validated_in_the_worker_too(self):
        for layer in ("flights", "ships", "traffic"):
            for latitude in (91, True, "1", None, float("nan")):
                with self.assertRaises(ValueError, msg=f"{layer} {latitude}"):
                    geo_worker.fetch_layer({"layer": layer, "latitude": latitude, "longitude": 0, "now": NOW}, connect=lambda h: None, resolve=public)

    def test_ships_and_traffic_use_only_their_fixed_hosts_and_traffic_makes_two_requests(self):
        hosts, paths = [], []
        bodies = {
            "/api/ais/v1/locations": {"features": [vessel()]},
            "/api/tms/v1/stations": {"features": [station()]},
            "/api/tms/v1/stations/data": measurements((23001, [speed()])),
        }

        def connect(host):
            hosts.append(host)
            connection = FakeConnection(FakeResponse())
            original = connection.request

            def request(method, path, headers=None):
                paths.append(path)
                connection.response = FakeResponse(body=json.dumps(bodies[path]).encode())
                original(method, path, headers)

            connection.request = request
            return connection

        request = {"latitude": HELSINKI[0], "longitude": HELSINKI[1]}
        ships = geo_worker.fetch_layer({**request, "layer": "ships", "now": NOW}, connect=connect, resolve=public)
        self.assertEqual(ships[0]["id"], "230123456")
        traffic = geo_worker.fetch_layer({**request, "layer": "traffic", "now": 2_000_000_000.0}, connect=connect, resolve=public)
        self.assertEqual(traffic[0]["id"], "23001")
        self.assertEqual(hosts, ["meri.digitraffic.fi", "tie.digitraffic.fi", "tie.digitraffic.fi"])
        self.assertEqual(paths, ["/api/ais/v1/locations", "/api/tms/v1/stations", "/api/tms/v1/stations/data"])

    def test_a_real_worker_process_reports_validation_errors_without_touching_the_network(self):
        with self.assertRaises(ValueError) as caught:
            geo.geo_runner.run_layer("flights", 999, 0, NOW)
        self.assertIn("fora do intervalo", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            geo.geo_runner.run_layer("windy", 0, 0, NOW)
        self.assertIn("inválida", str(caught.exception))
