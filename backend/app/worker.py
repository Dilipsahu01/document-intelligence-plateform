# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""ARQ background worker for tiered document parsing, OCR, chunking, and embedding."""

import asyncio
import gc
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from arq import Retry
from arq.connections import RedisSettings
import redis as sync_redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings, normalize_redis_dsn
from app.db.models import Chunk, Document, DocumentVersion, IngestionJob
from app.db.session import async_session_factory, set_bypass_rls, set_tenant_rls
from app.services.cache import RedisCacheService, get_cache_service
from app.services.ingestion.chunker import chunk_blocks
from app.services.ingestion.parser import parse_document
from app.services.providers.base import EmbeddingProvider, LLMProvider
from app.services.providers.embedding import get_embedding_provider
from app.services.providers.llm import get_llm_provider, resolve_provider_key
from app.services.storage import ObjectStorageService, get_storage_service


async def _set_job_status(
    session: AsyncSession,
    job: IngestionJob,
    status: str,
    *,
    total_pages: int | None = None,
    processed_pages: int | None = None,
    error_message: str | None = None,
) -> None:
    job.status = status
    if total_pages is not None:
        job.total_pages = total_pages
    if processed_pages is not None:
        job.processed_pages = processed_pages
    if error_message is not None:
        job.error_message = error_message
    if status == "indexed":
        job.completed_at = datetime.now(timezone.utc)
    elif status == "failed":
        job.completed_at = datetime.now(timezone.utc)
    await session.commit()
    await set_tenant_rls(session, job.tenant_id)


async def process_ingestion_job(
    ctx: dict,
    job_id_str: str,
) -> str:
    """Execute the full ingestion state machine for a queued IngestionJob."""
    settings = get_settings()
    session_factory: async_sessionmaker[AsyncSession] = ctx.get(
        "session_factory", async_session_factory
    )
    storage: ObjectStorageService = ctx.get("storage_service") or get_storage_service()
    embedder: EmbeddingProvider = ctx.get("embedding_provider") or get_embedding_provider()
    llm: LLMProvider = ctx.get("llm_provider") or get_llm_provider()

    job_id = uuid.UUID(job_id_str)

    async with session_factory() as session:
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

        job.attempt_count += 1
        job.started_at = datetime.now(timezone.utc)
        version.status = "processing"
        retry_note = f"Retry attempt {job.attempt_count}/2" if job.attempt_count > 1 else None
        await _set_job_status(session, job, "parsing", error_message=retry_note)

        try:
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

            # Chunk-hash embedding reuse across versions for the same tenant
            hashes = list({c.content_hash for c in candidates})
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
                    batch_vecs = await embedder.embed_texts(
                        batch_texts, task="retrieval.passage"
                    )
                    for offset, vec in enumerate(batch_vecs):
                        cand = candidates[missing_indices[start + offset]]
                        reused_embeddings[cand.content_hash] = vec

            # Persist chunks (idempotent: skip if already inserted on retry)
            existing_chunk_indices = set(
                (
                    await session.scalars(
                        select(Chunk.chunk_index).where(
                            Chunk.document_version_id == version.id
                        )
                    )
                ).all()
            )

            for cand in candidates:
                if cand.chunk_index in existing_chunk_indices:
                    continue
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

            cache: RedisCacheService = ctx.get("cache_service") or get_cache_service()
            await cache.invalidate_tenant(job.tenant_id)
            return "indexed"

        except Exception as exc:
            await session.rollback()
            job_try = int(ctx.get("job_try", 1))
            is_permanent = isinstance(exc, (MemoryError, ValueError))
            if not is_permanent and job_try < WorkerSettings.max_tries:
                raise Retry(defer=min(30 * job_try, 120)) from exc

            await set_bypass_rls(session, True)
            job = await session.get(IngestionJob, job_id)
            version = await session.get(DocumentVersion, job.document_version_id) if job else None
            if version:
                version.status = "failed"
            if job:
                err_msg = (
                    "Large File : Please upload a smaller PDF or upgrade plan for high usage."
                    if isinstance(exc, MemoryError)
                    else "Unable to process this file automatically. Please try re-uploading a cleaner copy."
                )
                await _set_job_status(
                    session,
                    job,
                    "failed",
                    error_message=err_msg,
                )
                try:
                    dlq_cache: RedisCacheService = ctx.get("cache_service") or get_cache_service()
                    await dlq_cache._redis.lpush(
                        "arq:dlq",
                        json.dumps(
                            {
                                "job_id": str(job.id),
                                "document_id": str(job.document_id),
                                "tenant_id": str(job.tenant_id),
                                "attempts": job.attempt_count,
                                "error": str(exc)[:300],
                                "failed_at": datetime.now(timezone.utc).isoformat(),
                            }
                        ),
                    )
                except Exception:
                    pass
            return f"failed: {exc}"


from importlib.metadata import PackageNotFoundError, version as pkg_version
import json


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


async def _handle_health_request(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    await reader.read(1024)
    body = json.dumps(
        {"status": "ok", "service": "worker", "version": _get_worker_version()}
    ).encode("utf-8")
    response = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n".encode("ascii")
        + b"Connection: close\r\n\r\n"
        + body
    )
    writer.write(response)
    await writer.drain()
    writer.close()


async def _sweep_orphaned_jobs() -> None:
    """Mark jobs stuck in non-terminal states >15m as failed so UI never hangs."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    try:
        async with async_session_factory() as session:
            await set_bypass_rls(session, True)
            stale_jobs = (
                await session.scalars(
                    select(IngestionJob).where(
                        IngestionJob.status.in_(
                            ["queued", "parsing", "ocr", "chunking", "embedding"]
                        ),
                        IngestionJob.updated_at < cutoff,
                    )
                )
            ).all()
            for j in stale_jobs:
                j.status = "failed"
                j.error_message = "Processing timed out. Please try re-uploading this document."
                j.completed_at = datetime.now(timezone.utc)
                ver = await session.get(DocumentVersion, j.document_version_id)
                if ver and ver.status != "indexed":
                    ver.status = "failed"
            if stale_jobs:
                await session.commit()
    except Exception:
        pass


async def _on_startup(ctx: dict) -> None:
    port = int(os.getenv("PORT", str(get_settings().port)))
    server = await asyncio.start_server(_handle_health_request, "0.0.0.0", port)
    ctx["health_server"] = server
    await _sweep_orphaned_jobs()


async def _on_shutdown(ctx: dict) -> None:
    server: asyncio.AbstractServer | None = ctx.get("health_server")
    if server is not None:
        server.close()
        await server.wait_closed()


def _resolve_worker_redis_dsn() -> str:
    """Use primary REDIS_URL if reachable, otherwise fall back to REDIS_URL_2."""
    settings = get_settings()
    primary = normalize_redis_dsn(settings.redis_url)
    fallback = normalize_redis_dsn(settings.redis_url_2)
    if not fallback:
        return primary
    try:
        client = sync_redis.from_url(primary, socket_connect_timeout=5, socket_timeout=5)
        try:
            client.ping()
            return primary
        finally:
            client.close()
    except (RedisError, TimeoutError, OSError):
        return fallback


class WorkerSettings:
    """ARQ worker configuration with Render-compatible /health HTTP server."""

    functions = [process_ingestion_job]
    on_startup = _on_startup
    on_shutdown = _on_shutdown
    redis_settings = RedisSettings.from_dsn(_resolve_worker_redis_dsn())
    max_jobs = 1
    max_tries = 2
    job_timeout = 300
    poll_delay = 15.0
