"""The bounded HTTPS download behind "baixar modelo GGUF": no network, fake connections only."""

import http.client
import threading

from jarvis_core.gguf_download import (
    MAX_REDIRECTS,
    DownloadError,
    download,
    file_name,
    parse_url,
)
from regression_helpers import OfflineCase

PUBLIC = "93.184.216.34"
HF = "https://huggingface.co/org/repo/resolve/main/model.gguf"
CDN_URL = "https://us.aws.cdn.hf.co/xet-bridge-us/abc/def?user_id=public&sig=SECRET"


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"", fail_after=None):
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._body, self._fail_after, self._sent = body, fail_after, 0

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, size=-1):
        if self._fail_after is not None and self._sent >= self._fail_after:
            raise http.client.IncompleteRead(b"")
        chunk = self._body[self._sent : self._sent + size]
        self._sent += len(chunk)
        return chunk


class FakeConnection:
    def __init__(self, log, host, routes):
        self.log, self.host, self.routes, self.closed = log, host, routes, False

    def request(self, method, target, headers=None):
        self.log.append((self.host, method, target, dict(headers or {})))
        self.response = self.routes[(self.host, target)]
        if isinstance(self.response, Exception):
            raise self.response

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class Network:
    """Routes ``(host, target) -> FakeResponse`` plus the DNS answers per host."""

    def __init__(self, routes, dns=None):
        self.routes, self.dns, self.log, self.connected = routes, dns or {}, [], []

    def connect(self, host):
        self.connected.append(host)
        return FakeConnection(self.log, host, self.routes)

    def resolve(self, host, port, type=None):
        answer = self.dns.get(host, PUBLIC)
        if isinstance(answer, Exception):
            raise answer
        return [(0, 0, 0, "", (answer, 443))]


def redirect(location, status=302):
    return FakeResponse(status, {"Location": location})


def run(network, url=HF, *, max_size=1 << 20, cancel=None, write=None, on_start=None, **options):
    received = []
    result = download(
        url,
        write or received.append,
        cancel=cancel or threading.Event(),
        max_size=max_size,
        on_start=on_start,
        connect=network.connect,
        resolve=network.resolve,
        **options,
    )
    return result, b"".join(received)


class UrlTests(OfflineCase):
    def test_a_plain_https_address_is_split_into_host_target_and_path(self):
        self.assertEqual(
            parse_url(" " + HF + " "),
            (
                "huggingface.co",
                "/org/repo/resolve/main/model.gguf",
                "/org/repo/resolve/main/model.gguf",
            ),
        )
        host, target, path = parse_url(CDN_URL)
        self.assertEqual((host, path), ("us.aws.cdn.hf.co", "/xet-bridge-us/abc/def"))
        self.assertEqual(target, "/xet-bridge-us/abc/def?user_id=public&sig=SECRET")
        self.assertEqual(parse_url("https://Example.COM:443")[0:2], ("example.com", "/"))

    def test_everything_that_is_not_a_plain_public_https_name_is_refused(self):
        for bad in (
            "http://huggingface.co/a.gguf",
            "ftp://huggingface.co/a.gguf",
            "huggingface.co/a.gguf",
            "https://user:pw@huggingface.co/a.gguf",
            "https://user@huggingface.co/a.gguf",
            "https://huggingface.co:8443/a.gguf",
            "https://huggingface.co/a.gguf#x",
            "https://127.0.0.1/a.gguf",
            "https://[::1]/a.gguf",
            "https://10.0.0.1/a.gguf",
            "https://localhost/a.gguf",
            "https://exa mple.com/a",
            "https://example.com/a b",
            "https://example.com/a\nb",
            "https:///a.gguf",
            "https://-bad.example.com/a",
            "https://" + "a" * 70 + ".example.com/a",
            "https://example.com/" + "a" * 2100,
            "",
            "   ",
            None,
            5,
            b"https://example.com/a",
        ):
            with self.assertRaises(DownloadError, msg=str(bad)[:40]):
                parse_url(bad)

    def test_the_file_name_comes_from_the_last_path_segment_without_the_query(self):
        self.assertEqual(file_name(HF), "model.gguf")
        self.assertEqual(file_name("https://x.example.com/a/b%20c.gguf?download=true"), "b c.gguf")
        self.assertEqual(file_name("https://x.example.com/"), "")


class DownloadTests(OfflineCase):
    def routes(self, body=b"x" * 5000, **headers):
        return {
            ("huggingface.co", "/org/repo/resolve/main/model.gguf"): FakeResponse(
                200, {"Content-Length": str(len(body)), **headers}, body
            )
        }

    def test_a_direct_download_streams_every_byte_and_sends_no_identity(self):
        network = Network(self.routes())
        result, data = run(network, chunk=1000)
        self.assertEqual(
            (result, data), ({"size": 5000, "host": "huggingface.co", "hops": 0}, b"x" * 5000)
        )
        host, method, target, headers = network.log[0]
        self.assertEqual((host, method), ("huggingface.co", "GET"))
        self.assertEqual(headers["Accept-Encoding"], "identity")
        for forbidden in ("Cookie", "Authorization", "Referer", "Range", "Origin"):
            self.assertNotIn(forbidden, headers)

    def test_the_real_hugging_face_chain_is_followed_and_the_final_host_is_reported(self):
        network = Network(
            {
                ("huggingface.co", "/ggml-org/models/resolve/main/m.gguf"): redirect(
                    "/ggml-org/models-moved/resolve/main/m.gguf", 307
                ),
                ("huggingface.co", "/ggml-org/models-moved/resolve/main/m.gguf"): redirect(CDN_URL),
                (
                    "us.aws.cdn.hf.co",
                    "/xet-bridge-us/abc/def?user_id=public&sig=SECRET",
                ): FakeResponse(200, {"Content-Length": "4"}, b"GGUF"),
            }
        )
        seen = []
        result, data = run(
            network,
            "https://huggingface.co/ggml-org/models/resolve/main/m.gguf",
            on_start=lambda total, host: seen.append((total, host)),
        )
        self.assertEqual((result["host"], result["hops"], data), ("us.aws.cdn.hf.co", 2, b"GGUF"))
        self.assertEqual(seen, [(4, "us.aws.cdn.hf.co")])
        self.assertEqual(
            network.connected, ["huggingface.co", "huggingface.co", "us.aws.cdn.hf.co"]
        )
        self.assertTrue(all("Authorization" not in item[3] for item in network.log))

    def test_too_many_redirects_and_redirects_without_a_target_are_refused(self):
        routes = {
            ("a.example.com", f"/{i}"): redirect(f"/{i + 1}") for i in range(MAX_REDIRECTS + 3)
        }
        with self.assertRaisesRegex(DownloadError, "Redirecionamentos demais"):
            run(Network(routes), "https://a.example.com/0")
        with self.assertRaises(DownloadError):
            run(Network({("a.example.com", "/"): FakeResponse(302)}), "https://a.example.com/")
        ok = {("a.example.com", f"/{i}"): redirect(f"/{i + 1}") for i in range(MAX_REDIRECTS)}
        ok[("a.example.com", f"/{MAX_REDIRECTS}")] = FakeResponse(
            200, {"Content-Length": "1"}, b"x"
        )
        self.assertEqual(run(Network(ok), "https://a.example.com/0")[0]["hops"], MAX_REDIRECTS)

    def test_a_redirect_to_an_unsafe_address_is_refused_without_connecting(self):
        for location in (
            "http://cdn.example.com/f",
            "https://user:pw@cdn.example.com/f",
            "https://cdn.example.com:8443/f",
            "https://127.0.0.1/f",
            "https://cdn.example.com/f#x",
            "ftp://cdn.example.com/f",
            "//evil/",
        ):
            network = Network({("a.example.com", "/"): redirect(location)})
            with self.assertRaises(DownloadError, msg=location):
                run(network, "https://a.example.com/")
            self.assertEqual(network.connected, ["a.example.com"], location)

    def test_a_host_that_resolves_to_a_private_or_mixed_answer_is_blocked_on_every_hop(self):
        network = Network({}, dns={"a.example.com": "10.0.0.5"})
        with self.assertRaisesRegex(DownloadError, "não público"):
            run(network, "https://a.example.com/")
        self.assertEqual(network.connected, [])
        for private in (
            "127.0.0.1",
            "169.254.169.254",
            "192.168.1.1",
            "::1",
            "fe80::1",
            "100.64.0.1",
        ):
            network = Network({}, dns={"a.example.com": private})
            with self.assertRaises(DownloadError, msg=private):
                run(network, "https://a.example.com/")
            self.assertEqual(network.connected, [], private)
        hop = Network(
            {("a.example.com", "/"): redirect("https://rebind.example.com/f")},
            dns={"rebind.example.com": "192.168.0.10"},
        )
        with self.assertRaisesRegex(DownloadError, "não público"):
            run(hop, "https://a.example.com/")
        self.assertEqual(hop.connected, ["a.example.com"])

    def test_dns_failure_is_a_short_message(self):
        network = Network({}, dns={"a.example.com": OSError("nxdomain secret.internal")})
        with self.assertRaises(DownloadError) as caught:
            run(network, "https://a.example.com/")
        self.assertNotIn("secret", str(caught.exception))

    def test_http_errors_say_what_happened_and_a_login_hint_for_401_and_403(self):
        for status, hint in ((404, False), (500, False), (401, True), (403, True)):
            network = Network({("a.example.com", "/"): FakeResponse(status)})
            with self.assertRaises(DownloadError, msg=status) as caught:
                run(network, "https://a.example.com/")
            self.assertIn(f"HTTP {status}", str(caught.exception))
            self.assertEqual("não envia credenciais" in str(caught.exception), hint, status)

    def test_compressed_oversized_and_inconsistent_bodies_are_refused(self):
        def refused(response, message, **options):
            network = Network({("a.example.com", "/"): response})
            written = []
            with self.assertRaisesRegex(DownloadError, message):
                run(network, "https://a.example.com/", write=written.append, **options)
            return written

        refused(FakeResponse(200, {"Content-Encoding": "gzip"}, b"x"), "comprimido")
        self.assertEqual(
            refused(
                FakeResponse(200, {"Content-Length": "5000"}, b"x" * 5000),
                "tamanho máximo",
                max_size=100,
            ),
            [],
            "an announced size over the limit is refused before any byte is written",
        )
        refused(FakeResponse(200, {"Content-Length": "abc"}, b"x"), "inválido")
        refused(FakeResponse(200, {"Content-Length": "-1"}, b"x"), "inválido")
        refused(FakeResponse(200, {"Content-Length": "3"}, b"xxxxx"), "mais bytes")
        refused(FakeResponse(200, {"Content-Length": "9"}, b"xxx"), "antes do fim")
        refused(FakeResponse(200, {}, b"x" * 500), "mais bytes", max_size=100)

    def test_the_start_callback_can_refuse_before_any_byte_is_written(self):
        network = Network(self.routes())
        written = []

        def refuse(total, host):
            raise ValueError("sem espaço")

        with self.assertRaises(ValueError):
            run(network, write=written.append, on_start=refuse)
        self.assertEqual(written, [])

    def test_cancelling_stops_the_stream_and_is_not_reported_as_a_network_failure(self):
        network = Network(self.routes(body=b"x" * 5000))
        cancel = threading.Event()
        written = []

        def write(block):
            written.append(block)
            cancel.set()

        with self.assertRaises(InterruptedError):
            run(network, write=write, cancel=cancel, chunk=1000)
        self.assertEqual(len(written), 1)

    def test_a_disk_error_while_writing_is_not_reported_as_a_network_failure(self):
        def broken(block):
            raise OSError("disco cheio")

        with self.assertRaises(OSError) as caught:
            run(Network(self.routes()), write=broken)
        self.assertNotIsInstance(caught.exception, DownloadError)

    def test_connection_failures_are_short_messages_without_details(self):
        for response in (OSError("reset by peer secret.host"), http.client.BadStatusLine("x")):
            network = Network({("a.example.com", "/"): response})
            with self.assertRaises(DownloadError) as caught:
                run(network, "https://a.example.com/")
            self.assertNotIn("secret", str(caught.exception))
        cut = Network(
            {
                ("a.example.com", "/"): FakeResponse(
                    200, {"Content-Length": "9"}, b"xxxxxxxxx", fail_after=2
                )
            }
        )
        with self.assertRaisesRegex(DownloadError, "interrompida"):
            run(cut, "https://a.example.com/", chunk=2)

    def test_the_deadline_stops_a_download_that_never_ends(self):
        ticks = iter(range(0, 10_000, 100))
        network = Network({("a.example.com", "/"): FakeResponse(200, {}, b"x" * 5000)})
        with self.assertRaisesRegex(DownloadError, "tempo máximo"):
            run(
                network,
                "https://a.example.com/",
                clock=lambda: next(ticks),
                deadline=250,
                chunk=100,
            )

    def test_every_connection_is_closed(self):
        connections = []
        network = Network(
            {
                ("a.example.com", "/"): redirect("/b"),
                ("a.example.com", "/b"): FakeResponse(200, {}, b"x"),
            }
        )
        original = network.connect

        def tracking(host):
            connection = original(host)
            connections.append(connection)
            return connection

        network.connect = tracking
        run(network, "https://a.example.com/")
        self.assertEqual(len(connections), 2)
        self.assertTrue(all(item.closed for item in connections))
