"""Official open-data camera layers: Singapore (LTA) and London (TfL JamCams).

The record shapes below are trimmed copies of the real provider answers. Nothing here touches
the network: the worker runs against fake connections.
"""

import gzip

from jarvis_core import geo_image, geo_worker
from jarvis_core.geo import CAMERA_LAYERS, GeoPanel, parse_contacts, validate_contacts
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal
from test_geo import FakeConnection, FakeResponse, public
from test_geo_cameras import jpeg

LATER = 2_000_000_000.0
SINGAPORE = (1.35, 103.82)
LONDON = (51.5, -0.12)
UUID = "26623156-9819-4c03-9fd8-a90407b12226"
SG_URL = f"https://images.data.gov.sg/api/traffic-images/2026/11/{UUID}.jpg"
TFL_URL = "https://s3-eu-west-1.amazonaws.com/jamcams.tfl.gov.uk/00002.00865.jpg"


def sg_row(number="2701", lat=1.447, lon=103.77, url=SG_URL, stamp="2033-05-18T03:00:00+08:00"):
    return {
        "timestamp": stamp,
        "image": url,
        "location": {"latitude": lat, "longitude": lon},
        "camera_id": number,
        "image_metadata": {"height": 1080, "width": 1920, "md5": "x"},
    }


def sg_payload(*rows):
    return {"items": [{"timestamp": "2033-05-18T03:00:00+08:00", "cameras": list(rows)}]}


def tfl_row(
    name="A406 Billet Upass E",
    lat=51.6,
    lon=-0.01,
    url=TFL_URL,
    available="true",
    ident="00002.00865",
):
    return {
        "id": "JamCams_" + ident,
        "commonName": name,
        "lat": lat,
        "lon": lon,
        "placeType": "JamCam",
        "additionalProperties": [
            {"key": "available", "value": available, "modified": "2033-05-17T14:46:23.567Z"},
            {"key": "imageUrl", "value": url, "modified": "2033-05-17T14:46:23.567Z"},
            {"key": "view", "value": "West", "modified": "2033-05-17T14:46:23.567Z"},
        ],
    }


class IdentityTests(OfflineCase):
    def test_every_new_target_is_derived_from_a_validated_id(self):
        self.assertEqual(
            geo_image.image_target("sg/2026/11/" + UUID),
            ("images.data.gov.sg", f"/api/traffic-images/2026/11/{UUID}.jpg"),
        )
        self.assertEqual(
            geo_image.image_target("tfl/00002.00865"),
            ("s3-eu-west-1.amazonaws.com", "/jamcams.tfl.gov.uk/00002.00865.jpg"),
        )
        for bad in (
            "sg/2026/11/../x",
            "sg/26/11/" + UUID,
            "sg/2026/11/" + UUID.upper(),
            "sg/2026/11/x",
            "sg/2026/11/" + UUID + ".jpg",
            "tfl/0002.00865",
            "tfl/00002.00865/x",
            "tfl/../00002.00865",
            "tfl/00002.00865.jpg",
            "TFL/00002.00865",
        ):
            with self.assertRaises(ValueError, msg=bad):
                geo_image.image_target(bad)

    def test_provider_urls_must_be_the_exact_https_still_image_address(self):
        self.assertEqual(geo_image.singapore_id(SG_URL), "sg/2026/11/" + UUID)
        self.assertEqual(geo_image.tfl_id(TFL_URL), "tfl/00002.00865")
        for convert, good in ((geo_image.singapore_id, SG_URL), (geo_image.tfl_id, TFL_URL)):
            host = good.split("/")[2]
            for bad in (
                good.replace("https", "http"),
                good + "?x=1",
                good + "#f",
                good.replace(host, "u:p@" + host),
                good.replace(host, host + ":8443"),
                good.replace(host, "evil.example"),
                good.replace(host, host + ".evil.example"),
                good.replace(".jpg", ".png"),
                None,
                5,
                "x" * 400,
            ):
                with self.assertRaises(ValueError, msg=str(bad)):
                    convert(bad)
        other_bucket = TFL_URL.replace("jamcams.tfl.gov.uk", "another-bucket")
        with self.assertRaises(
            ValueError, msg="the S3 host is shared: only the TfL bucket is accepted"
        ):
            geo_image.tfl_id(other_bucket)


class ParseTests(OfflineCase):
    def test_singapore_cameras_are_normalized_and_malformed_rows_are_omitted(self):
        rows = [
            sg_row("2701"),
            sg_row("2702", lat=51.5, lon=0.0),
            sg_row("2703", url="https://evil.example/x.jpg"),
            sg_row("2704", lat="abc"),
            sg_row("2705", stamp="2099-01-01T00:00:00+08:00"),
            "lixo",
        ]
        result = parse_contacts("cameras_sg", sg_payload(*rows), LATER, center=SINGAPORE)
        self.assertEqual([c["id"] for c in result], ["sg/2026/11/" + UUID])
        self.assertEqual(
            (result[0]["layer"], result[0]["label"], result[0]["source"]),
            ("cameras_sg", "Câmera 2701 · Singapura", "LTA Singapura câmeras"),
        )
        self.assertEqual(validate_contacts("cameras_sg", result, LATER, SINGAPORE), result)
        for bad in ({"items": []}, {"items": "x"}, {"items": [{"cameras": "x"}]}, {}):
            with self.assertRaises(ValueError, msg=str(bad)):
                parse_contacts("cameras_sg", bad, LATER, center=SINGAPORE)
        with self.assertRaises(ValueError):
            parse_contacts(
                "cameras_sg",
                sg_payload(sg_row(url="https://evil.example/x.jpg")),
                LATER,
                center=SINGAPORE,
            )

    def test_london_accepts_the_bare_array_and_skips_unavailable_or_foreign_images(self):
        rows = [
            tfl_row(),
            tfl_row("Longe", lat=40.0, lon=-3.7, ident="00003.00001"),
            tfl_row("Fora do ar", available="false", ident="00004.00001"),
            tfl_row(
                "Outro bucket",
                url=TFL_URL.replace("jamcams.tfl.gov.uk", "outro"),
                ident="00005.00001",
            ),
            {"commonName": "sem campos"},
            "lixo",
        ]
        result = parse_contacts("cameras_uk", rows, LATER, center=(51.55, -0.05))
        self.assertEqual([c["id"] for c in result], ["tfl/00002.00865"])
        self.assertEqual((result[0]["layer"], result[0]["source"]), ("cameras_uk", "TfL JamCams"))
        self.assertIn("não a da imagem", result[0]["detail"])
        self.assertEqual(validate_contacts("cameras_uk", result, LATER, (51.55, -0.05)), result)
        with self.assertRaises(ValueError):
            parse_contacts("cameras_uk", [tfl_row(available="false")], LATER, center=LONDON)
        with self.assertRaises(ValueError):
            parse_contacts("cameras_uk", "texto", LATER, center=LONDON)

    def test_the_new_layers_are_regional_camera_layers_cut_at_the_radius(self):
        from jarvis_core import geo

        for layer in ("cameras_sg", "cameras_uk"):
            self.assertIn(layer, CAMERA_LAYERS)
            self.assertIn(layer, geo.REGIONAL)
            self.assertIn(layer, geo.LOCAL_FILTER)
            self.assertIn(layer, geo.LAYER_ORDER)
            with self.assertRaises(ValueError):
                parse_contacts(layer, sg_payload() if layer == "cameras_sg" else [], LATER)


class PanelTests(OfflineCase):
    def panel(self, layer, payload, center, image=None):
        return GeoPanel(
            clock=lambda: 0.0,
            now=lambda: LATER,
            runner=lambda name, lat, lon, now: parse_contacts(
                name, payload, now, center=(lat, lon)
            ),
            image_runner=lambda identity: image or jpeg(),
        ), center

    def review_image(self, layer, payload, center, camera_id, host):
        panel, (lat, lon) = self.panel(layer, payload, center)
        first = panel.prepare("refresh", {"layers": [layer], "latitude": lat, "longitude": lon})
        panel(proposal("geo", "refresh", {k: first[k] for k in ("request_id", "payload_hash")}))
        second = panel.prepare("image", {"camera_id": camera_id})
        item = second["preview"]["layers"][0]
        self.assertEqual((item["host"], item["layer"]), (host, layer))
        with self.assertRaises(ValueError):
            panel.prepare("image", {"camera_id": "tfl/99999.99999"})
        receipt = panel(
            proposal("geo", "refresh", {k: second[k] for k in ("request_id", "payload_hash")})
        )
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertIn(camera_id, panel.status()["images"])
        return item

    def test_a_singapore_image_review_names_the_exact_address_and_host(self):
        item = self.review_image(
            "cameras_sg",
            sg_payload(sg_row()),
            (1.35, 103.82),
            "sg/2026/11/" + UUID,
            "images.data.gov.sg",
        )
        self.assertEqual(item["url"], SG_URL)

    def test_a_london_image_review_names_the_exact_address_and_host(self):
        item = self.review_image(
            "cameras_uk",
            [tfl_row()],
            (51.55, -0.05),
            "tfl/00002.00865",
            "s3-eu-west-1.amazonaws.com",
        )
        self.assertEqual(item["url"], TFL_URL)


class WorkerTests(OfflineCase):
    def test_london_catalog_asks_for_gzip_and_does_not_send_the_digitraffic_header(self):
        from jarvis_core import geo

        body = gzip.compress(b"[]")
        response = FakeResponse(
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"}, body=body
        )
        connection = FakeConnection(response)
        geo_worker.fetch_json(
            geo.SOURCES["cameras_uk"]["host"],
            "/Place/Type/JamCam",
            connect=lambda host: connection,
            resolve=public,
        )
        headers = connection.requests[0][2]
        self.assertEqual(headers["Accept-Encoding"], "gzip")
        self.assertNotIn("Digitraffic-User", headers)

    def test_singapore_serves_octet_stream_and_only_that_host_may(self):
        octet = FakeResponse(headers={"Content-Type": "application/octet-stream"}, body=jpeg())
        connection = FakeConnection(octet)
        body = geo_worker.fetch_image(
            "sg/2026/11/" + UUID, connect=lambda h: connection, resolve=public
        )
        self.assertEqual(body, jpeg())
        self.assertEqual(connection.requests[0][1], f"/api/traffic-images/2026/11/{UUID}.jpg")
        for camera in ("tfl/00002.00865", "C0450701", "d4-sf-101/d4-sf-101"):
            with self.assertRaises(ValueError, msg=camera):
                geo_worker.fetch_image(
                    camera, connect=lambda h: FakeConnection(octet), resolve=public
                )

    def test_octet_stream_that_is_not_an_image_is_still_refused(self):
        page = FakeResponse(
            headers={"Content-Type": "application/octet-stream"}, body=b"<html>" + b"x" * 64
        )
        with self.assertRaises(ValueError):
            geo_worker.fetch_image(
                "sg/2026/11/" + UUID, connect=lambda h: FakeConnection(page), resolve=public
            )

    def test_london_image_comes_from_the_tfl_bucket_path_only(self):
        connection = FakeConnection(
            FakeResponse(headers={"Content-Type": "image/jpeg"}, body=jpeg())
        )
        hosts = []

        def connect(host):
            hosts.append(host)
            return connection

        geo_worker.fetch_image("tfl/00002.00865", connect=connect, resolve=public)
        self.assertEqual(hosts, ["s3-eu-west-1.amazonaws.com"])
        self.assertEqual(connection.requests[0][1], "/jamcams.tfl.gov.uk/00002.00865.jpg")

    def test_json_fetching_never_reaches_the_shared_s3_or_image_hosts(self):
        for host in ("s3-eu-west-1.amazonaws.com", "images.data.gov.sg"):
            with self.assertRaises(ValueError, msg=host):
                geo_worker.fetch_json(
                    host, "/x", connect=lambda h: FakeConnection(FakeResponse()), resolve=public
                )
