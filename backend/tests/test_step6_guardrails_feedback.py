# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Step 6 verification: low-confidence retry/abstention, grounding warning, and feedback cache purge."""

import json
import uuid
from collections.abc import AsyncIterator
import httpx
from httpx import ASGITransport
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db.models import Chunk, Document, DocumentVersion, MessageFeedback, Tenant
from app.db.session import create_engine_and_sessionmaker
from app.main import app
from app.services.cache import (
    RedisCacheService,
    SlidingWindowRateLimiter,
    get_cache_service,
    get_rate_limiter,
)
from app.services.providers.base import EmbeddingProvider, LLMProvider, RerankProvider, RerankResult
from app.services.providers.embedding import get_embedding_provider
from app.services.providers.llm import get_llm_provider
from app.services.providers.rerank import get_rerank_provider
from app.services.rag.grounding_verifier import verify_answer_grounding
from app.services.retrieval import RetrievedChunk


class LowScoreReranker(RerankProvider):
    """Always returns score 0.10 (< 0.25) to exercise retry + abstention."""

    def __init__(self) -> None:
        self.calls = 0

    async def rerank(self, query: str, documents: list[str], *, top_n: int = 5) -> list[RerankResult]:
        self.calls += 1
        return [RerankResult(index=0, score=0.10)]


class UngroundedStreamLLM(LLMProvider):
    """Generates an ungrounded number (99%) to trigger grounding_warning=True."""

    def __init__(self) -> None:
        self.stream_called = False

    async def generate(self, messages, *, model=None, temperature=0.2, max_tokens=1024) -> str:
        return "alternative query one\nalternative query two"

    async def stream(self, messages, *, model=None, temperature=0.2, max_tokens=1024) -> AsyncIterator[str]:
        self.stream_called = True
        yield "APAC grew 99% [chunk_0]."

    async def extract_image_text(self, image_bytes: bytes, mime_type="image/png", prompt="") -> str:
        return ""


class HighScoreReranker(RerankProvider):
    async def rerank(self, query: str, documents: list[str], *, top_n: int = 5) -> list[RerankResult]:
        return [RerankResult(index=0, score=0.91)]


class StaticEmbedder(EmbeddingProvider):
    async def embed_texts(self, texts: list[str], *, task: str = "retrieval.query") -> list[list[float]]:
        return [[0.04] * 1024 for _ in texts]


def test_check_grounding_detects_ungrounded_numbers_and_codes() -> None:
    """Verify deterministic grounding check catches numbers/codes missing from cited chunks."""
    cited = [
        RetrievedChunk(
            chunk_id="c0",
            document_id="d0",
            document_version_id="v0",
            document_title="Q3",
            filename="q3.pdf",
            page_number=1,
            bbox=None,
            content="APAC Q3 revenue grew by 24% ($4.2M) for SKU-9941 in FY2026.",
            rrf_score=0.5,
        )
    ]
    ok = verify_answer_grounding("APAC Q3 grew 24% ($4.2M) for SKU-9941 in FY2026 [chunk_0].", cited)
    assert ok.grounding_verified is True
    assert ok.ungrounded_tokens == []
    assert ok.verified_numbers_count >= 3

    bad_num = verify_answer_grounding("APAC grew 99% for SKU-9941 [chunk_0].", cited)
    assert bad_num.grounding_verified is False
    assert "99%" in bad_num.ungrounded_tokens

    bad_code = verify_answer_grounding("Error ERR-9999 occurred [chunk_0].", cited)
    assert bad_code.grounding_verified is False
    assert "ERR-9999" in bad_code.ungrounded_tokens

    ordinal_cited = [
        RetrievedChunk(
            chunk_id="c2",
            document_id="d2",
            document_version_id="v2",
            document_title="Transcript",
            filename="Transcript.pdf",
            page_number=1,
            bbox=None,
            content="Examination: Fifth Semester, SGPA 9.13.",
            rrf_score=0.05,
        )
    ]
    ordinal_ok = verify_answer_grounding("Semester 5 SGPA is 9.13 [chunk_0].", ordinal_cited)
    assert ordinal_ok.grounding_verified is True
    assert ordinal_ok.ungrounded_tokens == []


@pytest.mark.asyncio
async def test_low_confidence_retry_abstention_grounding_and_feedback_purge() -> None:
    """Verify low-confidence retry+abstention, grounding_warning, and thumbs-down cache purge."""
    settings = get_settings()
    engine, session_factory = create_engine_and_sessionmaker()
    cache = RedisCacheService(settings.redis_url)
    limiter = SlidingWindowRateLimiter(settings.redis_url, max_requests=30, window_seconds=60)

    async with session_factory() as session:
        tenant = Tenant(name="Guardrail Tenant", slug=f"guard-{uuid.uuid4().hex[:8]}")
        session.add(tenant)
        await session.flush()
        tenant_id = tenant.id

        doc = Document(
            tenant_id=tenant_id,
            title="Guardrail Report",
            filename="guard.pdf",
            mime_type="application/pdf",
        )
        session.add(doc)
        await session.flush()

        ver = DocumentVersion(
            document_id=doc.id,
            tenant_id=tenant_id,
            version_number=1,
            content_hash=uuid.uuid4().hex + "b" * 32,
            storage_key=f"{tenant_id}/{doc.id}/v1/guard.pdf",
            file_size_bytes=200,
            status="indexed",
        )
        session.add(ver)
        await session.flush()
        doc.active_version_id = ver.id

        session.add(
            Chunk(
                tenant_id=tenant_id,
                document_id=doc.id,
                document_version_id=ver.id,
                chunk_index=0,
                content="APAC Q3 revenue grew by 24 percent.",
                content_hash="c" * 64,
                page_number=1,
                embedding=[0.04] * 1024,
            )
        )
        await session.commit()

    try:
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1a. Strict doc-only mode with low confidence -> abstains without calling stream LLM
            low_llm = UngroundedStreamLLM()
            low_reranker = LowScoreReranker()
            app.dependency_overrides[get_llm_provider] = lambda: low_llm
            app.dependency_overrides[get_embedding_provider] = lambda: StaticEmbedder()
            app.dependency_overrides[get_rerank_provider] = lambda: low_reranker
            app.dependency_overrides[get_cache_service] = lambda: cache
            app.dependency_overrides[get_rate_limiter] = lambda: limiter

            async with client.stream(
                "POST",
                "/api/chat/stream",
                headers={"X-Tenant-ID": str(tenant_id)},
                json={"query": "Unrelated question about APAC", "strict_doc_only": True},
            ) as resp:
                assert resp.status_code == 200
                body_abstain = (await resp.aread()).decode("utf-8")

            assert "event: low_confidence_abstention" in body_abstain
            assert '"answer_source": "abstained"' in body_abstain
            assert low_llm.stream_called is False
            assert low_reranker.calls >= 2  # initial + retry expansions

            # 1b. Default curiosity mode (strict_doc_only=False) -> general_knowledge with zero citations
            gk_llm = UngroundedStreamLLM()
            app.dependency_overrides[get_llm_provider] = lambda: gk_llm
            async with client.stream(
                "POST",
                "/api/chat/stream",
                headers={"X-Tenant-ID": str(tenant_id)},
                json={"query": "Explain what YoY growth means conceptually", "strict_doc_only": False},
            ) as resp:
                assert resp.status_code == 200
                body_gk = (await resp.aread()).decode("utf-8")

            assert gk_llm.stream_called is True
            assert '"citations": []' in body_gk
            assert '"answer_source": "general_knowledge"' in body_gk

            # 2. High-confidence retrieval with ungrounded LLM number -> document_grounded + grounding_verified=False
            high_llm = UngroundedStreamLLM()
            app.dependency_overrides[get_llm_provider] = lambda: high_llm
            app.dependency_overrides[get_rerank_provider] = lambda: HighScoreReranker()

            query_text = "How much did APAC grow?"
            async with client.stream(
                "POST",
                "/api/chat/stream",
                headers={"X-Tenant-ID": str(tenant_id)},
                json={"query": query_text},
            ) as resp:
                assert resp.status_code == 200
                body_warn = (await resp.aread()).decode("utf-8")

            assert high_llm.stream_called is True
            msg_id = None
            for block in body_warn.split("\n\n"):
                if block.startswith("event: done"):
                    done_data = json.loads(block.split("data: ", 1)[1])
                    assert done_data["answer_source"] == "document_grounded"
                    assert done_data["grounding_verified"] is False
                    assert "99%" in done_data["ungrounded_tokens"]
                    assert done_data["grounding_warning"] is True
                    msg_id = done_data["message_id"]
            assert msg_id is not None

            # Verify retrieval was cached in Redis
            cache_key = cache.build_query_key(tenant_id, query_text, namespace="retrieval")
            assert await cache.get_json(cache_key) is not None

            # 3. Submit thumbs-down feedback -> must persist MessageFeedback AND purge Redis cache
            fb_res = await client.post(
                "/api/chat/feedback",
                headers={"X-Tenant-ID": str(tenant_id)},
                json={
                    "message_id": msg_id,
                    "rating": "down",
                    "reason_code": "hallucination",
                },
            )
            assert fb_res.status_code == 200
            fb_body = fb_res.json()
            assert fb_body["rating"] == "down"
            assert fb_body["cache_purged"] is True
            assert await cache.get_json(cache_key) is None

            async with session_factory() as session:
                fb_row = await session.scalar(
                    select(MessageFeedback).where(MessageFeedback.message_id == uuid.UUID(msg_id))
                )
                assert fb_row is not None
                assert fb_row.reason_code == "hallucination"
                assert fb_row.top_rerank_score == 0.91
    finally:
        app.dependency_overrides.clear()
        await cache.close()
        await limiter.close()
        async with session_factory() as session:
            t = await session.get(Tenant, tenant_id)
            if t:
                await session.delete(t)
                await session.commit()
        await engine.dispose()
