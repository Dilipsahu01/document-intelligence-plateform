# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""SSE streaming chat endpoint with confidence gate, grounding check, and feedback loop."""

import json
import logging
import re
import uuid
import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.documents import resolve_tenant
from app.config import get_settings
from app.db.models import Conversation, Document, Message, MessageFeedback
from app.db.session import get_db
from app.services.cache import (
    RedisCacheService,
    SlidingWindowRateLimiter,
    get_cache_service,
    get_ip_chat_rate_limiter,
    get_rate_limiter,
)
from app.services.security import get_client_ip, require_access_code, require_turnstile
from app.services.chat import (
    build_general_knowledge_messages,
    build_rag_messages,
    rewrite_query,
    sanitize_markdown,
    validate_citations,
)
from app.services.providers.base import EmbeddingProvider, LLMProvider, RerankProvider
from app.services.providers.embedding import get_embedding_provider
from app.services.providers.llm import (
    get_fast_model_for_provider,
    get_llm_provider,
    get_provider_status,
    resolve_provider_key,
)
from app.services.providers.rerank import get_rerank_provider
from app.services.rag.grounding_verifier import verify_answer_grounding
from app.services.rag.guardrails import retrieve_with_confidence_gate
from app.services.retrieval import RetrievedChunk

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])


def _user_friendly_chat_error(exc: Exception) -> str:
    """Return a safe, non-technical error message without exposing upstream URLs or providers."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
        return "Service is temporarily busy. Please try again in a moment."
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "Request timed out. Please try again."
    return "Unable to complete your request right now. Please try again in a moment."


class ChatStreamRequest(BaseModel):
    """Payload for streaming RAG chat."""

    query: str = Field(..., min_length=1, max_length=4000)
    conversation_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = None
    llm_provider: str | None = Field(None, pattern="^(gemini|groq|anthropic)$")
    strict_doc_only: bool = False


@router.get("/providers")
async def list_llm_providers() -> dict:
    """List supported LLM providers and whether each has an API key configured."""
    settings = get_settings()
    return {
        "default": settings.llm_provider.lower(),
        "providers": get_provider_status(),
    }


class FeedbackRequest(BaseModel):
    """User feedback payload for a generated assistant message."""

    message_id: uuid.UUID
    rating: str = Field(..., pattern="^(up|down)$")
    reason_code: str | None = Field(None, max_length=64)


_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening)|how\s+are\s+you|thanks?|thank\s+you)[!.\s?]*$",
    re.IGNORECASE,
)

_INVENTORY_QUERY_RE = re.compile(
    r"^(?!.*\b(?:in|from|inside|of)\s+(?:this|the)\s+document\b)"
    r"(?:please\s+)?(?:what|which|list|show|how many|do (?:we|you) have|are there)"
    r"\b[^?]{0,40}\b(?:documents?|files?|pdfs?|uploaded)\b"
    r"(?:\s+(?:do|we|you|u|have|ahve|are|there|here|uploaded|indexed|in|the|workspace|currently|right|now))*[?!.\s]*$",
    re.IGNORECASE,
)


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/stream", dependencies=[Depends(require_access_code), Depends(require_turnstile)])
async def stream_chat(
    payload: ChatStreamRequest,
    request: Request,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
    cache: RedisCacheService = Depends(get_cache_service),
    limiter: SlidingWindowRateLimiter = Depends(get_rate_limiter),
    ip_limiter: SlidingWindowRateLimiter = Depends(get_ip_chat_rate_limiter),
    llm: LLMProvider = Depends(get_llm_provider),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
    reranker: RerankProvider = Depends(get_rerank_provider),
) -> StreamingResponse:
    """Stream grounded RAG tokens via SSE with confidence gating and grounding check."""
    settings = get_settings()
    tenant = await resolve_tenant(session, x_tenant_id)

    selected_provider = (payload.llm_provider or settings.llm_provider).lower()
    is_test_override = get_llm_provider in request.app.dependency_overrides
    if not is_test_override:
        if not resolve_provider_key(selected_provider):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"API key for '{selected_provider}' is not configured. "
                    "Attach the key in backend/.env or select another provider."
                ),
            )
        llm = get_llm_provider(selected_provider)

    fast_model = get_fast_model_for_provider(selected_provider)
    has_active_llm_key = is_test_override or bool(resolve_provider_key(selected_provider))

    allowed, retry_after = await limiter.check(tenant.id, scope="tenant")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait before sending another query.",
            headers={"Retry-After": str(retry_after)},
        )

    ip_allowed, ip_retry_after = await ip_limiter.check(
        get_client_ip(request), scope="ip_chat"
    )
    if not ip_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests from this IP. Please slow down.",
            headers={"Retry-After": str(ip_retry_after)},
        )

    trace_id = uuid.uuid4().hex[:16]

    if payload.conversation_id is not None:
        convo = await session.scalar(
            select(Conversation).where(
                Conversation.id == payload.conversation_id,
                Conversation.tenant_id == tenant.id,
            )
        )
        if not convo:
            raise HTTPException(status_code=404, detail="Conversation not found.")
    else:
        convo = Conversation(tenant_id=tenant.id, title=payload.query[:80])
        session.add(convo)
        await session.flush()

    history_rows = (
        await session.scalars(
            select(Message)
            .where(Message.conversation_id == convo.id)
            .order_by(Message.created_at.asc())
        )
    ).all()
    history = [{"role": m.role, "content": m.content} for m in history_rows]

    user_msg = Message(
        conversation_id=convo.id,
        tenant_id=tenant.id,
        role="user",
        content=payload.query,
        trace_id=trace_id,
    )
    session.add(user_msg)
    await session.commit()

    async def event_generator():
        accumulated = ""
        final_status = "completed"
        answer_source = "document_grounded"
        citations: list[dict] = []
        retrieved_chunk_ids: list[str] = []
        top_rerank_score: float | None = None
        grounding_verified = True
        ungrounded_tokens: list[str] = []
        verified_numbers_count = 0
        search_query = payload.query

        try:
            yield ": ping\n\n"
            if _GREETING_RE.search(payload.query):
                accumulated = (
                    "Hello! I'm your Document Intelligence Assistant. "
                    "Upload a document or ask a question about your indexed files and I'll answer with verified citations."
                )
                answer_source = "general_knowledge"
                grounding_verified = True
                yield _sse_event("token", {"text": accumulated})
                yield _sse_event("citations", {"citations": []})
            elif _INVENTORY_QUERY_RE.search(payload.query):
                docs = (
                    await session.scalars(
                        select(Document)
                        .where(Document.tenant_id == tenant.id, Document.is_deleted.is_(False))
                        .order_by(Document.created_at.desc())
                    )
                ).all()
                if docs:
                    doc_lines = "\n".join(
                        f"- {d.title}" if d.title == d.filename else f"- {d.title} (`{d.filename}`)"
                        for d in docs
                    )
                    accumulated = (
                        f"You currently have {len(docs)} document(s) in this workspace:\n{doc_lines}"
                    )
                else:
                    accumulated = "There are currently no documents uploaded in this workspace."
                answer_source = "document_grounded"
                grounding_verified = True
                yield _sse_event("token", {"text": accumulated})
                yield _sse_event("citations", {"citations": []})
            else:
                if history and has_active_llm_key:
                    yield _sse_event("status", {"stage": "rewriting", "trace_id": trace_id})
                    search_query = await rewrite_query(
                        payload.query,
                        history,
                        llm,
                        fast_model=fast_model,
                    )
                else:
                    search_query = payload.query

                yield _sse_event(
                    "status",
                    {"stage": "retrieving", "rewritten_query": search_query, "trace_id": trace_id},
                )

                doc_filter_key = ",".join(sorted(str(d) for d in (payload.document_ids or [])))
                cache_key = cache.build_query_key(
                    tenant.id, search_query, namespace="retrieval", extra=doc_filter_key
                )
                cached = await cache.get_json(cache_key)

                low_confidence = False
                if cached is not None:
                    chunks = [RetrievedChunk(**item) for item in cached]
                    top_rerank_score = chunks[0].rerank_score if chunks else None
                else:
                    is_rerank_override = get_rerank_provider in request.app.dependency_overrides
                    active_reranker = (
                        reranker if (is_rerank_override or settings.rerank_api_key) else None
                    )
                    gate = await retrieve_with_confidence_gate(
                        session,
                        tenant_id=tenant.id,
                        query=search_query,
                        embedder=embedder,
                        llm=llm,
                        reranker=active_reranker,
                        confidence_threshold=settings.rerank_confidence_threshold,
                        fast_model=fast_model,
                        document_ids=payload.document_ids,
                    )
                    chunks = gate.chunks
                    low_confidence = gate.low_confidence
                    top_rerank_score = gate.top_score
                    if chunks and not low_confidence:
                        await cache.set_json(
                            cache_key,
                            [c.to_dict() for c in chunks],
                            tenant_id=tenant.id,
                            document_ids=list({c.document_id for c in chunks}),
                        )

                retrieved_chunk_ids = [c.chunk_id for c in chunks]

                if not chunks or low_confidence:
                    if payload.strict_doc_only:
                        abstention_msg = (
                            "I could not find high-confidence evidence in your indexed documents "
                            "to answer that reliably."
                        )
                        accumulated = abstention_msg
                        final_status = "abstained"
                        answer_source = "abstained"
                        yield _sse_event(
                            "low_confidence_abstention",
                            {
                                "message": abstention_msg,
                                "top_score": top_rerank_score,
                                "threshold": settings.rerank_confidence_threshold,
                                "trace_id": trace_id,
                            },
                        )
                        yield _sse_event("token", {"text": abstention_msg})
                    else:
                        answer_source = "general_knowledge"
                        yield _sse_event("status", {"stage": "generating", "trace_id": trace_id})
                        active_filenames = list(
                            (
                                await session.scalars(
                                    select(Document.filename)
                                    .where(
                                        Document.tenant_id == tenant.id,
                                        Document.is_deleted.is_(False),
                                    )
                                    .order_by(Document.created_at.desc())
                                )
                            ).all()
                        )
                        gk_messages = build_general_knowledge_messages(
                            payload.query, history, active_documents=active_filenames
                        )
                        async for token in llm.stream(
                            gk_messages, max_tokens=settings.max_output_tokens
                        ):
                            if await request.is_disconnected():
                                final_status = "stopped"
                                break
                            accumulated += token
                            yield _sse_event("token", {"text": token})

                        accumulated = sanitize_markdown(accumulated)
                        citations = []
                        grounding_verified = True
                        yield _sse_event("citations", {"citations": []})
                else:
                    answer_source = "document_grounded"
                    yield _sse_event("status", {"stage": "generating", "trace_id": trace_id})
                    messages = build_rag_messages(payload.query, chunks, history)
                    async for token in llm.stream(
                        messages, max_tokens=settings.max_output_tokens
                    ):
                        if await request.is_disconnected():
                            final_status = "stopped"
                            break
                        accumulated += token
                        yield _sse_event("token", {"text": token})

                    accumulated = sanitize_markdown(accumulated)
                    citations = validate_citations(accumulated, chunks)
                    cited_id_set = {c["chunk_id"] for c in citations}
                    cited_chunks = [c for c in chunks if c.chunk_id in cited_id_set]
                    verification = verify_answer_grounding(accumulated, cited_chunks)
                    grounding_verified = verification.grounding_verified
                    ungrounded_tokens = verification.ungrounded_tokens
                    verified_numbers_count = verification.verified_numbers_count
                    yield _sse_event("citations", {"citations": citations})

        except httpx.HTTPStatusError as exc:
            final_status = "error"
            code = exc.response.status_code
            if code == 429:
                msg = (
                    f"Quota or rate limit exceeded for '{selected_provider}'. "
                    "Please switch to another provider or wait for quota reset."
                )
            elif code in (401, 402, 403):
                msg = (
                    f"Authentication or billing quota error for '{selected_provider}' "
                    f"(HTTP {code}). Check your API key or credits."
                )
            else:
                msg = f"Upstream provider '{selected_provider}' returned HTTP {code}."
            yield _sse_event("error", {"detail": msg, "trace_id": trace_id})
        except Exception as exc:
            logger.exception("Chat stream error (trace_id=%s)", trace_id)
            final_status = "error"
            yield _sse_event(
                "error",
                {"detail": _user_friendly_chat_error(exc), "trace_id": trace_id},
            )
        finally:
            assistant_msg = Message(
                conversation_id=convo.id,
                tenant_id=tenant.id,
                role="assistant",
                content=accumulated or "Generation stopped.",
                rewritten_query=search_query,
                citations=citations,
                retrieved_chunk_ids=retrieved_chunk_ids,
                top_rerank_score=top_rerank_score,
                grounding_warning=not grounding_verified,
                status=final_status,
                trace_id=trace_id,
            )
            session.add(assistant_msg)
            await session.commit()
            confidence_pct: int | None = None
            confidence_level: str = "high"
            if top_rerank_score is not None:
                confidence_pct = round(min(max(top_rerank_score, 0.0), 1.0) * 100)
                if not grounding_verified:
                    confidence_level = "low"
                elif confidence_pct < 35:
                    confidence_level = "medium"
            elif answer_source == "document_grounded" and not grounding_verified:
                confidence_level = "low"

            yield _sse_event(
                "done",
                {
                    "message_id": str(assistant_msg.id),
                    "conversation_id": str(convo.id),
                    "status": final_status,
                    "answer_source": answer_source,
                    "grounding_verified": grounding_verified,
                    "ungrounded_tokens": ungrounded_tokens,
                    "verified_numbers_count": verified_numbers_count,
                    "grounding_warning": not grounding_verified,
                    "confidence_pct": confidence_pct,
                    "confidence_level": confidence_level,
                    "trace_id": trace_id,
                },
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/feedback")
async def submit_feedback(
    payload: FeedbackRequest,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
    cache: RedisCacheService = Depends(get_cache_service),
) -> dict:
    """Record thumbs-up/down feedback and purge cached retrieval on thumbs-down."""
    tenant = await resolve_tenant(session, x_tenant_id)
    msg = await session.scalar(
        select(Message).where(
            Message.id == payload.message_id,
            Message.tenant_id == tenant.id,
        )
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found.")

    fb = MessageFeedback(
        message_id=msg.id,
        tenant_id=tenant.id,
        rating=payload.rating,
        reason_code=payload.reason_code,
        rewritten_query=msg.rewritten_query,
        retrieved_chunk_ids=msg.retrieved_chunk_ids,
        top_rerank_score=msg.top_rerank_score,
    )
    session.add(fb)
    await session.commit()

    cache_purged = False
    if payload.rating == "down" and msg.rewritten_query:
        key = cache.build_query_key(tenant.id, msg.rewritten_query, namespace="retrieval")
        deleted = await cache._redis.delete(key)
        cache_purged = bool(deleted)

    return {
        "feedback_id": str(fb.id),
        "rating": fb.rating,
        "cache_purged": cache_purged,
    }


def _serialize_messages(rows: list[Message]) -> list[dict]:
    return [
        {
            "id": str(m.id),
            "role": m.role,
            "content": m.content,
            "rewritten_query": m.rewritten_query,
            "citations": m.citations,
            "grounding_warning": m.grounding_warning,
            "status": m.status,
            "trace_id": m.trace_id,
            "created_at": m.created_at.isoformat(),
        }
        for m in rows
    ]


@router.get("/conversations")
async def list_conversations(
    limit: int = Query(10, ge=1, le=50),
    offset: int = Query(0, ge=0),
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
) -> dict:
    """Return paginated conversation summaries (lazy titles only, no full messages)."""
    tenant = await resolve_tenant(session, x_tenant_id)
    summary_rows = (
        await session.execute(
            select(
                Message.conversation_id,
                func.count(Message.id).label("message_count"),
                func.max(Message.created_at).label("updated_at"),
            )
            .where(Message.tenant_id == tenant.id)
            .group_by(Message.conversation_id)
            .order_by(func.max(Message.created_at).desc())
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()

    has_more = len(summary_rows) > limit
    page_rows = summary_rows[:limit]

    if not page_rows:
        return {"items": [], "has_more": False}

    convo_ids = [r.conversation_id for r in page_rows]
    user_msgs = (
        await session.scalars(
            select(Message)
            .where(
                Message.tenant_id == tenant.id,
                Message.conversation_id.in_(convo_ids),
                Message.role == "user",
            )
            .order_by(Message.created_at.asc())
        )
    ).all()

    first_prompt_by_convo: dict[uuid.UUID, str] = {}
    for m in user_msgs:
        if m.conversation_id not in first_prompt_by_convo:
            clean = " ".join(m.content.split())
            first_prompt_by_convo[m.conversation_id] = (
                clean[:60] + "..." if len(clean) > 60 else clean
            )

    return {
        "items": [
            {
                "conversation_id": str(r.conversation_id),
                "title": first_prompt_by_convo.get(r.conversation_id, "Untitled chat"),
                "message_count": r.message_count,
                "updated_at": r.updated_at.isoformat() if r.updated_at else "",
            }
            for r in page_rows
        ],
        "has_more": has_more,
    }


@router.get("/conversations/latest")
async def get_latest_conversation(
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
) -> dict:
    """Return the most recent non-empty conversation and its messages for this tenant."""
    tenant = await resolve_tenant(session, x_tenant_id)
    latest_msg = await session.scalar(
        select(Message)
        .where(Message.tenant_id == tenant.id)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    if not latest_msg:
        return {"conversation_id": None, "messages": []}

    rows = (
        await session.scalars(
            select(Message)
            .where(
                Message.conversation_id == latest_msg.conversation_id,
                Message.tenant_id == tenant.id,
            )
            .order_by(Message.created_at.asc())
        )
    ).all()
    return {
        "conversation_id": str(latest_msg.conversation_id),
        "messages": _serialize_messages(list(rows)),
    }


@router.get("/conversations/{conversation_id}/messages")
async def get_conversation_messages(
    conversation_id: uuid.UUID,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Return persisted messages for a conversation."""
    tenant = await resolve_tenant(session, x_tenant_id)
    rows = (
        await session.scalars(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.tenant_id == tenant.id,
            )
            .order_by(Message.created_at.asc())
        )
    ).all()
    return _serialize_messages(list(rows))
