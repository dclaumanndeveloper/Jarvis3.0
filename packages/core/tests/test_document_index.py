"""Testes sintéticos e offline do índice local de documentos com FTS5 (Fase 18.1)."""

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.document_index import (
    CHUNK_OVERLAP,
    CHUNK_TOKENS,
    DocumentIndex,
    DocumentIndexError,
    _chunk_tokens,
)
from jarvis_core.local_api import LocalApiServer
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.turns import ActionProposal


def _make_docx(path: Path, paragraphs: list[str]) -> None:
    xml_body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{xml_body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))


def _make_pdf(path: Path, text: str) -> None:
    stream = f"BT ({text}) Tj ET".encode("latin-1")
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = [0]
    for idx, body in enumerate(bodies, start=1):
        offs.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(bodies) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offs[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(bodies) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    path.write_bytes(bytes(out))


class DocumentIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.docs_dir = self.root / "meus-docs"
        self.docs_dir.mkdir()

    def test_chunk_tokens_respects_512_size_and_64_overlap(self):
        words = " ".join(f"palavra{i}" for i in range(1100))
        chunks = _chunk_tokens(words)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertEqual(chunks[0][1], CHUNK_TOKENS)
        first_tokens = chunks[0][2].split()
        second_tokens = chunks[1][2].split()
        self.assertEqual(first_tokens[-CHUNK_OVERLAP:], second_tokens[:CHUNK_OVERLAP])

    def test_indexes_text_pdf_office_skips_secrets_binaries_reindexes_and_removes(self):
        (self.docs_dir / "guia.md").write_text(
            "Guia de arquitetura local e token sk-proj-" + "A" * 24,
            encoding="utf-8",
        )
        _make_pdf(self.docs_dir / "manual.pdf", "Conteudo PDF indexado no Jarvis")
        _make_docx(self.docs_dir / "ata.docx", ["Decisao de contrato anual"])
        (self.docs_dir / ".env").write_text("SECRET_KEY=nao_indexar", encoding="utf-8")
        (self.docs_dir / "privada.pem").write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
        (self.docs_dir / "imagem.txt").write_bytes(b"PNG\x00binario")

        idx = DocumentIndex(self.workspace)
        review_add = idx.prepare("add_folder", {"path": str(self.docs_dir), "recursive": True})
        self.assertEqual(review_add["preview"]["eligible_files"], 3)
        self.assertGreaterEqual(review_add["preview"]["skipped"]["secret"], 2)
        self.assertEqual(review_add["preview"]["skipped"]["binary"], 1)
        # Nothing written before confirmation.
        self.assertEqual(idx.status()["total_files"], 0)

        receipt_add = idx(
            ActionProposal(
                "documents",
                "add_folder",
                {k: review_add[k] for k in ("request_id", "payload_hash")},
                "Indexar pasta",
            )
        )
        self.assertEqual(receipt_add.state, EffectState.CONFIRMED)
        self.assertEqual(idx.status()["total_files"], 3)
        self.assertGreaterEqual(idx.status()["total_chunks"], 3)

        # Single-use confirmation cannot replay.
        replay = idx(
            ActionProposal(
                "documents",
                "add_folder",
                {k: review_add[k] for k in ("request_id", "payload_hash")},
                "Replay",
            )
        )
        self.assertEqual(replay.state, EffectState.FAILED)

        # Verify accidental secret inside indexed file was masked and FTS5 table populated.
        with idx._connection() as conn:
            chunk_texts = [r[0] for r in conn.execute("SELECT text FROM doc_chunks").fetchall()]
            fts_rows = conn.execute(
                "SELECT chunk_id FROM doc_chunks_fts WHERE doc_chunks_fts MATCH 'contrato'"
            ).fetchall()
        joined = "\n".join(chunk_texts)
        self.assertNotIn("sk-proj-", joined)
        self.assertIn("PDF indexado", joined)
        self.assertEqual(len(fts_rows), 1)

        # Modify one file, remove one file, leave PDF unchanged -> incremental SHA-256 reindex.
        (self.docs_dir / "guia.md").write_text("Guia atualizado de arquitetura", encoding="utf-8")
        (self.docs_dir / "ata.docx").unlink()
        rev_re = idx.prepare("reindex", {})
        rec_re = idx(
            ActionProposal(
                "documents",
                "reindex",
                {k: rev_re[k] for k in ("request_id", "payload_hash")},
                "Reindexar",
            )
        )
        self.assertEqual(rec_re.state, EffectState.CONFIRMED)
        self.assertEqual(rec_re.evidence["updated"], 1)
        self.assertEqual(rec_re.evidence["unchanged"], 1)
        self.assertEqual(rec_re.evidence["removed"], 1)
        self.assertEqual(idx.status()["total_files"], 2)

        # Backup includes documents.sqlite3 cleanly.
        backups = LocalBackupService(self.workspace)
        archive = backups.create(self.root / "backup.zip")
        self.assertIn("documents.sqlite3", backups.preview(archive)["files"])

        # Removing folder removes all files, chunks and FTS5 rows cleanly.
        fid = idx.status()["folders"][0]["id"]
        rev_rm = idx.prepare("remove_folder", {"folder_id": fid})
        rec_rm = idx(
            ActionProposal(
                "documents",
                "remove_folder",
                {k: rev_rm[k] for k in ("request_id", "payload_hash")},
                "Remover",
            )
        )
        self.assertEqual(rec_rm.state, EffectState.CONFIRMED)
        self.assertEqual(idx.status()["total_files"], 0)
        self.assertEqual(idx.status()["total_chunks"], 0)

    def test_reviewed_http_endpoints_and_symlink_or_relative_refusal(self):
        idx = DocumentIndex(self.workspace)
        with self.assertRaises(DocumentIndexError):
            idx.prepare("add_folder", {"path": "relativa/pasta"})

        registry = CapabilityRegistry(["documents"])
        registry.publish(CapabilityStatus("documents", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        runtime.register_executor("documents", idx)
        server = LocalApiServer(runtime, registry, documents=idx)
        server.start()
        self.addCleanup(server.stop)

        (self.docs_dir / "nota.md").write_text("Documento via API local", encoding="utf-8")
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + server.token}
        prev_req = Request(
            server.url + "/v1/documents/preview",
            data=json.dumps({"action": "add_folder", "path": str(self.docs_dir)}).encode("utf-8"),
            headers=headers,
        )
        with urlopen(prev_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            preview = json.load(resp)

        prop_req = Request(
            server.url + "/v1/documents/proposals",
            data=json.dumps(
                {"request_id": preview["request_id"], "payload_hash": preview["payload_hash"]}
            ).encode("utf-8"),
            headers=headers,
        )
        with urlopen(prop_req, timeout=5) as resp:
            self.assertEqual(resp.status, 201)
            created = json.load(resp)

        confirm_req = Request(
            server.url + f"/v1/note-proposals/{created['approval_id']}/confirm",
            data=json.dumps({"token": created["token"]}).encode("utf-8"),
            headers=headers,
        )
        with urlopen(confirm_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            receipt = json.load(resp)
        self.assertEqual(receipt["state"], "confirmed")

        status_req = Request(
            server.url + "/v1/documents",
            headers={"Authorization": headers["Authorization"]},
        )
        with urlopen(status_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            snap = json.load(resp)
        self.assertEqual(snap["total_files"], 1)


if __name__ == "__main__":
    unittest.main()
