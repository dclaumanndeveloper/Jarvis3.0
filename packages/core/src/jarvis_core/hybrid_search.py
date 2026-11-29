"""Busca híbrida BM25 (SQLite FTS5) + embeddings locais com Reciprocal Rank Fusion (Fase 18.2).

- Combina ranqueamento léxico via ``bm25(doc_chunks_fts)`` e similaridade densa local opt-in
  via ``rrf_fuse`` com pesos configuráveis.
- Degrada de forma explícita para BM25 puro quando embeddings locais estiverem desativados ou
  indisponíveis, e recusa sempre qualquer perfil cloud para proteger documentos locais.
"""

from __future__ import annotations

import re

from . import ai_protocol, edit_model
from .document_index import DocumentIndex, DocumentIndexError
from .ollama import OllamaClient, OllamaError
from .semantic_memory import normalized

_CLOUD_REFUSAL = (
    "Perfis em nuvem são recusados na busca semântica/híbrida: documentos locais nunca saem "
    "deste computador."
)
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]+")
MAX_DENSE_CHUNKS = 100


def sanitize_fts_query(query: str) -> str:
    """Transforma consulta livre em termos OR seguros para SQLite FTS5."""
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise ValueError("Informe uma consulta de 1 a 500 caracteres.")
    tokens = list(dict.fromkeys(_FTS_TOKEN_RE.findall(query)))
    if not tokens:
        raise ValueError("Consulta sem termos pesquisáveis.")
    return " OR ".join(f'"{tok}"' for tok in tokens[:24])


def rrf_fuse(
    bm25_ids: list[str],
    dense_ids: list[str],
    *,
    bm25_weight: float = 0.5,
    dense_weight: float = 0.5,
    k: int = 60,
) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion determinística sobre listas ordenadas de IDs."""
    if bm25_weight < 0 or dense_weight < 0 or (bm25_weight + dense_weight) <= 0:
        raise ValueError("Pesos RRF devem ser não negativos e somar mais que zero.")
    if k < 1:
        raise ValueError("Parâmetro k do RRF deve ser >= 1.")
    scores: dict[str, float] = {}
    if bm25_weight > 0:
        for rank, cid in enumerate(bm25_ids, start=1):
            scores[cid] = scores.get(cid, 0.0) + (bm25_weight / (k + rank))
    if dense_weight > 0:
        for rank, cid in enumerate(dense_ids, start=1):
            scores[cid] = scores.get(cid, 0.0) + (dense_weight / (k + rank))
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def bm25_search_documents(
    documents: DocumentIndex,
    query: str,
    *,
    limit: int = 20,
) -> list[dict]:
    """Busca trechos no SQLite FTS5 ordenados pelo escore ``bm25()``."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError("Limite de busca deve ficar entre 1 e 100.")
    fts_expr = sanitize_fts_query(query)
    with documents._connection() as conn:
        rows = conn.execute(
            """
            SELECT c.id AS chunk_id, c.file_id, c.folder_id, c.chunk_index, c.token_count,
                   c.text, c.injection_suspicious, f.rel_path, f.abs_path,
                   bm25(doc_chunks_fts) AS bm25_raw
            FROM doc_chunks_fts
            JOIN doc_chunks c ON c.id = doc_chunks_fts.chunk_id
            JOIN doc_files f ON f.id = c.file_id
            WHERE doc_chunks_fts MATCH ?
            ORDER BY bm25_raw ASC, c.id ASC
            LIMIT ?
            """,
            (fts_expr, limit),
        ).fetchall()
    return [
        {
            "chunk_id": row["chunk_id"],
            "file_id": row["file_id"],
            "folder_id": row["folder_id"],
            "chunk_index": row["chunk_index"],
            "token_count": row["token_count"],
            "title": row["rel_path"],
            "path": row["abs_path"],
            "text": row["text"],
            "bm25_score": float(-row["bm25_raw"]),
            "injection_suspicious": bool(row["injection_suspicious"]),
            "untrusted_content": True,
        }
        for row in rows
    ]


class HybridSearch:
    """Busca híbrida local BM25 + embeddings locais opt-in com fusão RRF."""

    def __init__(
        self,
        documents: DocumentIndex,
        *,
        memory=None,
        semantic=None,
        embedder=None,
    ) -> None:
        self.documents = documents
        self.memory = memory
        self.semantic = semantic
        self._embedder = embedder

    def _assert_not_cloud_profile(self, profile_id: str | None) -> None:
        if not profile_id:
            return
        if isinstance(profile_id, str) and profile_id.casefold() in set(ai_protocol.CLOUD):
            raise ValueError(_CLOUD_REFUSAL)
        if self.semantic is not None and hasattr(self.semantic, "_validated_profiles"):
            for item in self.semantic._validated_profiles():
                if item.get("id") == profile_id:
                    if (
                        item.get("provider") in ai_protocol.CLOUD
                        or "cloud" in str(item.get("model", "")).casefold()
                    ):
                        raise ValueError(_CLOUD_REFUSAL)
                    return

    def _resolve_embedder(self, profile_id: str | None):
        self._assert_not_cloud_profile(profile_id)
        if self._embedder is not None:
            return self._embedder, ""
        if self.semantic is None:
            return None, "Busca vetorial local não configurada; usando BM25."
        engine, selected = self.semantic._resolve_profile(profile_id)
        settings = self.semantic.settings()
        if profile_id is None and not settings.get("enabled"):
            return None, "Embeddings locais desativados; usando somente BM25."
        if engine == "llama_cpp":
            return (lambda texts: edit_model.llama_embed(selected, texts, timeout=30)), ""
        target = selected if selected is not None else settings
        client = OllamaClient(target["url"], target["model"], timeout_s=15)
        return client.embed, ""

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        bm25_weight: float = 0.5,
        dense_weight: float = 0.5,
        use_dense: bool = False,
        profile_id: str | None = None,
    ) -> dict:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Limite deve ser inteiro entre 1 e 50.")
        if (
            not isinstance(bm25_weight, (int, float))
            or not isinstance(dense_weight, (int, float))
            or isinstance(bm25_weight, bool)
            or isinstance(dense_weight, bool)
            or bm25_weight < 0
            or dense_weight < 0
            or (bm25_weight + dense_weight) <= 0
        ):
            raise ValueError("Pesos devem ser numéricos >= 0 e somar mais que zero.")

        self._assert_not_cloud_profile(profile_id)

        bm25_hits = bm25_search_documents(
            self.documents,
            query,
            limit=max(limit * 3, 20),
        )
        by_id: dict[str, dict] = {item["chunk_id"]: item for item in bm25_hits}
        bm25_ids = [item["chunk_id"] for item in bm25_hits]

        dense_ids: list[str] = []
        dense_scores: dict[str, float] = {}
        degraded_reason = ""
        if use_dense or profile_id is not None:
            embed_fn, degraded_reason = self._resolve_embedder(profile_id)
            if embed_fn is not None:
                with self.documents._connection() as conn:
                    rows = conn.execute(
                        """
                        SELECT c.id AS chunk_id, c.file_id, c.folder_id, c.chunk_index,
                               c.token_count, c.text, c.injection_suspicious,
                               f.rel_path, f.abs_path
                        FROM doc_chunks c
                        JOIN doc_files f ON f.id = c.file_id
                        ORDER BY c.id ASC
                        LIMIT ?
                        """,
                        (MAX_DENSE_CHUNKS,),
                    ).fetchall()
                if rows:
                    try:
                        q_vec = normalized(embed_fn([query.strip()])[0])
                        chunk_vecs = [
                            normalized(vec)
                            for vec in embed_fn([row["text"] for row in rows])
                        ]
                        scored = []
                        for row, vec in zip(rows, chunk_vecs, strict=True):
                            if len(vec) != len(q_vec):
                                continue
                            sim = sum(a * b for a, b in zip(q_vec, vec, strict=True))
                            cid = row["chunk_id"]
                            dense_scores[cid] = float(sim)
                            if cid not in by_id:
                                by_id[cid] = {
                                    "chunk_id": cid,
                                    "file_id": row["file_id"],
                                    "folder_id": row["folder_id"],
                                    "chunk_index": row["chunk_index"],
                                    "token_count": row["token_count"],
                                    "title": row["rel_path"],
                                    "path": row["abs_path"],
                                    "text": row["text"],
                                    "bm25_score": 0.0,
                                    "injection_suspicious": bool(row["injection_suspicious"]),
                                    "untrusted_content": True,
                                }
                            scored.append((sim, cid))
                        scored.sort(key=lambda item: (-item[0], item[1]))
                        dense_ids = [cid for _, cid in scored]
                    except (OllamaError, OSError, ValueError, RuntimeError, TypeError) as exc:
                        if _CLOUD_REFUSAL[:20] in str(exc) or "nuvem" in str(exc).casefold():
                            raise
                        degraded_reason = "Embeddings locais indisponíveis; usando somente BM25."
                        dense_ids = []

        fused = rrf_fuse(
            bm25_ids,
            dense_ids,
            bm25_weight=float(bm25_weight),
            dense_weight=float(dense_weight) if dense_ids else 0.0,
        )
        bm25_rank = {cid: idx for idx, cid in enumerate(bm25_ids, start=1)}
        dense_rank = {cid: idx for idx, cid in enumerate(dense_ids, start=1)}
        results = []
        for cid, rrf_score in fused[:limit]:
            entry = dict(by_id[cid])
            entry["rrf_score"] = round(rrf_score, 8)
            entry["bm25_rank"] = bm25_rank.get(cid)
            entry["dense_rank"] = dense_rank.get(cid)
            entry["dense_score"] = dense_scores.get(cid)
            entry["untrusted_content"] = True
            results.append(entry)

        return {
            "query": query.strip(),
            "mode": "hybrid" if dense_ids else "bm25",
            "dense_used": bool(dense_ids),
            "degraded_reason": degraded_reason,
            "weights": {"bm25": float(bm25_weight), "dense": float(dense_weight)},
            "total": len(results),
            "results": results,
        }


__all__ = [
    "DocumentIndexError",
    "HybridSearch",
    "bm25_search_documents",
    "rrf_fuse",
    "sanitize_fts_query",
]
