"""Testes sintéticos e offline da guarda centralizada SSRF (Fase 17.4)."""

import io
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.browser_forms import BrowserForms
from jarvis_core.gguf_download import DownloadError, download
from jarvis_core.ssrf_guard import (
    SSRFError,
    build_pinned_https_opener,
    create_pinned_https_connection,
    resolve_public_addresses,
    validate_public_https_url,
    validate_public_ip,
    validate_redirect_target,
)
from jarvis_core.web_fetch import public_url


def _addr(ip: str):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (ip, 443, 0, 0) if ":" in ip else (ip, 443))]


class SSRFGuardTests(unittest.TestCase):
    def test_blocks_private_cgnat_metadata_loopback_and_ipv6_tunnels(self):
        blocked_ips = [
            "127.0.0.1",
            "10.0.0.1",
            "172.16.0.5",
            "192.168.1.10",
            "169.254.169.254",
            "100.64.0.1",
            "100.127.255.254",
            "0.0.0.0",
            "224.0.0.1",
            "::1",
            "fe80::1",
            "fe80::1%eth0",
            "fc00::1",
            "fd00:ec2::254",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "2002:7f00:0001::1",
            "2001:0000:4136:e378:8000:63bf:3fff:fdd2",
            "64:ff9b::10.0.0.1",
            "64:ff9b:1::127.0.0.1",
        ]
        for raw_ip in blocked_ips:
            self.assertFalse(validate_public_ip(raw_ip), f"Deveria bloquear IP {raw_ip}")

        for public_ip in ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"):
            self.assertTrue(validate_public_ip(public_ip), f"Deveria aceitar IP {public_ip}")

    def test_blocks_schemes_credentials_ports_internal_hosts_and_numeric_obfuscations(self):
        bad_urls = [
            "http://example.com/a",
            "file:///etc/passwd",
            "ftp://example.com/a",
            "https://user:pass@example.com/",
            "https://example.com:8443/api",
            "https://example.com/#frag",
            "https://localhost/health",
            "https://service.local/x",
            "https://metadata.google.internal/computeMetadata/v1/",
            "https://api.internal/secret",
            "https://169.254.169.254/latest/meta-data/",
            "https://[::1]/",
            "https://2130706433/",
            "https://0x7f000001/",
            "https://0x7f.0x00.0x00.0x01/",
            "https://0177.0.0.1/",
            "https://127.1/",
        ]
        for bad in bad_urls:
            with self.assertRaises(SSRFError, msg=bad):
                validate_public_https_url(bad)
            with self.assertRaises(ValueError, msg=bad):
                public_url(bad)

        self.assertEqual(validate_public_https_url("https://Example.COM"), "https://example.com/")

    def test_dns_rebinding_pinning_and_redirect_validation(self):
        # Mixed public + private DNS answers must be refused altogether.
        with self.assertRaises(SSRFError):
            resolve_public_addresses(
                "rebind.example.com",
                resolver=lambda *_args, **_kw: _addr("93.184.216.34") + _addr("127.0.0.1"),
            )

        # Pinned connection must dial the verified public IP while preserving hostname SNI.
        dialed: list[tuple[str, int]] = []

        class _FakeSocket:
            def settimeout(self, _value):
                pass

        conn = create_pinned_https_connection(
            "example.com",
            ("93.184.216.34",),
            connect=lambda addr, *_args: dialed.append(addr) or _FakeSocket(),
        )
        self.assertEqual(conn.host, "example.com")
        conn._create_connection(("malicious-rebind", 443), 5)
        self.assertEqual(dialed, [("93.184.216.34", 443)])

        # Opener refuses redirects and rejects private DNS before connecting.
        opener = build_pinned_https_opener(resolver=lambda *_a, **_kw: _addr("10.0.0.5"))
        with patch("socket.create_connection") as sock_mock:
            with self.assertRaises(SSRFError):
                opener.open("https://example.com/data")
            sock_mock.assert_not_called()

        # Malicious redirects to metadata / HTTP / internal hosts are blocked per hop.
        with self.assertRaises(SSRFError):
            validate_redirect_target("https://example.com/", "http://169.254.169.254/latest")
        with self.assertRaises(SSRFError):
            validate_redirect_target("https://example.com/", "https://0x7f000001/")
        with self.assertRaises(SSRFError):
            validate_redirect_target(
                "https://example.com/",
                "https://other.example.com/",
                same_host_only=True,
            )
        self.assertEqual(
            validate_redirect_target("https://example.com/start", "/next?a=1"),
            "https://example.com/next?a=1",
        )

    def test_gguf_download_and_browser_forms_refuse_ssrf_redirects(self):
        class _RedirectConn:
            def __init__(self, location: str) -> None:
                self._loc = location

            def request(self, *_args, **_kwargs):
                pass

            def getresponse(self):
                class _Resp:
                    status = 302

                    def getheader(_self, name, default=None):
                        if name.lower() == "location":
                            return self._loc
                        return default

                return _Resp()

            def close(self):
                pass

        buf = io.BytesIO()
        from threading import Event

        with self.assertRaises(DownloadError):
            download(
                "https://example.com/model.gguf",
                buf.write,
                cancel=Event(),
                max_size=1024,
                resolve=lambda *_args, **_kw: _addr("93.184.216.34"),
                connect=lambda _host: _RedirectConn("https://169.254.169.254/latest/meta-data/"),
            )

        answers = [
            {
                "sent": True,
                "result": {
                    "status": 302,
                    "headers": [("location", "https://0x7f000001/admin")],
                    "body": "",
                },
            }
        ]
        browser = BrowserForms(http=lambda _req: answers.pop(0))
        review = browser.prepare("open", {"url": "https://example.com/"})
        from regression_helpers import proposal

        receipt = browser(
            proposal(
                "browser",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )
        self.assertEqual(receipt.state, "failed")


if __name__ == "__main__":
    unittest.main()
