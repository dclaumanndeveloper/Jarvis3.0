"""Sugestões revisadas de contexto com teto rígido de tokens e detecção de injection (Fase 18.4).

- Combina entradas de ``LocalMemoryIndex`` e trechos de ``DocumentIndex`` sob teto explícito de
  tokens (``max_tokens``) e de quantidade (``limit <= 8``).
- Nunca injeta automaticamente em ``/v1/turns``: o usuário escolhe os IDs sugeridos e aprova via
  ``/v1/context-proposals`` de uso único.
"""

from __future__ import annotations

from .document_index import DocumentIndex
from .hybrid_search import bm25_search_documents
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

DEFAULT_MAX_TOKENS = 1024
MIN_MAX_TOKENS = 64
MAX_MAX_TOKENS = 4096
MAX_SUGGESTIONS = 8
MAX_EXCERPT_CHARS = 800


def estimate_tokens(text: str) -> int:
    """Estimativa determinística de tokens (~4 caracteres por token)."""
    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + 3) // 4)


def suggest_context(
    query: str,
    *,
    memory=None,
    documents: DocumentIndex | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    limit: int = MAX_SUGGESTIONS,
) -> dict:
    """Retorna candidatos de contexto ranqueados respeitando ``max_tokens`` e ``limit``."""
    if not isinstance(query, str) or not query.strip() or len(query.strip()) > 500:
        raise ValueError("Informe uma consulta de 1 a 500 caracteres.")
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int):
        raise ValueError("max_tokens deve ser um inteiro.")
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit deve ser um inteiro.")

    clean_query = query.strip()
    token_cap = max(MIN_MAX_TOKENS, min(MAX_MAX_TOKENS, max_tokens))
    item_cap = max(1, min(MAX_SUGGESTIONS, limit))

    candidates: list[dict] = []

    if memory is not None:
        try:
            mem_hits = memory.search(clean_query, limit=min(20, item_cap * 2))
        except Exception:
            mem_hits = ()
        for rank, entry in enumerate(mem_hits, start=1):
            masked, _ = mask_secrets(entry.excerpt[:MAX_EXCERPT_CHARS], include_pii=False)
            inj = inspect_untrusted_text(masked, source=f"memory:{entry.source}")
            candidates.append(
                {
                    "kind": "memory",
                    "id": entry.id,
                    "source": entry.source,
                    "title": entry.title,
                    "excerpt": masked,
                    "score": round(1.0 / rank, 6),
                    "token_estimate": estimate_tokens(f"{entry.title}\n{masked}"),
                    "injection_suspicious": bool(inj["suspicious"]),
                    "injection_reasons": [s["kind"] for s in inj.get("signals", [])],
                    "untrusted_content": True,
                }
            )

    if documents is not None:
        try:
            doc_hits = bm25_search_documents(
                documents, clean_query, limit=min(20, item_cap * 2)
            )
        except ValueError:
            doc_hits = []
        for rank, chunk in enumerate(doc_hits, start=1):
            raw_excerpt = str(chunk.get("text", ""))[:MAX_EXCERPT_CHARS]
            masked, _ = mask_secrets(raw_excerpt, include_pii=False)
            inj = inspect_untrusted_text(masked, source="document_suggestion")
            reasons = [s["kind"] for s in inj.get("signals", [])]
            if chunk.get("injection_suspicious") and not reasons:
                reasons = ["flagged_at_index"]
            candidates.append(
                {
                    "kind": "document_chunk",
                    "id": chunk["chunk_id"],
                    "source": "document",
                    "title": chunk["title"],
                    "path": chunk.get("path", ""),
                    "excerpt": masked,
                    "score": round(float(chunk.get("bm25_score", 0.0)) + (1.0 / rank), 6),
                    "token_estimate": estimate_tokens(f"{chunk['title']}\n{masked}"),
                    "injection_suspicious": bool(
                        inj["suspicious"] or chunk.get("injection_suspicious")
                    ),
                    "injection_reasons": reasons,
                    "untrusted_content": True,
                }
            )

    candidates.sort(key=lambda item: (-item["score"], item["kind"], item["id"]))

    selected: list[dict] = []
    used_tokens = 0
    for item in candidates:
        if len(selected) >= item_cap:
            break
        cost = int(item["token_estimate"])
        if cost <= 0:
            continue
        if used_tokens + cost > token_cap:
            continue
        selected.append(item)
        used_tokens += cost

    return {
        "query": clean_query,
        "max_tokens": token_cap,
        "limit": item_cap,
        "estimated_tokens": used_tokens,
        "suggestions": selected,
        "untrusted_content": True,
        "auto_injected": False,
    }
