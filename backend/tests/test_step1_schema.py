# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Step 1 verification: Alembic migrations, pgvector + tsvector schema, and constraints."""

import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.db.models import (
    Chunk,
    Conversation,
    Document,
    DocumentVersion,
    IngestionJob,
    Message,
    Tenant,
)
from app.db.session import create_engine_and_sessionmaker
from app.main import app


def test_health_endpoint() -> None:
    """Verify the FastAPI health endpoint responds cleanly."""
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_schema_tables_indexes_and_pgvector_tsvector() -> None:
    """Verify pgvector extension, tsvector computed column, HNSW & GIN indexes, and constraints."""
    engine, session_factory = create_engine_and_sessionmaker()
    try:
        async with session_factory() as session:
            # 1. Verify pgvector extension is installed
            ext = await session.scalar(
                text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            )
            assert ext == "vector"

            # 2. Verify HNSW and GIN indexes exist on chunks
            indexes = (
                await session.scalars(
                    text("SELECT indexname FROM pg_indexes WHERE tablename = 'chunks'")
                )
            ).all()
            assert "ix_chunks_search_vector" in indexes
            assert "ix_chunks_embedding_hnsw" in indexes

            # 3. Create Tenant -> Document -> DocumentVersion -> Chunk -> IngestionJob -> Conversation -> Message
            tenant = Tenant(name="Acme Corp", slug=f"acme-{uuid.uuid4().hex[:8]}")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

            doc = Document(
                tenant_id=tenant.id,
                title="Q3 Financial Report",
                filename="q3_report.pdf",
                mime_type="application/pdf",
            )
            session.add(doc)
            await session.flush()

            v1 = DocumentVersion(
                document_id=doc.id,
                tenant_id=tenant.id,
                version_number=1,
                content_hash="a" * 64,
                storage_key=f"{tenant.id}/{doc.id}/v1/q3_report.pdf",
                file_size_bytes=1024,
                page_count=3,
                status="indexed",
            )
            session.add(v1)
            await session.flush()

            # Atomic active_version_id pointer switch
            doc.active_version_id = v1.id

            embedding_vec = [0.01] * 1024
            chunk = Chunk(
                tenant_id=tenant.id,
                document_id=doc.id,
                document_version_id=v1.id,
                chunk_index=0,
                content="APAC Q3 revenue grew by 24 percent year over year.",
                content_hash="b" * 64,
                page_number=1,
                bbox={"x0": 0.1, "y0": 0.2, "x1": 0.9, "y1": 0.3},
                embedding=embedding_vec,
            )
            session.add(chunk)

            job = IngestionJob(
                tenant_id=tenant.id,
                document_id=doc.id,
                document_version_id=v1.id,
                status="indexed",
                total_pages=3,
                processed_pages=3,
            )
            session.add(job)

            convo = Conversation(tenant_id=tenant.id, title="Q3 Review")
            session.add(convo)
            await session.flush()

            msg = Message(
                conversation_id=convo.id,
                tenant_id=tenant.id,
                role="assistant",
                content="APAC revenue grew by 24% [chunk_0].",
                citations=[{"chunk_id": str(chunk.id), "page": 1}],
                trace_id="trace-123",
            )
            session.add(msg)
            await session.commit()

            # 4. Verify tsvector computed column works for full-text search
            fts_match = await session.scalar(
                select(Chunk.id).where(
                    Chunk.tenant_id == tenant.id,
                    text("search_vector @@ plainto_tsquery('english', 'APAC revenue')"),
                )
            )
            assert fts_match == chunk.id

            # 5. Verify pgvector cosine distance query works
            vec_match = await session.scalar(
                select(Chunk.id)
                .where(Chunk.tenant_id == tenant.id)
                .order_by(Chunk.embedding.cosine_distance(embedding_vec))
                .limit(1)
            )
            assert vec_match == chunk.id

            # 6. Verify per-tenant content_hash uniqueness constraint
            dup_doc = Document(
                tenant_id=tenant.id,
                title="Duplicate",
                filename="dup.pdf",
                mime_type="application/pdf",
            )
            session.add(dup_doc)
            await session.flush()

            dup_version = DocumentVersion(
                document_id=dup_doc.id,
                tenant_id=tenant.id,
                version_number=1,
                content_hash="a" * 64,
                storage_key="dup",
                file_size_bytes=1024,
            )
            session.add(dup_version)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()

            # Cleanup test tenant (cascades to all child rows)
            async with session_factory() as cleanup_session:
                t = await cleanup_session.get(Tenant, tenant_id)
                if t:
                    await cleanup_session.delete(t)
                    await cleanup_session.commit()
    finally:
        await engine.dispose()
