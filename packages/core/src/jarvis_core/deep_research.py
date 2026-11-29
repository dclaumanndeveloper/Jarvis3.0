"""Pesquisa profunda limitada (1 a 3 saltos) com citações literais verificáveis (Fase 18.3).

- Executa buscas locais delimitadas em ``DocumentIndex`` (BM25/híbrida) e lê apenas um
  instantâneo somente-leitura das fontes já lidas em ``WebResearch`` (nunca dispara fetch).
- Classifica cada afirmação do relatório como ``"cited"`` (com ``quote`` literal verificada no
  texto-fonte e ``citation_id``) ou ``"opinion"`` explícita quando não há lastro literal.
- A revisão prévia (``prepare``) mascara segredos/PII via ``secret_scanner`` e inspeciona
  sinais de prompt injection antes de qualquer síntese ou exposição externa.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections import Counter
from copy import deepcopy
from threading import RLock

from .document_index import DocumentIndex
from .hybrid_search import HybridSearch
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets

MIN_HOPS = 1
MAX_HOPS = 3
MAX_SOURCES_PER_HOP = 6
MAX_TOTAL_SOURCES = 12
MAX_EXCERPT_CHARS = 500
MAX_PENDING = 4
REVIEW_TTL_S = 300.0
_TERM_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]{5,}")
_STOPWORDS = frozenset(
    {
        "sobre",
        "para",
        "como",
        "entre",
        "antes",
        "depois",
        "todos",
        "todas",
        "pelos",
        "pelas",
        "muito",
        "pouco",
        "arquivo",
        "arquivos",
        "documento",
        "documentos",
        "trecho",
        "trechos",
        "would",
        "could",
        "should",
        "there",
        "their",
        "about",
        "which",
        "where",
    }
)


class DeepResearchError(ValueError):
    """Erro de validação ou execução na pesquisa profunda."""


def _next_hop_query(base_terms: set[str], collected: list[dict]) -> str | None:
    counts: Counter[str] = Counter()
    for src in collected:
        for tok in _TERM_RE.findall(src.get("masked_text", "")):
            low = tok.casefold()
            if low in base_terms or low in _STOPWORDS:
                continue
            counts[low] += 1
    top = [term for term, _ in counts.most_common(4)]
    if not top:
        return None
    base_terms.update(top)
    return " ".join(top)


def _literal_quote(text: str, preferred_terms: set[str]) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]
    for sentence in sentences:
        low = sentence.casefold()
        if any(term in low for term in preferred_terms):
            return sentence[:240]
    return (sentences[0] if sentences else clean)[:240]


class DeepResearch:
    """Capacidade revisada ``deep_research`` com saltos limitados e citações auditáveis."""

    def __init__(
        self,
        documents: DocumentIndex,
        *,
        research=None,
        memory=None,
        semantic=None,
        clock=time.monotonic,
    ) -> None:
        self.documents = documents
        self.research = research
        self.memory = memory
        self.semantic = semantic
        self._clock = clock
        self._lock = RLock()
        self._pending: dict[str, dict] = {}
        self._last_report: dict | None = None

    def _expire(self) -> None:
        now = self._clock()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def discard(self) -> None:
        with self._lock:
            self._pending.clear()

    def reset(self) -> None:
        with self._lock:
            self._pending.clear()
            self._last_report = None

    def status(self) -> dict:
        with self._lock:
            self._expire()
            return {
                "available": True,
                "max_hops_limit": MAX_HOPS,
                "pending_reviews": len(self._pending),
                "last_report": deepcopy(self._last_report),
            }

    def _web_sources_snapshot(self) -> list[dict]:
        """Lê apenas fontes já armazenadas em ``WebResearch``, sem nunca buscar rede."""
        if self.research is None:
            return []
        try:
            snap = self.research.status()
        except (AttributeError, OSError, ValueError, TypeError):
            return []
        sources = snap.get("read_sources") if isinstance(snap, dict) else None
        return list(sources) if isinstance(sources, list) else []

    def _gather(self, query: str, hops: int, claims: list[str]) -> dict:
        searcher = HybridSearch(
            self.documents,
            memory=self.memory,
            semantic=self.semantic,
        )
        seen_ids: set[str] = set()
        sources: list[dict] = []
        base_terms = {t.casefold() for t in re.findall(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]+", query)}
        redactions_count = 0
        injection_warnings: list[dict] = []
        current_query: str | None = query
        hops_executed = 0

        for hop in range(1, hops + 1):
            if not current_query or len(sources) >= MAX_TOTAL_SOURCES:
                break
            hops_executed = hop
            res = searcher.search(
                current_query,
                limit=MAX_SOURCES_PER_HOP,
                use_dense=False,
            )
            for item in res.get("results", []):
                cid = f"doc:{item['chunk_id']}"
                if cid in seen_ids or len(sources) >= MAX_TOTAL_SOURCES:
                    continue
                seen_ids.add(cid)
                raw_text = str(item.get("text", ""))
                masked, redacted = mask_secrets(raw_text, include_pii=True)
                redactions_count += len(redacted)
                inj = inspect_untrusted_text(masked, source="deep_research_doc")
                if inj["suspicious"] or item.get("injection_suspicious"):
                    reasons = [s["kind"] for s in inj.get("signals", [])]
                    injection_warnings.append(
                        {
                            "citation_id": cid,
                            "title": item.get("title", ""),
                            "reasons": reasons or ["flagged_at_index"],
                        }
                    )
                sources.append(
                    {
                        "citation_id": cid,
                        "source_kind": "document",
                        "hop": hop,
                        "title": item.get("title", ""),
                        "location": item.get("path", ""),
                        "masked_text": masked,
                        "excerpt": masked[:MAX_EXCERPT_CHARS],
                        "redacted_count": len(redacted),
                        "injection_suspicious": bool(
                            inj["suspicious"] or item.get("injection_suspicious")
                        ),
                        "untrusted_content": True,
                    }
                )

            if hop == 1:
                for ws in self._web_sources_snapshot():
                    if len(sources) >= MAX_TOTAL_SOURCES:
                        break
                    raw_web = " ".join(
                        [
                            str(ws.get("title", "")),
                            str(ws.get("snippet", "")),
                            str(ws.get("text", "")),
                        ]
                    ).strip()
                    low_web = raw_web.casefold()
                    if not raw_web or not any(term in low_web for term in base_terms):
                        continue
                    wid = f"web:{ws.get('source_id', len(sources) + 1)}"
                    if wid in seen_ids:
                        continue
                    seen_ids.add(wid)
                    masked_w, redacted_w = mask_secrets(raw_web, include_pii=True)
                    redactions_count += len(redacted_w)
                    inj_w = inspect_untrusted_text(masked_w, source="deep_research_web")
                    if inj_w["suspicious"]:
                        injection_warnings.append(
                            {
                                "citation_id": wid,
                                "title": str(ws.get("title", ws.get("url", ""))),
                                "reasons": [s["kind"] for s in inj_w.get("signals", [])],
                            }
                        )
                    sources.append(
                        {
                            "citation_id": wid,
                            "source_kind": "web_cache",
                            "hop": 1,
                            "title": str(ws.get("title", ws.get("url", wid))),
                            "location": str(ws.get("url", "")),
                            "masked_text": masked_w,
                            "excerpt": masked_w[:MAX_EXCERPT_CHARS],
                            "redacted_count": len(redacted_w),
                            "injection_suspicious": bool(inj_w["suspicious"]),
                            "untrusted_content": True,
                        }
                    )

            current_query = _next_hop_query(base_terms, sources)

        statements: list[dict] = []
        for src in sources:
            quote = _literal_quote(src["masked_text"], base_terms)
            if quote and quote in src["masked_text"]:
                statements.append(
                    {
                        "text": quote,
                        "classification": "cited",
                        "verified": True,
                        "citation_id": src["citation_id"],
                        "quote": quote,
                        "title": src["title"],
                        "location": src["location"],
                        "hop": src["hop"],
                        "untrusted_content": True,
                    }
                )
            else:
                statements.append(
                    {
                        "text": f"Fonte {src['title']} sem trecho textual verificável.",
                        "classification": "opinion",
                        "verified": False,
                        "citation_id": None,
                        "quote": None,
                        "label": "Opinião / sem citação literal verificada",
                        "untrusted_content": True,
                    }
                )

        for claim in claims:
            clean_claim = " ".join(claim.split())
            if not clean_claim:
                continue
            matched = next(
                (s for s in sources if clean_claim in s["masked_text"]),
                None,
            )
            if matched is not None:
                statements.append(
                    {
                        "text": clean_claim,
                        "classification": "cited",
                        "verified": True,
                        "citation_id": matched["citation_id"],
                        "quote": clean_claim,
                        "title": matched["title"],
                        "location": matched["location"],
                        "hop": matched["hop"],
                        "untrusted_content": True,
                    }
                )
            else:
                statements.append(
                    {
                        "text": clean_claim,
                        "classification": "opinion",
                        "verified": False,
                        "citation_id": None,
                        "quote": None,
                        "label": "Opinião / sem citação literal verificada",
                        "untrusted_content": True,
                    }
                )

        if not statements:
            statements.append(
                {
                    "text": f"Nenhuma fonte indexada comprovou '{query}'.",
                    "classification": "opinion",
                    "verified": False,
                    "citation_id": None,
                    "quote": None,
                    "label": "Opinião / sem citação literal verificada",
                    "untrusted_content": False,
                }
            )

        return {
            "query": query,
            "requested_hops": hops,
            "hops_executed": hops_executed,
            "redactions_count": redactions_count,
            "injection_warnings": injection_warnings,
            "sources": [
                {k: v for k, v in s.items() if k != "masked_text"} for s in sources
            ],
            "statements": statements,
            "untrusted_content": True,
        }

    def prepare(self, action: str | None = None, parameters: dict | None = None) -> dict:
        if not isinstance(parameters, dict):
            raise DeepResearchError("Parâmetros inválidos para pesquisa profunda.")
        action_name = action or str(parameters.get("action") or "research")
        if action_name != "research":
            raise DeepResearchError("Ação de pesquisa profunda inválida.")

        query = parameters.get("query")
        if not isinstance(query, str) or not query.strip() or len(query.strip()) > 500:
            raise DeepResearchError("Informe uma consulta de 1 a 500 caracteres.")
        query = query.strip()

        raw_hops = parameters.get("max_hops", 2)
        if not isinstance(raw_hops, int) or isinstance(raw_hops, bool):
            raise DeepResearchError("Número de saltos deve ser um inteiro.")
        hops = max(MIN_HOPS, min(MAX_HOPS, raw_hops))

        raw_claims = parameters.get("claims", [])
        if raw_claims is None:
            raw_claims = []
        if not isinstance(raw_claims, list) or len(raw_claims) > 10:
            raise DeepResearchError("Lista de afirmações deve ter no máximo 10 itens.")
        claims = [str(c).strip() for c in raw_claims if isinstance(c, str) and c.strip()]

        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise DeepResearchError("Confirme ou descarte revisões de pesquisa anteriores.")

            gathered = self._gather(query, hops, claims)
            preview = {
                "action": "research",
                "query": query,
                "requested_hops": hops,
                "hops_executed": gathered["hops_executed"],
                "sources_count": len(gathered["sources"]),
                "redactions_count": gathered["redactions_count"],
                "injection_warnings": gathered["injection_warnings"],
                "untrusted_content": True,
                "sources_preview": [
                    {
                        "citation_id": s["citation_id"],
                        "source_kind": s["source_kind"],
                        "hop": s["hop"],
                        "title": s["title"],
                        "excerpt": s["excerpt"][:180],
                        "injection_suspicious": s["injection_suspicious"],
                    }
                    for s in gathered["sources"]
                ],
                "effect": (
                    f"Consolidar relatório local com {len(gathered['sources'])} fonte(s) "
                    f"em {gathered['hops_executed']} salto(s), "
                    f"{gathered['redactions_count']} mascaramento(s) de segredo/PII e "
                    f"{len(gathered['injection_warnings'])} alerta(s) de injection."
                ),
            }
            payload = {
                "action": "research",
                "report": {
                    **gathered,
                    "cited_count": sum(
                        1 for st in gathered["statements"] if st["classification"] == "cited"
                    ),
                    "opinion_count": sum(
                        1 for st in gathered["statements"] if st["classification"] == "opinion"
                    ),
                    "automatic_web_fetch": False,
                },
            }
            request_id = secrets.token_hex(16)
            digest_hex = hashlib.sha256(
                f"{request_id}:{query}:{hops}:{len(gathered['sources'])}".encode("utf-8")
            ).hexdigest()
            self._pending[request_id] = {
                "payload": payload,
                "hash": digest_hex,
                "preview": preview,
                "expires": self._clock() + REVIEW_TTL_S,
            }
            return {
                "request_id": request_id,
                "payload_hash": digest_hex,
                "preview": preview,
                "expires_in": int(REVIEW_TTL_S),
            }

    def summary(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise DeepResearchError("Revisão de pesquisa profunda expirada ou alterada.")
            return str(entry["preview"]["effect"])

    def action(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise DeepResearchError("Revisão de pesquisa profunda expirada ou alterada.")
            return str(entry["payload"]["action"])

    def __call__(self, proposal) -> ExecutionReceipt:
        if proposal.capability != "deep_research":
            return ExecutionReceipt(
                EffectState.FAILED,
                "Capacidade de pesquisa profunda inválida.",
                {"execution_skipped": True},
            )
        with self._lock:
            self._expire()
            entry = self._pending.pop(proposal.parameters.get("request_id"), None)
            if entry is None or entry["hash"] != proposal.parameters.get("payload_hash"):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Revisão de pesquisa profunda ausente, expirada ou alterada.",
                    {"execution_skipped": True},
                )
            report = deepcopy(entry["payload"]["report"])
            self._last_report = report
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                (
                    f"Pesquisa profunda concluída: {report['cited_count']} afirmação(ões) "
                    f"citada(s), {report['opinion_count']} opinião(ões) rotulada(s)."
                ),
                {"state_verified": True, "report": report},
            )
