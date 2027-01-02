# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Direct HTTP-push background worker for document parsing, OCR, chunking, and embedding."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import gc
import hmac
from importlib.metadata import PackageNotFoundError, version as pkg_version
import logging
from pathlib import Path
import re
import uuid

from fastapi import FastAPI, Header, HTTPException, status
import httpx
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db.models import Chunk, Document, DocumentVersion, IngestionJob
from app.db.session import async_session_factory, set_bypass_rls, set_tenant_rls
from app.services.cache import RedisCacheService, get_cache_service
from app.services.ingestion.chunker import chunk_blocks
from app.services.ingestion.parser import parse_document
from app.services.providers.base import EmbeddingProvider, LLMProvider
from app.services.providers.embedding import get_embedding_provider
from app.services.providers.http_pool import close_http_clients
from app.services.providers.llm import get_llm_provider, resolve_provider_key
from app.services.storage import ObjectStorageService, get_storage_service

logger = logging.getLogger(__name__)
_RETRY_BACKOFF_SECONDS = (5, 15)


class IngestPushRequest(BaseModel):
    """Payload accepted by POST /ingest from docintel-api."""

    job_id: str | None = None
    document_id: str | None = None


def _get_worker_version() -> str:
    try:
        return pkg_version("docintel-backend")
    except PackageNotFoundError:
        pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
        if pyproject.exists():
            match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(), re.MULTILINE)
            if match:
                return match.group(1)
        return "unknown"


_SECRET_QUERY_RE = re.compile(
    r"([?&](?:key|api_key|token|secret|password|auth)=)[^&\s'\"]+",
    re.IGNORECASE,
)


def _sanitize_error(exc: Exception | None) -> str:
    """Redact API keys/tokens from URLs before logging or persisting error messages."""
    if exc is None:
        return "Unknown error"
    return _SECRET_QUERY_RE.sub(r"\1[REDACTED]", str(exc))


async def _set_job_status(
    session: AsyncSession,
    job: IngestionJob,
    status_val: str,
    *,
    total_pages: int | None = None,
    processed_pages: int | None = None,
    error_message: str | None = None,
) -> None:
    job.status = status_val
    if total_pages is not None:
        job.total_pages = total_pages
    if processed_pages is not None:
        job.processed_pages = processed_pages
    if error_message is not None:
        job.error_message = error_message
    if status_val in ("indexed", "failed"):
        job.completed_at = datetime.now(timezone.utc)
    await session.commit()
    await set_tenant_rls(session, job.tenant_id)


async def _run_single_attempt(
    session: AsyncSession,
    job: IngestionJob,
    doc: Document,
    version: DocumentVersion,
    *,
    storage: ObjectStorageService,
    embedder: EmbeddingProvider,
    llm: LLMProvider,
    cache: RedisCacheService,
) -> str:
    settings = get_settings()
    raw_bytes = await storage.download_bytes(version.storage_key)

    parse_result = await parse_document(
        raw_bytes,
        doc.mime_type,
        llm_provider=llm,
        has_llm_key=bool(resolve_provider_key(settings.llm_provider)),
        enable_vision_fallback=(
            settings.enable_vision_fallback and bool(settings.llm_vision_model.strip())
        ),
        low_memory_mode=settings.low_memory_mode,
    )
    del raw_bytes
    gc.collect()

    if parse_result.used_ocr:
        await _set_job_status(
            session,
            job,
            "ocr",
            total_pages=parse_result.page_count,
            processed_pages=parse_result.page_count,
        )

    await _set_job_status(
        session,
        job,
        "chunking",
        total_pages=parse_result.page_count,
        processed_pages=parse_result.page_count,
    )

    candidates = chunk_blocks(parse_result.blocks, document_title=doc.title)
    if not candidates:
        raise ValueError("No extractable text found in document.")

    await _set_job_status(session, job, "embedding")

    hashes = sorted({c.content_hash for c in candidates})
    for content_hash in hashes:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:h))"),
            {"h": f"{job.tenant_id}:{content_hash}"},
        )
    existing_rows = (
        await session.execute(
            select(Chunk.content_hash, Chunk.embedding)
            .where(
                Chunk.tenant_id == job.tenant_id,
                Chunk.content_hash.in_(hashes),
                Chunk.embedding.is_not(None),
            )
            .distinct(Chunk.content_hash)
        )
    ).all()
    reused_embeddings: dict[str, list[float]] = {
        row[0]: list(row[1]) for row in existing_rows
    }

    missing_indices = [
        i for i, c in enumerate(candidates) if c.content_hash not in reused_embeddings
    ]
    if missing_indices:
        texts_to_embed = [candidates[i].content for i in missing_indices]
        batch_size = 32
        for start in range(0, len(texts_to_embed), batch_size):
            batch_texts = texts_to_embed[start : start + batch_size]
            batch_vecs = await embedder.embed_texts(batch_texts, task="retrieval.passage")
            for offset, vec in enumerate(batch_vecs):
                cand = candidates[missing_indices[start + offset]]
                reused_embeddings[cand.content_hash] = vec

    for cand in candidates:
        session.add(
            Chunk(
                tenant_id=job.tenant_id,
                document_id=doc.id,
                document_version_id=version.id,
                chunk_index=cand.chunk_index,
                content=cand.content,
                content_hash=cand.content_hash,
                page_number=cand.page_number,
                bbox=cand.bbox,
                metadata_=cand.metadata,
                embedding=reused_embeddings[cand.content_hash],
            )
        )

    version.page_count = parse_result.page_count
    version.status = "indexed"
    doc.active_version_id = version.id
    await _set_job_status(session, job, "indexed", error_message=None)
    await cache.invalidate_tenant(job.tenant_id)
    return "indexed"


async def process_ingestion_job(ctx: dict, job_id_str: str) -> str:
    """Atomically claim a queued IngestionJob and run ingestion with in-process retries."""
    session_factory: async_sessionmaker[AsyncSession] = ctx.get(
        "session_factory", async_session_factory
    )
    storage: ObjectStorageService = ctx.get("storage_service") or get_storage_service()
    embedder: EmbeddingProvider = ctx.get("embedding_provider") or get_embedding_provider()
    llm: LLMProvider = ctx.get("llm_provider") or get_llm_provider()
    cache: RedisCacheService = ctx.get("cache_service") or get_cache_service()

    job_id = uuid.UUID(job_id_str)

    async with session_factory() as session:
        await set_bypass_rls(session, True)
        claimed = (
            await session.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET status = 'parsing',
                        attempt_count = attempt_count + 1,
                        started_at = NOW(),
                        updated_at = NOW()
                    WHERE id = :job_id AND status = 'queued'
                    RETURNING id
                    """
                ),
                {"job_id": job_id},
            )
        ).first()
        if not claimed:
            await session.rollback()
            logger.info("Skipping job %s (not in queued state)", job_id)
            return "skipped_not_queued"
        await session.commit()

        await set_bypass_rls(session, True)
        job = await session.get(IngestionJob, job_id)
        if not job:
            return "job_not_found"
        await set_bypass_rls(session, False)
        await set_tenant_rls(session, job.tenant_id)

        doc = await session.get(Document, job.document_id)
        version = await session.get(DocumentVersion, job.document_version_id)
        if not doc or not version:
            await _set_job_status(
                session, job, "failed", error_message="Document or version missing."
            )
            return "missing_target"

        version.status = "processing"
        await session.commit()
        await set_tenant_rls(session, job.tenant_id)

        max_attempts = 1 + len(_RETRY_BACKOFF_SECONDS)
        last_exc: Exception | None = None

        for attempt_idx in range(max_attempts):
            try:
                return await _run_single_attempt(
                    session,
                    job,
                    doc,
                    version,
                    storage=storage,
                    embedder=embedder,
                    llm=llm,
                    cache=cache,
                )
            except Exception as exc:
                last_exc = exc
                await session.rollback()
                await set_bypass_rls(session, True)
                job = await session.get(IngestionJob, job_id)
                doc = await session.get(Document, job.document_id) if job else None
                version = await session.get(DocumentVersion, job.document_version_id) if job else None
                if job:
                    await set_bypass_rls(session, False)
                    await set_tenant_rls(session, job.tenant_id)

                is_permanent = isinstance(exc, (MemoryError, ValueError))
                if not is_permanent and attempt_idx < len(_RETRY_BACKOFF_SECONDS) and job and doc and version:
                    delay = _RETRY_BACKOFF_SECONDS[attempt_idx]
                    logger.warning(
                        "Transient failure on job %s (attempt %d/%d): %s; retrying in %ds",
                        job_id,
                        attempt_idx + 1,
                        max_attempts,
                        _sanitize_error(exc),
                        delay,
                    )
                    job.attempt_count += 1
                    await _set_job_status(
                        session,
                        job,
                        "parsing",
                        error_message=f"Retry attempt {job.attempt_count}/{max_attempts}",
                    )
                    await asyncio.sleep(delay)
                    continue
                break

        if version:
            version.status = "failed"
        if job:
            logger.error("Ingestion job %s failed permanently: %s", job_id, _sanitize_error(last_exc))
            if isinstance(last_exc, MemoryError):
                err_msg = "Large File : Please upload a smaller PDF or upgrade plan for high usage."
            elif isinstance(last_exc, ValueError):
                err_msg = "No readable text could be extracted from this file."
            elif isinstance(last_exc, (httpx.HTTPStatusError, httpx.TimeoutException, TimeoutError)):
                err_msg = "Service is temporarily busy. Please try re-uploading in a moment."
            else:
                err_msg = "Unable to process this file automatically. Please try re-uploading a cleaner copy."
            await _set_job_status(session, job, "failed", error_message=err_msg)
        return f"failed: {_sanitize_error(last_exc)}"


async def _recover_queued_jobs(
    queue: asyncio.Queue[str],
    *,
    queued_min_age_seconds: int = 0,
) -> int:
    """Reset stale processing jobs (>5m) with SKIP LOCKED and enqueue stranded queued jobs."""
    now = datetime.now(timezone.utc)
    stale_cutoff = now - timedelta(minutes=5)
    queued_cutoff = now - timedelta(seconds=queued_min_age_seconds)
    recovered = 0
    try:
        async with async_session_factory() as session:
            await set_bypass_rls(session, True)
            await session.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET status = 'queued',
                        updated_at = NOW(),
                        error_message = 'Recovered stale processing lock.'
                    WHERE id IN (
                        SELECT id FROM ingestion_jobs
                        WHERE status IN ('parsing', 'ocr', 'chunking', 'embedding')
                          AND updated_at < :cutoff
                        FOR UPDATE SKIP LOCKED
                    )
                    """
                ),
                {"cutoff": stale_cutoff},
            )
            await session.commit()

            await set_bypass_rls(session, True)
            stmt = (
                select(IngestionJob.id)
                .where(IngestionJob.status == "queued")
                .order_by(IngestionJob.created_at.asc())
            )
            if queued_min_age_seconds > 0:
                stmt = stmt.where(IngestionJob.updated_at < queued_cutoff)
            rows = (await session.execute(stmt)).all()
            for (jid,) in rows:
                await queue.put(str(jid))
                recovered += 1
    except Exception as exc:
        logger.warning("Job recovery sweep failed: %s", exc)
    return recovered


async def _periodic_recovery_loop(
    queue: asyncio.Queue[str],
    interval_seconds: int = 60,
) -> None:
    """Periodically sweep stranded queued jobs (>60s) and stale locks (>5m)."""
    while True:
        await asyncio.sleep(interval_seconds)
        recovered = await _recover_queued_jobs(queue, queued_min_age_seconds=interval_seconds)
        if recovered:
            logger.info("Periodic recovery sweep enqueued %d stranded job(s)", recovered)


async def _consumer_loop(queue: asyncio.Queue[str], sem: asyncio.Semaphore) -> None:
    """Sequential background consumer bounded to 1 job at a time for 1 GiB RAM safety."""
    while True:
        job_id_str = await queue.get()
        try:
            async with sem:
                await process_ingestion_job({}, job_id_str)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unhandled consumer error on job %s: %s", job_id_str, exc)
        finally:
            gc.collect()
            queue.task_done()


@asynccontextmanager
async def lifespan(worker_app: FastAPI):
    """Initialize sequential queue consumer and recover queued Postgres jobs on boot."""
    queue: asyncio.Queue[str] = asyncio.Queue()
    sem = asyncio.Semaphore(1)
    worker_app.state.ingest_queue = queue

    recovered = await _recover_queued_jobs(queue, queued_min_age_seconds=0)
    if recovered:
        logger.info("Recovered %d queued job(s) on worker startup", recovered)

    consumer_task = asyncio.create_task(_consumer_loop(queue, sem))
    recovery_task = asyncio.create_task(_periodic_recovery_loop(queue, interval_seconds=60))
    try:
        yield
    finally:
        recovery_task.cancel()
        consumer_task.cancel()
        for task in (recovery_task, consumer_task):
            try:
                await task
            except asyncio.CancelledError:
                pass
        # Persist any in-flight RAM state back to Postgres 'queued' before exit
        try:
            async with async_session_factory() as session:
                await set_bypass_rls(session, True)
                await session.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET status = 'queued',
                            updated_at = NOW(),
                            error_message = 'Re-queued on worker shutdown.'
                        WHERE status IN ('parsing', 'ocr', 'chunking', 'embedding')
                        """
                    )
                )
                await session.commit()
        except Exception as exc:
            logger.warning("Shutdown job re-queue failed: %s", exc)
        await close_http_clients()


app = FastAPI(
    title="Document Intelligence Worker",
    version=_get_worker_version(),
    lifespan=lifespan,
)


@app.get("/health")
async def health() -> dict[str, str]:
    """Lightweight keep-alive endpoint with zero DB or Redis queries."""
    return {"status": "ok", "service": "worker", "version": _get_worker_version()}


@app.post("/ingest")
async def enqueue_ingest(
    payload: IngestPushRequest,
    x_worker_secret: str | None = Header(None, alias="X-Worker-Secret"),
) -> dict[str, str]:
    """Authenticate worker push via X-Worker-Secret and enqueue into sequential asyncio.Queue."""
    expected = get_settings().worker_secret
    if not expected or not x_worker_secret or not hmac.compare_digest(x_worker_secret, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid worker secret.")

    target_job_id = payload.job_id
    if not target_job_id and payload.document_id:
        async with async_session_factory() as session:
            await set_bypass_rls(session, True)
            row = await session.scalar(
                select(IngestionJob.id)
                .where(
                    IngestionJob.document_id == uuid.UUID(payload.document_id),
                    IngestionJob.status == "queued",
                )
                .order_by(IngestionJob.created_at.desc())
            )
            target_job_id = str(row) if row else None

    if not target_job_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Queued job not found.")

    queue: asyncio.Queue[str] = app.state.ingest_queue
    await queue.put(target_job_id)
    return {"status": "accepted", "job_id": target_job_id}
