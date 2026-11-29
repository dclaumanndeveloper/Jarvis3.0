"""Tests for passive, bounded local PDF text extraction (Phase 17.1)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.pdf_reader import (
    PdfCorruptError,
    PdfEncryptedError,
    PdfError,
    read_pdf,
)
from jarvis_core.runtime import CoreRuntime


def _build_pdf(objects: list[tuple[int, bytes]]) -> bytes:
    parts = [b"%PDF-1.4\n"]
    for oid, body in objects:
        parts.append(f"{oid} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    parts.append(b"trailer\n<< /Size 10 >>\n%%EOF\n")
    return b"".join(parts)


class PdfReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_extracts_multipage_flate_and_tounicode_respecting_page_limit(self) -> None:
        cmap = (
            b"beginbfchar\n<01> <004F>\n<02> <0069>\nendbfchar\n"
            b"beginbfrange\n<03> <04> <0041>\nendbfrange\n"
        )
        compressed_stream = zlib.compress(b"BT (<010203>) Tj <0102> Tj [( ) 10 <04>] TJ ET")
        p1_body = b"BT (Primeira pagina com \\(parenteses\\)) Tj ET"
        pdf_bytes = _build_pdf(
            [
                (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
                (2, b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 >>"),
                (3, b"<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>"),
                (
                    4,
                    b"<< /Type /Page /Parent 2 0 R /Contents 7 0 R "
                    b"/Resources << /ToUnicode 8 0 R >> >>",
                ),
                (5, b"<< /Type /Page /Parent 2 0 R /Contents 9 0 R >>"),
                (
                    6,
                    f"<< /Length {len(p1_body)} >>\nstream\n".encode("ascii")
                    + p1_body
                    + b"\nendstream",
                ),
                (
                    7,
                    f"<< /Filter /FlateDecode /Length {len(compressed_stream)} >>\nstream\n".encode(
                        "ascii"
                    )
                    + compressed_stream
                    + b"\nendstream",
                ),
                (8, f"<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"\nendstream"),
                (9, b"<< /Length 22 >>\nstream\nBT (Terceira) Tj ET\nendstream"),
            ]
        )
        path = self.root / "amostra.pdf"
        path.write_bytes(pdf_bytes)

        result = read_pdf(path, max_pages=2)
        self.assertTrue(result["untrusted_content"])
        self.assertEqual(result["page_count"], 2)
        self.assertEqual(result["ignored_actions"], [])
        self.assertIn("Primeira pagina com (parenteses)", result["pages"][0]["text"])
        self.assertIn("Oi", result["pages"][1]["text"])
        self.assertNotIn("Terceira", result["text"])

    def test_refuses_encrypted_and_corrupt_or_zipbomb_pdfs(self) -> None:
        enc_pdf = _build_pdf(
            [
                (1, b"<< /Type /Catalog /Pages 2 0 R /Encrypt 3 0 R >>"),
                (2, b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"),
                (3, b"<< /Filter /Standard >>"),
                (4, b"<< /Type /Page /Parent 2 0 R >>"),
            ]
        )
        enc_path = self.root / "protegido.pdf"
        enc_path.write_bytes(enc_pdf)
        with self.assertRaises(PdfEncryptedError):
            read_pdf(enc_path)

        corrupt_path = self.root / "corrompido.pdf"
        corrupt_path.write_bytes(b"NOT_A_PDF_HEADER")
        with self.assertRaises(PdfCorruptError):
            read_pdf(corrupt_path)

        cyclic_pdf = _build_pdf(
            [
                (1, b"<< /Type /Pages /Kids [2 0 R] >>"),
                (2, b"<< /Type /Pages /Kids [1 0 R] >>"),
            ]
        )
        cyclic_path = self.root / "ciclo.pdf"
        cyclic_path.write_bytes(cyclic_pdf)
        with self.assertRaises(PdfCorruptError):
            read_pdf(cyclic_path)

        corrupt_flate = zlib.compress(b"A" * 256)
        corrupt_flate = corrupt_flate[:-5] + b"XXXXX"
        bad_stream_pdf = _build_pdf(
            [
                (1, b"<< /Type /Pages /Kids [2 0 R] >>"),
                (2, b"<< /Type /Page /Parent 1 0 R /Contents 3 0 R >>"),
                (
                    3,
                    f"<< /Filter /FlateDecode /Length {len(corrupt_flate)} >>\nstream\n".encode(
                        "ascii"
                    )
                    + corrupt_flate
                    + b"\nendstream",
                ),
            ]
        )
        bad_stream_path = self.root / "stream_quebrado.pdf"
        bad_stream_path.write_bytes(bad_stream_pdf)
        with self.assertRaises(PdfCorruptError):
            read_pdf(bad_stream_path)

        with self.assertRaises(PdfError):
            read_pdf("relativo.pdf")

    def test_ignores_embedded_javascript_and_exposes_http_endpoint(self) -> None:
        js_pdf = _build_pdf(
            [
                (1, b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>"),
                (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
                (3, b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>"),
                (4, b"<< /S /JavaScript /JS (app.alert('xss')) >>"),
                (5, b"<< /Length 26 >>\nstream\nBT (Texto seguro) Tj ET\nendstream"),
            ]
        )
        path = self.root / "com_js.pdf"
        path.write_bytes(js_pdf)

        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("pdf_reader", CapabilityState.READY))
        runtime = CoreRuntime(registry)
        server = LocalApiServer(runtime, registry)
        server.start()
        self.addCleanup(server.stop)

        req = Request(
            server.url + "/v1/pdf/read",
            data=json.dumps({"path": str(path), "max_pages": 5}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            body = json.load(resp)
        self.assertEqual(body["text"], "Texto seguro")
        self.assertIn("JavaScript", body["ignored_actions"])
        self.assertIn("OpenAction", body["ignored_actions"])
        self.assertTrue(body["untrusted_content"])

        bad_req = Request(
            server.url + "/v1/pdf/read",
            data=json.dumps({"path": str(self.root / "inexistente.pdf")}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(bad_req, timeout=5)
        try:
            self.assertEqual(ctx.exception.code, 422)
        finally:
            ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
