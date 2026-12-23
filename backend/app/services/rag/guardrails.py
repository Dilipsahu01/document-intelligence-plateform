# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Retrieval confidence gate, multi-query retry, and post-generation grounding checks."""

import re
import uuid
from dataclasses import dataclass
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.providers.base import EmbeddingProvider, LLMProvider, RerankProvider
from app.services.retrieval import RetrievedChunk, hybrid_search, hybrid_search_multi

_CHUNK_LABEL_PATTERN = re.compile(r"\[chunk_\d+\]")
_NUMBER_PATTERN = re.compile(r"\b\d+(?:[.,]\d+)?%?")
_CODE_PATTERN = re.compile(r"\b[A-Z]{2,}-\d+(?:-[A-Z0-9]+)?\b")


@dataclass(slots=True)
class ConfidenceGateResult:
    """Output of retrieval with confidence gating and optional multi-query retry."""

    chunks: list[RetrievedChunk]
    low_confidence: bool
    top_score: float | None
    retried: bool = False


async def generate_query_expansions(
    query: str,
    llm: LLMProvider,
    *,
    fast_model: str | None = None,
) -> list[str]:
    """Generate 2 alternative search queries for low-confidence retrieval retry."""
    prompt = (
        "Generate exactly 2 alternative search queries (one per line, no numbering or bullets) "
        "to find the answer to this question using different keywords or phrasing. "
        "If the question mentions a fiscal year (e.g., FY2023 or fiscal 2023), include a query "
        "with the adjacent fiscal-year label and period-end date phrasing (e.g., 'fiscal 2022 "
        "ended January 2023'):\n\n"
        f"Question: {query}"
    )
    try:
        raw = await llm.generate(
            [{"role": "user", "content": prompt}],
            model=fast_model,
            temperature=0.2,
            max_tokens=128,
        )
        lines = [line.strip("-•* 0123456789.") for line in raw.splitlines() if line.strip()]
        return [line for line in lines if line][:2]
    except Exception:
        return []


async def retrieve_with_confidence_gate(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    embedder: EmbeddingProvider,
    llm: LLMProvider,
    reranker: RerankProvider | None = None,
    confidence_threshold: float = 0.25,
    expansion_threshold: float = 0.55,
    fast_model: str | None = None,
    document_ids: list[uuid.UUID] | None = None,
    top_k: int = 8,
) -> ConfidenceGateResult:
    """Run hybrid search + rerank, retrying once with 2 batched query expansions if top_score < expansion_threshold."""
    q_vecs = await embedder.embed_texts([query], task="retrieval.query")
    chunks = await hybrid_search(
        session,
        tenant_id=tenant_id,
        query=query,
        query_embedding=q_vecs[0],
        reranker=reranker,
        document_ids=document_ids,
        top_k=top_k,
    )

    top_score = chunks[0].rerank_score if chunks else None
    if not chunks or (
        reranker is not None and top_score is not None and top_score < expansion_threshold
    ):
        expansions = await generate_query_expansions(query, llm, fast_model=fast_model)
        if expansions:
            fused_by_id: dict[str, RetrievedChunk] = {c.chunk_id: c for c in chunks}
            exp_vecs = await embedder.embed_texts(expansions, task="retrieval.query")
            alt_chunks = await hybrid_search_multi(
                session,
                tenant_id=tenant_id,
                queries=expansions,
                query_embeddings=exp_vecs,
                rerank_query=query,
                reranker=reranker,
                document_ids=document_ids,
                top_k=top_k,
            )
            for c in alt_chunks:
                existing = fused_by_id.get(c.chunk_id)
                if existing is None or (c.rerank_score or 0.0) > (existing.rerank_score or 0.0):
                    fused_by_id[c.chunk_id] = c

            chunks = sorted(
                fused_by_id.values(),
                key=lambda c: (c.rerank_score if c.rerank_score is not None else c.rrf_score),
                reverse=True,
            )[:top_k]
            top_score = chunks[0].rerank_score if chunks else None

            low_conf = not chunks or (
                reranker is not None
                and top_score is not None
                and top_score < confidence_threshold
            )
            return ConfidenceGateResult(
                chunks=chunks,
                low_confidence=low_conf,
                top_score=top_score,
                retried=True,
            )

        low_conf = not chunks or (
            reranker is not None
            and top_score is not None
            and top_score < confidence_threshold
        )
        return ConfidenceGateResult(
            chunks=chunks,
            low_confidence=low_conf,
            top_score=top_score,
            retried=False,
        )

    return ConfidenceGateResult(
        chunks=chunks,
        low_confidence=False,
        top_score=top_score,
        retried=False,
    )


def check_grounding(answer_text: str, cited_chunks: list[RetrievedChunk]) -> bool:
    """Return True (grounding_warning) if answer contains ungrounded numbers/codes or lacks valid citations."""
    cleaned_answer = _CHUNK_LABEL_PATTERN.sub("", answer_text)
    answer_numbers = {
        m.group(0).replace(",", "")
        for m in _NUMBER_PATTERN.finditer(cleaned_answer)
    }
    answer_codes = {m.group(0) for m in _CODE_PATTERN.finditer(cleaned_answer)}

    if not cited_chunks:
        # Warn if the answer asserts specific numbers or codes without any valid citations
        return bool(answer_numbers or answer_codes)

    combined_context = " ".join(c.content for c in cited_chunks)
    normalized_context = combined_context.replace(",", "")

    for num in answer_numbers:
        if num not in normalized_context:
            return True

    for code in answer_codes:
        if code not in combined_context:
            return True

    return False
