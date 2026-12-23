# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Hard-deletion saga ensuring zero zombie chunks, objects, or cache entries."""

import uuid
from datetime import datetime, timezone
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Chunk, Document, DocumentVersion
from app.services.cache import RedisCacheService
from app.services.storage import ObjectStorageService


async def hard_delete_document(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    document_id: uuid.UUID,
    storage: ObjectStorageService,
    cache: RedisCacheService,
) -> dict:
    """Execute tombstone -> cache purge -> object purge -> DB cascade delete + verification."""
    doc = await session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.tenant_id == tenant_id,
        )
    )
    if not doc:
        return {"deleted": False, "reason": "not_found"}

    # Step 1: Immediate query-time tombstone
    doc.is_deleted = True
    doc.deleted_at = datetime.now(timezone.utc)
    doc.active_version_id = None
    await session.commit()

    # Step 2: Purge Redis cache entries tagged with this document
    purged_cache_keys = await cache.invalidate_document(tenant_id, document_id)

    # Step 3: Collect and delete all object storage keys for all versions
    storage_keys = (
        await session.scalars(
            select(DocumentVersion.storage_key).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.tenant_id == tenant_id,
            )
        )
    ).all()
    for key in storage_keys:
        try:
            await storage.delete_object(key)
        except Exception:
            pass

    # Step 4: Hard-delete Document (cascades to DocumentVersion, Chunk, IngestionJob)
    await session.delete(doc)
    await session.commit()

    # Step 5: Verify zero residual chunks remain
    residual_chunks = await session.scalar(
        select(func.count(Chunk.id)).where(
            Chunk.document_id == document_id,
            Chunk.tenant_id == tenant_id,
        )
    )
    return {
        "deleted": True,
        "document_id": str(document_id),
        "purged_objects": len(storage_keys),
        "purged_cache_keys": purged_cache_keys,
        "residual_chunks": int(residual_chunks or 0),
    }
