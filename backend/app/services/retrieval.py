# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Hybrid search (pgvector + tsvector with RRF) and cloud cross-encoder reranking."""

import uuid
from dataclasses import dataclass
from sqlalchemy import func, literal, select, text, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Chunk, Document
from app.services.providers.base import RerankProvider


@dataclass(slots=True)
class RetrievedChunk:
    """Ranked chunk with provenance metadata."""

    chunk_id: str
    document_id: str
    document_version_id: str
    document_title: str
    filename: str
    page_number: int | None
    bbox: dict | None
    content: str
    rrf_score: float
    rerank_score: float | None = None

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "document_version_id": self.document_version_id,
            "document_title": self.document_title,
            "filename": self.filename,
            "page_number": self.page_number,
            "bbox": self.bbox,
            "content": self.content,
            "rrf_score": self.rrf_score,
            "rerank_score": self.rerank_score,
        }


async def hybrid_search_multi(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    queries: list[str],
    query_embeddings: list[list[float]],
    rerank_query: str | None = None,
    candidate_k: int = 25,
    top_k: int = 8,
    reranker: RerankProvider | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> list[RetrievedChunk]:
    """Run batched dense + lexical search across multiple queries in one DB round-trip, deduplicate, and rerank."""
    if not queries or not query_embeddings:
        return []

    base_filters = [
        Chunk.tenant_id == tenant_id,
        Document.is_deleted.is_(False),
        Chunk.document_version_id == Document.active_version_id,
        Chunk.embedding.is_not(None),
    ]
    if document_ids:
        base_filters.append(Chunk.document_id.in_(document_ids))

    branches = []
    for idx, (q_text, q_emb) in enumerate(zip(queries, query_embeddings)):
        dense_order = Chunk.embedding.cosine_distance(q_emb)
        dense_stmt = (
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.document_version_id,
                Document.title,
                Document.filename,
                Chunk.page_number,
                Chunk.bbox,
                Chunk.content,
                func.row_number().over(order_by=dense_order).label("rank"),
            )
            .join(Document, Document.id == Chunk.document_id)
            .where(*base_filters)
            .order_by(dense_order)
            .limit(candidate_k)
        )
        branches.append(dense_stmt)

        ts_sql = (
            "to_tsquery('english', NULLIF(replace(plainto_tsquery('english', "
            f":q_{idx})::text, ' & ', ' | '), ''))"
        )
        or_tsquery = text(ts_sql).bindparams(**{f"q_{idx}": q_text})
        lexical_order = func.ts_rank_cd(Chunk.search_vector, or_tsquery).desc()
        lexical_stmt = (
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.document_version_id,
                Document.title,
                Document.filename,
                Chunk.page_number,
                Chunk.bbox,
                Chunk.content,
                func.row_number().over(order_by=lexical_order).label("rank"),
            )
            .join(Document, Document.id == Chunk.document_id)
            .where(
                *base_filters,
                text(f"chunks.search_vector @@ {ts_sql}").bindparams(**{f"q_{idx}": q_text}),
            )
            .order_by(lexical_order)
            .limit(candidate_k)
        )
        branches.append(lexical_stmt)

    # Execute all dense + lexical branches in a single DB round-trip and deduplicate via RRF
    combined_stmt = union_all(*branches) if len(branches) > 1 else branches[0]
    rows = (await session.execute(combined_stmt)).all()

    rrf_k = 60
    fused: dict[uuid.UUID, RetrievedChunk] = {}
    for row in rows:
        cid = row[0]
        rank = int(row[8])
        score = 1.0 / (rrf_k + rank)
        if cid in fused:
            fused[cid].rrf_score += score
        else:
            fused[cid] = RetrievedChunk(
                chunk_id=str(cid),
                document_id=str(row[1]),
                document_version_id=str(row[2]),
                document_title=row[3],
                filename=row[4],
                page_number=row[5],
                bbox=row[6],
                content=row[7],
                rrf_score=score,
            )

    ranked = sorted(fused.values(), key=lambda c: c.rrf_score, reverse=True)[:candidate_k]
    if not ranked:
        return []

    # Cloud Cross-Encoder Reranking (with graceful fallback to RRF order)
    if reranker is not None:
        try:
            rerank_results = await reranker.rerank(
                rerank_query or queries[0],
                [c.content for c in ranked],
                top_n=top_k,
            )
            reranked: list[RetrievedChunk] = []
            for rr in rerank_results:
                if 0 <= rr.index < len(ranked):
                    item = ranked[rr.index]
                    item.rerank_score = rr.score
                    reranked.append(item)
            if reranked:
                return reranked
        except Exception:
            pass

    return ranked[:top_k]


async def hybrid_search(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    query_embedding: list[float],
    candidate_k: int = 25,
    top_k: int = 8,
    reranker: RerankProvider | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> list[RetrievedChunk]:
    """Run dense + lexical search on active, non-deleted chunks, fuse with RRF, and rerank."""
    return await hybrid_search_multi(
        session,
        tenant_id=tenant_id,
        queries=[query],
        query_embeddings=[query_embedding],
        rerank_query=query,
        candidate_k=candidate_k,
        top_k=top_k,
        reranker=reranker,
        document_ids=document_ids,
    )
