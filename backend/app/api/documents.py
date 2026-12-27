# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Document upload, listing, and ingestion job status endpoints."""

from datetime import datetime, timedelta, timezone
import logging
import uuid
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Document, DocumentVersion, IngestionJob, Tenant
from app.db.session import get_db, set_tenant_rls
from app.services.cache import (
    RedisCacheService,
    SlidingWindowRateLimiter,
    get_cache_service,
    get_ip_upload_rate_limiter,
)
from app.services.deletion import hard_delete_document
from app.services.ingestion.validator import FileValidationError, validate_upload
from app.services.providers.http_pool import get_http_client
from app.services.security import get_client_ip, require_access_code, require_turnstile
from app.services.storage import ObjectStorageService, get_storage_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["documents"])


async def resolve_tenant(
    session: AsyncSession,
    x_tenant_id: str | None = None,
) -> Tenant:
    """Resolve tenant by UUID/slug or fall back to the default local tenant."""
    if x_tenant_id:
        tenant_uuid: uuid.UUID | None = None
        try:
            tenant_uuid = uuid.UUID(x_tenant_id)
            tenant = await session.get(Tenant, tenant_uuid)
        except ValueError:
            tenant = await session.scalar(select(Tenant).where(Tenant.slug == x_tenant_id))
        if not tenant and tenant_uuid is not None:
            await session.execute(
                pg_insert(Tenant)
                .values(
                    id=tenant_uuid,
                    name="Private Workspace",
                    slug=f"ws-{tenant_uuid.hex[:12]}",
                )
                .on_conflict_do_nothing(index_elements=["id"])
            )
            await session.commit()
            tenant = await session.get(Tenant, tenant_uuid)
        if not tenant:
            raise HTTPException(status_code=404, detail="Tenant not found.")
        now = datetime.now(timezone.utc)
        if tenant.last_active_at < now - timedelta(hours=1):
            tenant.last_active_at = now
            await session.commit()
        await set_tenant_rls(session, tenant.id)
        return tenant

    tenant = await session.scalar(select(Tenant).where(Tenant.slug == "default"))
    if not tenant:
        await session.execute(
            pg_insert(Tenant)
            .values(id=uuid.uuid4(), name="Default Workspace", slug="default")
            .on_conflict_do_nothing(index_elements=["slug"])
        )
        await session.commit()
        tenant = await session.scalar(select(Tenant).where(Tenant.slug == "default"))
    await set_tenant_rls(session, tenant.id)
    return tenant


async def _push_job_to_worker(job_id: str, document_id: str) -> None:
    """Fire-and-forget HTTP push to docintel-worker; Postgres startup recovery handles missed pushes."""
    settings = get_settings()
    worker_url = settings.worker_url.strip().rstrip("/")
    if not worker_url:
        return
    headers = {"Content-Type": "application/json"}
    if settings.worker_secret:
        headers["X-Worker-Secret"] = settings.worker_secret
    try:
        client = get_http_client()
        resp = await client.post(
            f"{worker_url}/ingest",
            json={"job_id": job_id, "document_id": document_id},
            headers=headers,
            timeout=5.0,
        )
        if resp.status_code >= 400:
            logger.warning(
                "Worker push returned HTTP %s for job %s (recoverable via startup sweep)",
                resp.status_code,
                job_id,
            )
    except Exception as exc:
        logger.warning(
            "Worker push failed for job %s (%s); job remains queued in Postgres",
            job_id,
            exc,
        )


@router.post(
    "/upload",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_access_code), Depends(require_turnstile)],
)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    document_id: uuid.UUID | None = Form(None),
    title: str | None = Form(None),
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
    storage: ObjectStorageService = Depends(get_storage_service),
    ip_upload_limiter: SlidingWindowRateLimiter = Depends(get_ip_upload_rate_limiter),
) -> dict:
    """Validate, deduplicate, store in S3/MinIO, and enqueue async ingestion."""
    settings = get_settings()
    ip_allowed, retry_after = await ip_upload_limiter.check(
        get_client_ip(request), scope="ip_upload"
    )
    if not ip_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Upload rate limit exceeded for this IP. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    tenant = await resolve_tenant(session, x_tenant_id)

    raw_bytes = await file.read()
    filename = file.filename or "upload.bin"

    try:
        validated = validate_upload(
            raw_bytes,
            filename,
            max_size_bytes=settings.max_upload_size_mb * 1024 * 1024,
        )
    except FileValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Per-tenant SHA-256 deduplication check (including tombstoned leftovers)
    existing_version = await session.scalar(
        select(DocumentVersion).where(
            DocumentVersion.tenant_id == tenant.id,
            DocumentVersion.content_hash == validated.content_hash,
        )
    )
    if existing_version:
        parent_doc = await session.get(Document, existing_version.document_id)
        if parent_doc and parent_doc.is_deleted:
            await session.delete(parent_doc)
            await session.commit()
        else:
            existing_job = await session.scalar(
                select(IngestionJob)
                .where(IngestionJob.document_version_id == existing_version.id)
                .order_by(IngestionJob.created_at.desc())
            )
            await session.commit()
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={
                    "deduplicated": True,
                    "document_id": str(existing_version.document_id),
                    "document_version_id": str(existing_version.id),
                    "version_number": existing_version.version_number,
                    "job_id": str(existing_job.id) if existing_job else None,
                    "status": existing_job.status if existing_job else existing_version.status,
                },
            )

    # Resolve or create Document
    if document_id is not None:
        doc = await session.scalar(
            select(Document).where(
                Document.id == document_id,
                Document.tenant_id == tenant.id,
                Document.is_deleted.is_(False),
            )
        )
        if not doc:
            raise HTTPException(status_code=404, detail="Target document not found.")
        max_ver = await session.scalar(
            select(func.max(DocumentVersion.version_number)).where(
                DocumentVersion.document_id == doc.id
            )
        )
        next_version = (max_ver or 0) + 1
    else:
        doc = Document(
            tenant_id=tenant.id,
            title=(title or filename).strip(),
            filename=filename,
            mime_type=validated.mime_type,
        )
        session.add(doc)
        await session.flush()
        next_version = 1

    storage_key = f"{tenant.id}/{doc.id}/v{next_version}/{filename}"
    await storage.upload_bytes(storage_key, validated.data, validated.mime_type)

    version = DocumentVersion(
        document_id=doc.id,
        tenant_id=tenant.id,
        version_number=next_version,
        content_hash=validated.content_hash,
        storage_key=storage_key,
        file_size_bytes=validated.size_bytes,
        status="pending",
    )
    session.add(version)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        race_version = await session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.tenant_id == tenant.id,
                DocumentVersion.content_hash == validated.content_hash,
            )
        )
        if race_version:
            race_job = await session.scalar(
                select(IngestionJob)
                .where(IngestionJob.document_version_id == race_version.id)
                .order_by(IngestionJob.created_at.desc())
            )
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={
                    "deduplicated": True,
                    "document_id": str(race_version.document_id),
                    "document_version_id": str(race_version.id),
                    "version_number": race_version.version_number,
                    "job_id": str(race_job.id) if race_job else None,
                    "status": race_job.status if race_job else race_version.status,
                },
            )
        raise

    job = IngestionJob(
        tenant_id=tenant.id,
        document_id=doc.id,
        document_version_id=version.id,
        status="queued",
    )
    session.add(job)
    await session.commit()

    await _push_job_to_worker(str(job.id), str(doc.id))

    return {
        "deduplicated": False,
        "document_id": str(doc.id),
        "document_version_id": str(version.id),
        "version_number": next_version,
        "job_id": str(job.id),
        "status": job.status,
    }


@router.get("")
async def list_documents(
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List all non-deleted documents for the current tenant."""
    tenant = await resolve_tenant(session, x_tenant_id)
    docs = (
        await session.scalars(
            select(Document)
            .where(Document.tenant_id == tenant.id, Document.is_deleted.is_(False))
            .order_by(Document.created_at.desc())
        )
    ).all()
    await session.commit()

    results = []
    for doc in docs:
        latest_job = await session.scalar(
            select(IngestionJob)
            .where(IngestionJob.document_id == doc.id)
            .order_by(IngestionJob.created_at.desc())
        )
        results.append(
            {
                "id": str(doc.id),
                "title": doc.title,
                "filename": doc.filename,
                "mime_type": doc.mime_type,
                "active_version_id": str(doc.active_version_id) if doc.active_version_id else None,
                "status": latest_job.status if latest_job else "pending",
                "created_at": doc.created_at.isoformat(),
            }
        )
    return results


@router.get("/jobs/{job_id}")
async def get_job_status(
    job_id: uuid.UUID,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
) -> dict:
    """Return stage-level progress for an ingestion job."""
    tenant = await resolve_tenant(session, x_tenant_id)
    job = await session.scalar(
        select(IngestionJob).where(
            IngestionJob.id == job_id,
            IngestionJob.tenant_id == tenant.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Ingestion job not found.")
    doc = await session.get(Document, job.document_id)
    return {
        "job_id": str(job.id),
        "document_id": str(job.document_id),
        "document_version_id": str(job.document_version_id),
        "filename": doc.filename if doc else None,
        "status": job.status,
        "total_pages": job.total_pages,
        "processed_pages": job.processed_pages,
        "attempt_count": job.attempt_count,
        "error_message": job.error_message,
    }


@router.get("/{document_id}/versions")
async def list_document_versions(
    document_id: uuid.UUID,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
) -> list[dict]:
    """List all versions of a document for the current tenant."""
    tenant = await resolve_tenant(session, x_tenant_id)
    doc = await session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.tenant_id == tenant.id,
            Document.is_deleted.is_(False),
        )
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    versions = (
        await session.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.version_number.desc())
        )
    ).all()
    return [
        {
            "id": str(v.id),
            "version_number": v.version_number,
            "status": v.status,
            "page_count": v.page_count,
            "file_size_bytes": v.file_size_bytes,
            "is_active": v.id == doc.active_version_id,
            "created_at": v.created_at.isoformat(),
        }
        for v in versions
    ]


@router.post("/{document_id}/versions/{version_id}/activate")
async def activate_document_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
    cache: RedisCacheService = Depends(get_cache_service),
) -> dict:
    """Atomically switch active_version_id and invalidate document cache."""
    tenant = await resolve_tenant(session, x_tenant_id)
    doc = await session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.tenant_id == tenant.id,
            Document.is_deleted.is_(False),
        )
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    version = await session.scalar(
        select(DocumentVersion).where(
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == doc.id,
            DocumentVersion.status == "indexed",
        )
    )
    if not version:
        raise HTTPException(status_code=404, detail="Indexed document version not found.")

    doc.active_version_id = version.id
    await session.commit()
    await cache.invalidate_document(tenant.id, doc.id)
    return {
        "document_id": str(doc.id),
        "active_version_id": str(version.id),
        "version_number": version.version_number,
    }


@router.delete("/{document_id}", dependencies=[Depends(require_access_code)])
async def delete_document(
    document_id: uuid.UUID,
    x_tenant_id: str | None = Header(None, alias="X-Tenant-ID"),
    session: AsyncSession = Depends(get_db),
    storage: ObjectStorageService = Depends(get_storage_service),
    cache: RedisCacheService = Depends(get_cache_service),
) -> dict:
    """Hard-delete a document, its versions, chunks, MinIO objects, and cached results."""
    tenant = await resolve_tenant(session, x_tenant_id)
    result = await hard_delete_document(
        session,
        tenant_id=tenant.id,
        document_id=document_id,
        storage=storage,
        cache=cache,
    )
    if not result["deleted"]:
        raise HTTPException(status_code=404, detail="Document not found.")
    return result
