"""Passive, bounded local PDF text extractor using the Python standard library only.

Reads explicit local ``.pdf`` files without executing scripts, actions, forms, or
embedded files. Refuses encrypted/password-protected PDFs, symlinks, oversized
files, compressed stream bombs, and cyclic page trees. Returned text is always
marked ``untrusted_content: True``.
"""

from __future__ import annotations

import hashlib
import re
import zlib
from pathlib import Path

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_STREAM_BYTES = 8 * 1024 * 1024
MAX_TOTAL_DECOMPRESSED = 32 * 1024 * 1024
MAX_PAGES_LIMIT = 200
DEFAULT_MAX_PAGES = 50
MAX_TEXT_CHARS = 300_000

_OBJ_RE = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj\b", re.S)
_STREAM_RE = re.compile(rb"<<(.*?)>>\s*stream\r?\n(.*?)\r?\n?endstream", re.S)
_REF_RE = re.compile(rb"(\d+)\s+\d+\s+R\b")
_FILTER_RE = re.compile(rb"/Filter\s*(?:/([A-Za-z0-9]+)|\[(.*?)\])", re.S)
_TYPE_PAGE_RE = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
_TYPE_PAGES_RE = re.compile(rb"/Type\s*/Pages(?![A-Za-z])")
_KIDS_RE = re.compile(rb"/Kids\s*\[(.*?)\]", re.S)
_CONTENTS_RE = re.compile(rb"/Contents\s*(?:(\d+)\s+\d+\s+R|\[(.*?)\])", re.S)
_TOUNICODE_RE = re.compile(rb"/ToUnicode\s+(\d+)\s+\d+\s+R")
_BT_ET_RE = re.compile(rb"\bBT\b(.*?)\bET\b", re.S)
_STRING_OR_HEX_RE = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>")
_DANGEROUS_ACTIONS = (
    (b"/JavaScript", "JavaScript"),
    (b"/JS", "JS"),
    (b"/OpenAction", "OpenAction"),
    (b"/AA", "AA"),
    (b"/Launch", "Launch"),
    (b"/EmbeddedFiles", "EmbeddedFiles"),
    (b"/RichMedia", "RichMedia"),
)


class PdfError(ValueError):
    """User-safe PDF validation or parsing error."""


class PdfEncryptedError(PdfError):
    """Raised when the PDF requires decryption or declares /Encrypt."""


class PdfCorruptError(PdfError):
    """Raised when PDF headers, objects, or compressed streams are invalid."""


def _decompress_bounded(raw: bytes, remaining_budget: int) -> bytes:
    if len(raw) > MAX_STREAM_BYTES:
        raise PdfCorruptError("Stream PDF excede limite seguro antes da descompressão.")
    limit = min(MAX_STREAM_BYTES, remaining_budget)
    if limit <= 0:
        raise PdfCorruptError("Conteúdo descomprimido do PDF excede o limite total permitido.")
    try:
        dec = zlib.decompressobj()
        data = dec.decompress(raw, limit + 1)
    except zlib.error as exc:
        raise PdfCorruptError("Stream FlateDecode corrompido ou ilegível no PDF.") from exc
    if len(data) > limit or dec.unconsumed_tail:
        raise PdfCorruptError("Stream comprimido excede o teto de segurança (possível zip bomb).")
    return data


def _extract_stream_bytes(body: bytes, remaining_budget: int) -> tuple[bytes, int]:
    match = _STREAM_RE.search(body)
    if not match:
        return b"", 0
    header, stream_raw = match.group(1), match.group(2)
    if b"/Crypt" in header:
        raise PdfEncryptedError(
            "PDF protegido por senha ou criptografado; descriptografe localmente antes de ler."
        )
    fmatch = _FILTER_RE.search(header)
    if not fmatch:
        if len(stream_raw) > remaining_budget:
            raise PdfCorruptError("Stream PDF excede o limite total de memória permitido.")
        return stream_raw, len(stream_raw)
    single = fmatch.group(1)
    array_part = fmatch.group(2) or b""
    filters = [single] if single else re.findall(rb"/([A-Za-z0-9]+)", array_part)
    data = stream_raw
    used = 0
    for flt in filters:
        if flt == b"FlateDecode":
            data = _decompress_bounded(data, remaining_budget - used)
            used += len(data)
        else:
            raise PdfCorruptError(f"Filtro PDF não suportado no leitor passivo: /{flt.decode()}.")
    return data, used or len(data)


def _decode_pdf_literal(token: bytes) -> bytes:
    out = bytearray()
    inner = token[1:-1]
    idx = 0
    length = len(inner)
    escapes = {
        ord("n"): 10,
        ord("r"): 13,
        ord("t"): 9,
        ord("b"): 8,
        ord("f"): 12,
        ord("("): 40,
        ord(")"): 41,
        ord("\\"): 92,
    }
    while idx < length:
        ch = inner[idx]
        if ch != 92:
            out.append(ch)
            idx += 1
            continue
        idx += 1
        if idx >= length:
            break
        nxt = inner[idx]
        if nxt in escapes:
            out.append(escapes[nxt])
            idx += 1
        elif nxt in (10, 13):
            idx += 2 if nxt == 13 and idx + 1 < length and inner[idx + 1] == 10 else 1
        elif 48 <= nxt <= 55:
            digits = bytes([nxt])
            for _ in range(2):
                if idx + 1 < length and 48 <= inner[idx + 1] <= 55:
                    idx += 1
                    digits += bytes([inner[idx]])
                else:
                    break
            out.append(int(digits, 8) & 0xFF)
            idx += 1
        else:
            out.append(nxt)
            idx += 1
    return bytes(out)


def _decode_pdf_hex(token: bytes) -> bytes:
    cleaned = re.sub(rb"\s+", b"", token[1:-1])
    if len(cleaned) % 2 == 1:
        cleaned += b"0"
    try:
        return bytes.fromhex(cleaned.decode("ascii"))
    except ValueError:
        return b""


def _parse_tounicode_cmap(data: bytes) -> dict[bytes, str]:
    mapping: dict[bytes, str] = {}
    for block in re.finditer(rb"beginbfchar\s*(.*?)\s*endbfchar", data, re.S):
        for pair in re.finditer(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
            src = bytes.fromhex(pair.group(1).decode("ascii"))
            dst = bytes.fromhex(pair.group(2).decode("ascii"))
            if dst:
                mapping[src] = dst.decode("utf-16-be", errors="replace")
    for block in re.finditer(rb"beginbfrange\s*(.*?)\s*endbfrange", data, re.S):
        for line in block.group(1).splitlines():
            m = re.match(
                rb"\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*$",
                line,
            )
            if not m:
                continue
            start_b = bytes.fromhex(m.group(1).decode("ascii"))
            end_b = bytes.fromhex(m.group(2).decode("ascii"))
            dst_start = int(m.group(3).decode("ascii"), 16)
            width = len(start_b)
            s_val = int.from_bytes(start_b, "big")
            e_val = int.from_bytes(end_b, "big")
            if 0 <= e_val - s_val <= 4096:
                for offset in range(e_val - s_val + 1):
                    src = (s_val + offset).to_bytes(width, "big")
                    mapping[src] = chr(dst_start + offset)
    return mapping


def _decode_with_cmap(raw: bytes, cmap: dict[bytes, str]) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if not cmap:
        return raw.decode("latin-1", errors="replace")
    key_lens = sorted({len(k) for k in cmap}, reverse=True)
    parts: list[str] = []
    idx = 0
    n = len(raw)
    while idx < n:
        matched = False
        for kl in key_lens:
            chunk = raw[idx : idx + kl]
            if len(chunk) == kl and chunk in cmap:
                parts.append(cmap[chunk])
                idx += kl
                matched = True
                break
        if not matched:
            parts.append(bytes([raw[idx]]).decode("latin-1", errors="replace"))
            idx += 1
    return "".join(parts)


_PDF_TEXT_OP_RE = re.compile(
    rb"(\[(?:.*?)\]|\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)\s*(TJ|Tj|'|\x22)",
    re.S,
)


def _decode_operand(operand: bytes) -> bytes:
    return _decode_pdf_literal(operand) if operand.startswith(b"(") else _decode_pdf_hex(operand)


def _extract_text_from_content(stream: bytes, cmap: dict[bytes, str]) -> str:
    lines: list[str] = []
    blocks = _BT_ET_RE.findall(stream) or [stream]
    for block in blocks:
        chunks: list[str] = []
        for match in _PDF_TEXT_OP_RE.finditer(block):
            op = match.group(2).strip()
            operand = match.group(1)
            if op == b"TJ" and operand.startswith(b"["):
                for part in _STRING_OR_HEX_RE.findall(operand):
                    chunks.append(_decode_with_cmap(_decode_operand(part), cmap))
            elif operand.startswith(b"(") or operand.startswith(b"<"):
                chunks.append(_decode_with_cmap(_decode_operand(operand), cmap))
        if not chunks:
            for part in _STRING_OR_HEX_RE.findall(block):
                if re.search(rb"\b(?:Tj|TJ)\b|['\"]", block):
                    chunks.append(_decode_with_cmap(_decode_operand(part), cmap))
        text = re.sub(r"[ \t]+", " ", "".join(chunks)).strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


def _collect_page_ids(objects: dict[int, bytes], max_pages: int) -> list[int]:
    pages: list[int] = []
    visited: set[int] = set()

    def walk(obj_id: int) -> None:
        if obj_id in visited:
            raise PdfCorruptError("Ciclo detectado na árvore de páginas do PDF.")
        visited.add(obj_id)
        body = objects.get(obj_id)
        if body is None:
            return
        if _TYPE_PAGES_RE.search(body):
            kmatch = _KIDS_RE.search(body)
            if kmatch:
                for kid in _REF_RE.findall(kmatch.group(1)):
                    walk(int(kid))
                    if len(pages) >= max_pages:
                        return
        elif _TYPE_PAGE_RE.search(body):
            pages.append(obj_id)

    roots = [
        oid
        for oid, body in objects.items()
        if _TYPE_PAGES_RE.search(body) and b"/Parent" not in body
    ]
    for root in roots:
        walk(root)
        if len(pages) >= max_pages:
            break
    if not pages:
        for oid, body in objects.items():
            if _TYPE_PAGE_RE.search(body):
                pages.append(oid)
                if len(pages) >= max_pages:
                    break
    return pages[:max_pages]


def read_pdf(path: str | Path, *, max_pages: int = DEFAULT_MAX_PAGES) -> dict:
    """Extract text passively from a local PDF file with strict bounds."""
    if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES_LIMIT:
        raise PdfError(f"Limite de páginas deve ficar entre 1 e {MAX_PAGES_LIMIT}.")
    if isinstance(path, str):
        if "\0" in path or not path.strip():
            raise PdfError("Informe um caminho absoluto válido para o PDF.")
        candidate = Path(path.strip())
    elif isinstance(path, Path):
        candidate = path
    else:
        raise PdfError("Caminho do PDF inválido.")

    if not candidate.is_absolute():
        raise PdfError("Informe um caminho absoluto para o arquivo PDF.")
    if candidate.suffix.casefold() != ".pdf":
        raise PdfError("Apenas arquivos com extensão .pdf são aceitos.")
    if candidate.is_symlink():
        raise PdfError("Links simbólicos não são aceitos para leitura de PDF.")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise PdfError("Arquivo PDF não encontrado.") from exc
    if not resolved.is_file():
        raise PdfError("O caminho informado não aponta para um arquivo PDF regular.")

    size = resolved.stat().st_size
    if size <= 8:
        raise PdfCorruptError("Arquivo PDF vazio ou truncado.")
    if size > MAX_FILE_BYTES:
        raise PdfError(f"PDF excede o limite de {MAX_FILE_BYTES // (1024 * 1024)} MiB.")

    raw = resolved.read_bytes()
    if not raw.lstrip().startswith(b"%PDF-") or b"%%EOF" not in raw[-2048:]:
        raise PdfCorruptError("Cabeçalho ou marcador %%EOF do PDF inválido ou corrompido.")

    # Check non-stream segments cleanly for /Encrypt and passive action markers.
    stripped_streams = re.sub(rb"stream\r?\n.*?\r?\n?endstream", b"", raw, flags=re.S)
    if re.search(rb"/Encrypt(?![A-Za-z])", stripped_streams):
        raise PdfEncryptedError(
            "PDF protegido por senha ou criptografado; descriptografe localmente antes de ler."
        )

    ignored_actions = [
        label
        for token, label in _DANGEROUS_ACTIONS
        if re.search(re.escape(token) + rb"(?![A-Za-z])", stripped_streams)
    ]

    objects: dict[int, bytes] = {}
    for match in _OBJ_RE.finditer(raw):
        objects[int(match.group(1))] = match.group(3)
    if not objects:
        raise PdfCorruptError("Nenhum objeto PDF legível encontrado; arquivo corrompido.")

    budget = MAX_TOTAL_DECOMPRESSED
    merged_cmap: dict[bytes, str] = {}
    for m_cmap in _TOUNICODE_RE.finditer(stripped_streams):
        cid = int(m_cmap.group(1))
        if cid in objects:
            cmap_bytes, used = _extract_stream_bytes(objects[cid], budget)
            budget -= used
            merged_cmap.update(_parse_tounicode_cmap(cmap_bytes))

    page_ids = _collect_page_ids(objects, max_pages)
    if not page_ids:
        raise PdfCorruptError("Estrutura de páginas do PDF ausente ou corrompida.")

    pages_out: list[dict] = []
    total_chars = 0
    truncated = False
    for index, pid in enumerate(page_ids, start=1):
        pbody = objects[pid]
        cmatch = _CONTENTS_RE.search(pbody)
        content_ids: list[int] = []
        if cmatch:
            if cmatch.group(1):
                content_ids.append(int(cmatch.group(1)))
            elif cmatch.group(2):
                content_ids.extend(int(r) for r in _REF_RE.findall(cmatch.group(2)))
        page_chunks: list[str] = []
        for cid in content_ids:
            if cid not in objects:
                raise PdfCorruptError("Objeto de conteúdo referenciado pelo PDF está ausente.")
            stream_data, used = _extract_stream_bytes(objects[cid], budget)
            budget -= used
            extracted = _extract_text_from_content(stream_data, merged_cmap)
            if extracted:
                page_chunks.append(extracted)
        page_text = "\n".join(page_chunks).strip()
        if total_chars + len(page_text) > MAX_TEXT_CHARS:
            remaining_chars = max(0, MAX_TEXT_CHARS - total_chars)
            page_text = page_text[:remaining_chars]
            truncated = True
        total_chars += len(page_text)
        pages_out.append({"page": index, "text": page_text})
        if truncated:
            break

    full_text = "\n\n".join(p["text"] for p in pages_out if p["text"])
    from .prompt_injection import inspect_untrusted_text

    injection_scan = inspect_untrusted_text(full_text, source="pdf")
    warnings: list[str] = []
    if ignored_actions:
        warnings.append(
            "Ações ativas ignoradas passivamente: " + ", ".join(ignored_actions) + "."
        )
    if injection_scan["suspicious"]:
        warnings.append(
            "Sinais de injeção de instrução detectados no PDF; conteúdo tratado apenas como dado."
        )
    return {
        "file_name": resolved.name,
        "bytes": size,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "page_count": len(pages_out),
        "max_pages": max_pages,
        "truncated": truncated,
        "ignored_actions": ignored_actions,
        "warnings": warnings,
        "injection_scan": injection_scan,
        "untrusted_content": True,
        "pages": pages_out,
        "text": full_text,
    }
