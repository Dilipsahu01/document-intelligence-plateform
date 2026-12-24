# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Step 3 verification: hybrid search (pgvector+tsvector), reranker, cache invalidation, and deletion saga."""

import uuid
import httpx
from httpx import ASGITransport
import pytest
from sqlalchemy import select, text

from app.config import get_settings
from app.db.models import Chunk, Document, DocumentVersion, Tenant
from app.db.session import create_engine_and_sessionmaker, set_tenant_rls
from app.main import app
from app.services.cache import RedisCacheService, SlidingWindowRateLimiter
from app.services.providers.base import RerankProvider, RerankResult
from app.services.retrieval import hybrid_search


class FakeReranker(RerankProvider):
    """Reverse-order reranker to verify rerank_score propagation."""

    async def rerank(
        self, query: str, documents: list[str], *, top_n: int = 5
    ) -> list[RerankResult]:
        results = [
            RerankResult(index=i, score=round(0.95 - i * 0.1, 2))
            for i in range(min(top_n, len(documents)))
        ]
        # Prefer any document containing "SKU-9941"
        for idx, doc in enumerate(documents):
            if "SKU-9941" in doc:
                return [RerankResult(index=idx, score=0.99)] + [
                    r for r in results if r.index != idx
                ][: top_n - 1]
        return results


@pytest.mark.asyncio
async def test_hybrid_search_rerank_versioning_and_hard_deletion() -> None:
    """Verify RRF hybrid search, active-version filtering, reranking, and zero-zombie deletion."""
    settings = get_settings()
    engine, session_factory = create_engine_and_sessionmaker()
    cache = RedisCacheService(settings.redis_url)

    async with session_factory() as session:
        t1 = Tenant(name="Tenant One", slug=f"t1-{uuid.uuid4().hex[:8]}")
        t2 = Tenant(name="Tenant Two", slug=f"t2-{uuid.uuid4().hex[:8]}")
        session.add_all([t1, t2])
        await session.flush()
        t1_id, t2_id = t1.id, t2.id

        # Document 1 in Tenant 1 with v1 (stale) and v2 (active)
        doc1 = Document(
            tenant_id=t1_id,
            title="Inventory Spec",
            filename="inventory.pdf",
            mime_type="application/pdf",
        )
        session.add(doc1)
        await session.flush()
        doc1_id = doc1.id

        v1 = DocumentVersion(
            document_id=doc1_id,
            tenant_id=t1_id,
            version_number=1,
            content_hash=uuid.uuid4().hex + "0" * 32,
            storage_key=f"{t1_id}/{doc1_id}/v1/inventory.pdf",
            file_size_bytes=100,
            status="indexed",
        )
        v2 = DocumentVersion(
            document_id=doc1_id,
            tenant_id=t1_id,
            version_number=2,
            content_hash=uuid.uuid4().hex + "1" * 32,
            storage_key=f"{t1_id}/{doc1_id}/v2/inventory.pdf",
            file_size_bytes=120,
            status="indexed",
        )
        session.add_all([v1, v2])
        await session.flush()
        doc1.active_version_id = v2.id

        vec = [0.02] * 1024
        session.add_all(
            [
                Chunk(
                    tenant_id=t1_id,
                    document_id=doc1_id,
                    document_version_id=v1.id,
                    chunk_index=0,
                    content="OLD_V1_ZOMBIE: Deprecated SKU-0000 pricing.",
                    content_hash="1" * 64,
                    page_number=1,
                    embedding=vec,
                ),
                Chunk(
                    tenant_id=t1_id,
                    document_id=doc1_id,
                    document_version_id=v2.id,
                    chunk_index=0,
                    content="General overview of warehouse logistics.",
                    content_hash="2" * 64,
                    page_number=1,
                    embedding=vec,
                ),
                Chunk(
                    tenant_id=t1_id,
                    document_id=doc1_id,
                    document_version_id=v2.id,
                    chunk_index=1,
                    content="Exact item SKU-9941 is stocked in Singapore.",
                    content_hash="3" * 64,
                    page_number=2,
                    embedding=vec,
                ),
            ]
        )

        # Document 2 in Tenant 2 (must NEVER leak into Tenant 1 results)
        doc2 = Document(
            tenant_id=t2_id,
            title="Secret T2 Doc",
            filename="secret.pdf",
            mime_type="application/pdf",
        )
        session.add(doc2)
        await session.flush()
        v_t2 = DocumentVersion(
            document_id=doc2.id,
            tenant_id=t2_id,
            version_number=1,
            content_hash=uuid.uuid4().hex + "2" * 32,
            storage_key=f"{t2_id}/{doc2.id}/v1/secret.pdf",
            file_size_bytes=100,
            status="indexed",
        )
        session.add(v_t2)
        await session.flush()
        doc2.active_version_id = v_t2.id
        session.add(
            Chunk(
                tenant_id=t2_id,
                document_id=doc2.id,
                document_version_id=v_t2.id,
                chunk_index=0,
                content="TENANT2_SECRET SKU-9941 confidential data.",
                content_hash="4" * 64,
                page_number=1,
                embedding=vec,
            )
        )
        await session.commit()

    try:
        async with session_factory() as session:
            results = await hybrid_search(
                session,
                tenant_id=t1_id,
                query="SKU-9941",
                query_embedding=vec,
                reranker=FakeReranker(),
                top_k=5,
            )
            assert len(results) == 2
            assert all(r.document_id == str(doc1_id) for r in results)
            assert not any("OLD_V1_ZOMBIE" in r.content for r in results)
            assert not any("TENANT2_SECRET" in r.content for r in results)
            assert results[0].rerank_score == 0.99
            assert "SKU-9941" in results[0].content

        # Cache the result tagged with doc1_id
        cache_key = cache.build_query_key(t1_id, "SKU-9941")
        await cache.set_json(
            cache_key,
            [r.to_dict() for r in results],
            tenant_id=t1_id,
            document_ids=[str(doc1_id)],
        )
        assert await cache.get_json(cache_key) is not None

        # Hard-delete doc1 via API -> must purge DB chunks AND Redis cache
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            del_res = await client.delete(
                f"/api/documents/{doc1_id}",
                headers={"X-Tenant-ID": str(t1_id)},
            )
            assert del_res.status_code == 200
            del_body = del_res.json()
            assert del_body["deleted"] is True
            assert del_body["residual_chunks"] == 0

        # Verify cache entry was purged
        assert await cache.get_json(cache_key) is None

        # Verify hybrid search returns 0 results for Tenant 1
        async with session_factory() as session:
            after = await hybrid_search(
                session,
                tenant_id=t1_id,
                query="SKU-9941",
                query_embedding=vec,
                top_k=5,
            )
            assert after == []
    finally:
        await cache.close()
        async with session_factory() as session:
            for tid in (t1_id, t2_id):
                t = await session.get(Tenant, tid)
                if t:
                    await session.delete(t)
            await session.commit()
        await engine.dispose()


@pytest.mark.asyncio
async def test_sliding_window_rate_limiter() -> None:
    """Verify Redis sliding-window rate limiter blocks excess requests."""
    settings = get_settings()
    limiter = SlidingWindowRateLimiter(settings.redis_url, max_requests=3, window_seconds=60)
    tenant_id = uuid.uuid4()
    try:
        for _ in range(3):
            allowed, retry_after = await limiter.check(tenant_id)
            assert allowed is True
            assert retry_after == 0

        allowed, retry_after = await limiter.check(tenant_id)
        assert allowed is False
        assert retry_after >= 1
    finally:
        await limiter.close()


@pytest.mark.asyncio
async def test_rls_enforces_tenant_isolation() -> None:
    """Verify PostgreSQL RLS is enabled, forced, and isolates rows across tenants."""
    engine, session_factory = create_engine_and_sessionmaker()
    t1_id = uuid.uuid4()
    t2_id = uuid.uuid4()
    try:
        async with session_factory() as session:
            # 1. Confirm ENABLE + FORCE ROW LEVEL SECURITY on all 7 tenant tables
            rls_rows = (
                await session.execute(
                    text(
                        """
                        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public'
                          AND c.relname IN (
                            'documents', 'document_versions', 'chunks',
                            'ingestion_jobs', 'conversations', 'messages', 'message_feedback'
                          )
                        """
                    )
                )
            ).all()
            assert len(rls_rows) == 7
            for name, rls_on, rls_forced in rls_rows:
                assert rls_on is True, f"RLS not enabled on {name}"
                assert rls_forced is True, f"RLS not forced on {name}"

            session.add_all(
                [
                    Tenant(id=t1_id, name="RLS T1", slug=f"rls-t1-{t1_id.hex[:6]}"),
                    Tenant(id=t2_id, name="RLS T2", slug=f"rls-t2-{t2_id.hex[:6]}"),
                ]
            )
            await session.flush()
            session.add(
                Document(
                    id=uuid.uuid4(),
                    tenant_id=t1_id,
                    title="Secret T1 Doc",
                    filename="secret_t1.pdf",
                    mime_type="application/pdf",
                )
            )
            await session.commit()

        # 2. Verify cross-tenant isolation under a non-bypass role when available
        async with session_factory() as session:
            has_auth_role = await session.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname = 'authenticated'")
            )
            if has_auth_role:
                await session.execute(text("SET LOCAL ROLE authenticated"))
                await set_tenant_rls(session, t2_id)
                leaked = (await session.scalars(select(Document))).all()
                assert leaked == []

                await set_tenant_rls(session, t1_id)
                own = (await session.scalars(select(Document))).all()
                assert len(own) == 1
                assert own[0].tenant_id == t1_id
    finally:
        async with session_factory() as session:
            for tid in (t1_id, t2_id):
                t = await session.get(Tenant, tid)
                if t:
                    await session.delete(t)
            await session.commit()
        await engine.dispose()
