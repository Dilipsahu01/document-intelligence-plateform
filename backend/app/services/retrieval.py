"""Hybrid search (pgvector + tsvector with RRF) and cloud cross-encoder reranking."""

import uuid
from dataclasses import dataclass
from sqlalchemy import func, select, text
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
    base_filters = [
        Chunk.tenant_id == tenant_id,
        Document.is_deleted.is_(False),
        Chunk.document_version_id == Document.active_version_id,
        Chunk.embedding.is_not(None),
    ]
    if document_ids:
        base_filters.append(Chunk.document_id.in_(document_ids))

    # 1. Dense pgvector cosine search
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
        )
        .join(Document, Document.id == Chunk.document_id)
        .where(*base_filters)
        .order_by(Chunk.embedding.cosine_distance(query_embedding))
        .limit(candidate_k)
    )
    dense_rows = (await session.execute(dense_stmt)).all()

    # 2. Lexical PostgreSQL tsvector search (OR-weighted tokens ranked by ts_rank_cd)
    or_tsquery = text(
        "to_tsquery('english', NULLIF(replace(plainto_tsquery('english', :q)::text, ' & ', ' | '), ''))"
    ).bindparams(q=query)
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
        )
        .join(Document, Document.id == Chunk.document_id)
        .where(
            *base_filters,
            text(
                "chunks.search_vector @@ to_tsquery('english', NULLIF(replace(plainto_tsquery('english', :q)::text, ' & ', ' | '), ''))"
            ).bindparams(q=query),
        )
        .order_by(func.ts_rank_cd(Chunk.search_vector, or_tsquery).desc())
        .limit(candidate_k)
    )
    lexical_rows = (await session.execute(lexical_stmt)).all()

    # 3. Reciprocal Rank Fusion (k = 60)
    rrf_k = 60
    fused: dict[uuid.UUID, RetrievedChunk] = {}

    for rank, row in enumerate(dense_rows, start=1):
        cid = row[0]
        fused[cid] = RetrievedChunk(
            chunk_id=str(cid),
            document_id=str(row[1]),
            document_version_id=str(row[2]),
            document_title=row[3],
            filename=row[4],
            page_number=row[5],
            bbox=row[6],
            content=row[7],
            rrf_score=1.0 / (rrf_k + rank),
        )

    for rank, row in enumerate(lexical_rows, start=1):
        cid = row[0]
        lex_score = 1.0 / (rrf_k + rank)
        if cid in fused:
            fused[cid].rrf_score += lex_score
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
                rrf_score=lex_score,
            )

    ranked = sorted(fused.values(), key=lambda c: c.rrf_score, reverse=True)[:candidate_k]
    if not ranked:
        return []

    # 4. Cloud Cross-Encoder Reranking (with graceful fallback to RRF order)
    if reranker is not None:
        try:
            rerank_results = await reranker.rerank(
                query,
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
