import json
import struct

from jarvis_core import geo, geo_image, geo_worker
from jarvis_core.geo import GeoError, GeoPanel, parse_contacts, validate_contacts
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal
from test_geo import HELSINKI, NOW, FakeConnection, FakeResponse, public


def jpeg(width=640, height=480, marker=0xC0):
    return (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        + bytes([0xFF, marker]) + b"\x00\x11\x08" + struct.pack(">HH", height, width) + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
        + b"\xff\xda\x00\x02" + b"\xff\xd9"
    )


def png(width=320, height=200):
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00" + b"\x00" * 8


def camera(identity="C0450701", name="Tie 4 Helsinki", lon=24.9, lat=60.2, status="GATHERING", presets=None, updated="2027-01-15T07:59:00Z"):
    if presets is None:
        presets = [{"id": identity, "inCollection": True}]
    return {
        "geometry": {"coordinates": [lon, lat, 0]},
        "properties": {"id": "C01503", "name": name, "collectionStatus": status, "presets": presets, "dataUpdatedTime": updated},
    }


LATER = 2_000_000_000.0


class ImageInfoTests(OfflineCase):
    def test_jpeg_and_png_headers_give_mime_and_size_without_decoding(self):
        self.assertEqual(geo_image.image_info(jpeg(640, 480)), ("image/jpeg", 640, 480))
        self.assertEqual(geo_image.image_info(jpeg(10, 20, marker=0xC2)), ("image/jpeg", 10, 20))
        self.assertEqual(geo_image.image_info(png(320, 200)), ("image/png", 320, 200))

    def test_everything_else_is_refused(self):
        too_many = jpeg(4096, 4096)
        for bad in (
            b"", b"GIF89a" + b"\x00" * 30, b"<html>" + b"x" * 40, jpeg(0, 10), jpeg(4097, 10), png(10, 5000), too_many,
            jpeg()[:20], b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 30, png()[:12], "texto", None,
            jpeg() + b"\x00" * geo_image.MAX_IMAGE_BYTES,
        ):
            with self.assertRaises(ValueError, msg=repr(bad)[:40]):
                geo_image.image_info(bad)

    def test_the_image_path_comes_only_from_a_valid_camera_id(self):
        self.assertEqual(geo_image.image_path("C0450701"), "/C0450701.jpg")
        for bad in ("c0450701", "C045070", "C04507011", "../C0450701", "C0450701.jpg", "C0450701/x", "", None, 5):
            with self.assertRaises(ValueError, msg=str(bad)):
                geo_image.image_path(bad)


class CameraParseTests(OfflineCase):
    def test_cameras_use_the_preset_id_are_cut_to_the_radius_and_skip_inactive(self):
        features = [
            camera("C0000002", lon=26.0, lat=60.5), camera("C0000001"), camera("C0000003", lon=-47.9, lat=-15.8),
            camera("C0000004", status="REMOVED_PERMANENTLY"), camera("C0000005", presets=[{"id": "x", "inCollection": True}]),
            camera("C0000006", presets=[{"id": "C0000006", "inCollection": False}]), "lixo",
        ]
        result = parse_contacts("cameras", {"features": features}, LATER, center=HELSINKI)
        self.assertEqual([c["id"] for c in result], ["C0000001", "C0000002"])
        self.assertEqual((result[0]["layer"], result[0]["source"], result[0]["label"]), ("cameras", "Fintraffic câmeras", "Tie 4 Helsinki"))
        self.assertIn("somente sob revisão", result[0]["detail"])
        self.assertEqual(validate_contacts("cameras", result, LATER, HELSINKI), result)
        with self.assertRaises(ValueError):
            validate_contacts("cameras", result, LATER, (-15.8, -47.9))

    def test_a_catalog_with_no_valid_camera_is_an_error(self):
        with self.assertRaises(ValueError):
            parse_contacts("cameras", {"features": [camera(status="X")]}, LATER, center=HELSINKI)


class ImagePanelTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.ticks, self.image_calls, self.data = [0.0], [], jpeg()
        ids = ["C0000001", "C0000002", "C0000003", "C0000004", "C0000005", "C0000006"]

        def runner(layer, latitude, longitude, now):
            return parse_contacts(
                "cameras", {"features": [camera(identity) for identity in ids]}, now, center=(latitude, longitude)
            )

        def image_runner(identity):
            self.image_calls.append(identity)
            if isinstance(self.data, Exception):
                raise self.data
            return self.data

        self.panel = GeoPanel(clock=lambda: self.ticks[0], now=lambda: LATER, runner=runner, image_runner=image_runner)
        self.confirm(self.panel.prepare("refresh", {"layers": ["cameras"], "latitude": 60.17, "longitude": 24.94}))

    def confirm(self, review):
        return self.panel(proposal("geo", "refresh", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))

    def ask(self, identity="C0000001"):
        return self.panel.prepare("image", {"camera_id": identity})

    def test_the_cameras_catalog_alone_downloads_no_image(self):
        self.assertEqual(len(self.panel.status()["layers"]["cameras"]["contacts"]), 6)
        self.assertEqual((self.image_calls, self.panel.status()["images"]), ([], {}))

    def test_only_a_listed_camera_can_be_reviewed_and_the_review_shows_the_exact_address(self):
        for bad in ("C9999999", "../x", None, 5, "", "c0000001"):
            with self.assertRaises(GeoError, msg=str(bad)):
                self.ask(bad)
        with self.assertRaises(GeoError):
            self.panel.prepare("image", {})
        review = self.ask()
        item = review["preview"]["layers"][0]
        self.assertEqual(item["url"], "https://weathercam.digitraffic.fi/C0000001.jpg")
        self.assertIn("2 MiB", review["preview"]["effect"])
        self.assertIn("endereço IP", review["preview"]["effect"])
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.panel.action(keys), "refresh")
        self.assertIn("C0000001", self.panel.summary(keys))
        self.assertEqual(self.image_calls, [], "reviewing sends nothing")

    def test_confirmation_fetches_one_image_once_and_keeps_it_in_memory_only(self):
        review = self.ask()
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertTrue(receipt.evidence["state_verified"])
        self.assertEqual(self.image_calls, ["C0000001"])
        self.assertEqual(self.confirm(review).state, EffectState.FAILED, "one use")
        self.assertEqual(len(self.image_calls), 1)
        info = self.panel.status()["images"]["C0000001"]
        self.assertEqual((info["mime"], info["width"], info["height"]), ("image/jpeg", 640, 480))
        shown = self.panel.image("C0000001")
        self.assertEqual(shown["mime"], "image/jpeg")
        import base64
        self.assertEqual(base64.b64decode(shown["base64"]), self.data)
        self.assertNotIn("base64", json.dumps(self.panel.status()), "status never carries image bytes")
        with self.assertRaises(GeoError):
            self.panel.image("C0000002")
        self.panel.reset()
        self.assertEqual(self.panel.status()["images"], {})

    def test_invalid_bytes_and_failures_keep_nothing(self):
        for value in (b"<html>nope</html>" * 4, jpeg(5000, 10), OSError("sem rede"), ValueError("A fonte excedeu o prazo.")):
            self.data = value
            receipt = self.confirm(self.ask())
            self.assertEqual(receipt.state, EffectState.FAILED, str(value)[:30])
            self.assertIn("Nada foi mantido", receipt.message)
            self.assertEqual(self.panel.status()["images"], {})

    def test_at_most_four_images_are_kept_oldest_first(self):
        for number in range(1, 6):
            self.assertEqual(self.confirm(self.ask(f"C000000{number}")).state, EffectState.CONFIRMED)
        self.assertEqual(sorted(self.panel.status()["images"]), ["C0000002", "C0000003", "C0000004", "C0000005"])

    def test_a_refreshed_review_still_cannot_be_forged_into_another_camera(self):
        review = self.ask("C0000001")
        forged = {"request_id": review["request_id"], "payload_hash": "0" * 64}
        with self.assertRaises(ValueError):
            self.panel.action(forged)
        self.assertEqual(
            self.panel(proposal("geo", "refresh", forged)).state, EffectState.FAILED
        )
        self.assertEqual(self.image_calls, [])


class ImageWorkerTests(OfflineCase):
    def fetch(self, response, identity="C0450701", resolve=public):
        connection = FakeConnection(response)
        hosts = []

        def connect(host):
            hosts.append(host)
            return connection

        return geo_worker.fetch_image(identity, connect=connect, resolve=resolve), connection, hosts

    def test_a_good_image_is_fetched_from_the_fixed_host_and_path(self):
        data = jpeg()
        body, connection, hosts = self.fetch(FakeResponse(headers={"Content-Type": "image/jpeg"}, body=data))
        self.assertEqual(body, data)
        self.assertEqual(hosts, ["weathercam.digitraffic.fi"])
        self.assertEqual(connection.requests[0][1], "/C0450701.jpg")
        self.assertEqual(connection.requests[0][2]["Accept-Encoding"], "identity")
        self.assertTrue(connection.closed)

    def test_wrong_ids_types_sizes_redirects_signatures_and_dns_are_refused(self):
        for identity in ("../x", "C1", None):
            with self.assertRaises(ValueError, msg=str(identity)):
                self.fetch(FakeResponse(headers={"Content-Type": "image/jpeg"}, body=jpeg()), identity)
        for response in (
            FakeResponse(301, {"Location": "https://evil.example/"}), FakeResponse(404),
            FakeResponse(headers={"Content-Type": "text/html"}, body=jpeg()),
            FakeResponse(headers={"Content-Type": "image/svg+xml"}, body=jpeg()),
            FakeResponse(headers={"Content-Type": "image/jpeg", "Content-Encoding": "gzip"}, body=jpeg()),
            FakeResponse(headers={"Content-Type": "image/jpeg"}, body=b"x" * (geo_image.MAX_IMAGE_BYTES + 1)),
            FakeResponse(headers={"Content-Type": "image/jpeg"}, body=b"<html>not an image at all</html>"),
            FakeResponse(headers={"Content-Type": "image/jpeg"}, body=jpeg(9000, 9000)),
        ):
            with self.assertRaises(ValueError):
                self.fetch(response)
        private = lambda *a, **k: [(0, 0, 0, "", ("10.0.0.5", 443))]
        with self.assertRaises(ValueError):
            self.fetch(FakeResponse(headers={"Content-Type": "image/jpeg"}, body=jpeg()), resolve=private)

    def test_json_fetching_still_refuses_the_image_host(self):
        with self.assertRaises(ValueError):
            geo_worker.fetch_json("weathercam.digitraffic.fi", "/C0450701.jpg", connect=lambda h: None, resolve=public)

    def test_a_real_worker_process_refuses_a_bad_camera_id_without_the_network(self):
        with self.assertRaises(ValueError) as caught:
            geo.geo_runner.run_image("../etc/passwd")
        self.assertIn("inválida", str(caught.exception))


BAY = (37.77, -122.42)


def caltrans(index="1", slug="d4-sf-101", name="US-101 at Market", lat="37.78", lon="-122.41", service="true", url=None, epoch="1999999000"):
    url = url or f"https://cwwp2.dot.ca.gov/data/d4/cctv/image/{slug}/{slug}.jpg"
    return {
        "cctv": {
            "index": index, "inService": service,
            "location": {"latitude": lat, "longitude": lon, "locationName": name},
            "imageData": {"static": {"currentImageURL": url}},
            "recordTimestamp": {"recordEpoch": epoch},
        }
    }


class CaltransTests(OfflineCase):
    def test_target_and_id_only_come_from_reviewed_shapes(self):
        self.assertEqual(geo_image.image_target("C0450701"), ("weathercam.digitraffic.fi", "/C0450701.jpg"))
        self.assertEqual(
            geo_image.image_target("d4-sf-101/d4-sf-101"), ("cwwp2.dot.ca.gov", "/data/d4/cctv/image/d4-sf-101/d4-sf-101.jpg")
        )
        for bad in ("../x/y", "a/b/c", "A/b", "a/", "/b", "a b/c", "a/../b", None, 7, "x" * 90 + "/y"):
            with self.assertRaises(ValueError, msg=str(bad)):
                geo_image.image_target(bad)
        ok = "https://cwwp2.dot.ca.gov/data/d4/cctv/image/a-1/a-1.jpg"
        self.assertEqual(geo_image.caltrans_id(ok), "a-1/a-1")
        for bad in (
            ok.replace("https", "http"), ok.replace("cwwp2.dot.ca.gov", "evil.example"), ok + "?x=1", ok + "#f",
            ok.replace("cwwp2", "u:p@cwwp2"), ok.replace(".dot.ca.gov", ".dot.ca.gov:8443"), ok.replace("a-1.jpg", "a-1.png"),
            ok.replace("/d4/", "/d5/"), "https://cwwp2.dot.ca.gov.evil.example/data/d4/cctv/image/a/a.jpg", None, 5,
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                geo_image.caltrans_id(bad)

    def test_the_catalog_is_normalized_cut_to_the_radius_and_skips_inactive(self):
        rows = [
            caltrans("1", "d4-a"), caltrans("2", "d4-b", lat="38.5", lon="-121.5"), caltrans("3", "d4-c", lat="34.0", lon="-118.2"),
            caltrans("4", "d4-d", service="false"), caltrans("5", "d4-e", url="https://evil.example/x.jpg"),
            caltrans("6", "d4-f", lat="abc"), caltrans("7", "d4-g", epoch="9999999999"), "lixo",
        ]
        result = parse_contacts("cameras_ca", {"data": rows}, LATER, center=BAY)
        self.assertEqual([c["id"] for c in result], ["d4-a/d4-a", "d4-b/d4-b"], "nearest first; far, inactive and malformed omitted")
        self.assertEqual((result[0]["layer"], result[0]["source"], result[0]["label"]), ("cameras_ca", "Caltrans D4 câmeras", "US-101 at Market"))
        self.assertEqual(validate_contacts("cameras_ca", result, LATER, BAY), result)
        with self.assertRaises(ValueError):
            parse_contacts("cameras_ca", {"data": "x"}, LATER, center=BAY)
        with self.assertRaises(ValueError):
            parse_contacts("cameras_ca", {"data": [caltrans(service="false")]}, LATER, center=BAY)

    def test_an_image_review_for_a_caltrans_camera_names_the_caltrans_host(self):
        panel = GeoPanel(
            clock=lambda: 0.0, now=lambda: LATER,
            runner=lambda layer, lat, lon, now: parse_contacts("cameras_ca", {"data": [caltrans()]}, now, center=(lat, lon)),
            image_runner=lambda identity: jpeg(),
        )
        review = panel.prepare("refresh", {"layers": ["cameras_ca"], "latitude": 37.77, "longitude": -122.42})
        self.assertEqual(review["preview"]["layers"][0]["host"], "cwwp2.dot.ca.gov")
        panel(proposal("geo", "refresh", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))
        image = panel.prepare("image", {"camera_id": "d4-sf-101/d4-sf-101"})
        item = image["preview"]["layers"][0]
        self.assertEqual(item["url"], "https://cwwp2.dot.ca.gov/data/d4/cctv/image/d4-sf-101/d4-sf-101.jpg")
        self.assertEqual((item["host"], item["layer"], item["source"]), ("cwwp2.dot.ca.gov", "cameras_ca", "Caltrans D4 câmeras"))
        with self.assertRaises(GeoError):
            panel.prepare("image", {"camera_id": "d4-other/d4-other"})
        receipt = panel(proposal("geo", "refresh", {"request_id": image["request_id"], "payload_hash": image["payload_hash"]}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertIn("d4-sf-101/d4-sf-101", panel.status()["images"])

    def test_the_worker_fetches_the_caltrans_image_from_its_fixed_host(self):
        hosts = []
        connection = FakeConnection(FakeResponse(headers={"Content-Type": "image/jpeg"}, body=jpeg()))

        def connect(host):
            hosts.append(host)
            return connection

        body = geo_worker.fetch_image("d4-sf-101/d4-sf-101", connect=connect, resolve=public)
        self.assertEqual((hosts, connection.requests[0][1]), (["cwwp2.dot.ca.gov"], "/data/d4/cctv/image/d4-sf-101/d4-sf-101.jpg"))
        self.assertEqual(body, jpeg())
        with self.assertRaises(ValueError):
            geo_worker.fetch_image("../../etc/passwd", connect=connect, resolve=public)
