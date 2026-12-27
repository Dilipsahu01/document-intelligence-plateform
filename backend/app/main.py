# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hmac

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy import delete, select
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.chat import router as chat_router
from app.api.documents import router as documents_router
from app.config import get_settings
from app.db.models import (
    Chunk,
    Conversation,
    Document,
    DocumentVersion,
    IngestionJob,
    Message,
    MessageFeedback,
    Tenant,
)
from app.db.session import async_session_factory, set_bypass_rls, set_tenant_rls
from app.services.cache import get_cache_service
from app.services.providers.http_pool import close_http_clients
from app.services.storage import get_storage_service
from app.services.security import (
    configured_access_codes,
    create_human_token,
    get_client_ip,
    is_access_authorized,
    verify_turnstile_with_cloudflare,
)

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle resources."""
    yield
    await close_http_clients()


class _NonSSEGZipMiddleware:
    """Apply GZip (>1 KB) to REST JSON routes while leaving SSE /stream unbuffered."""

    def __init__(self, app: ASGIApp, minimum_size: int = 1000) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not scope.get("path", "").endswith("/stream"):
            await self.gzip(scope, receive, send)
            return
        await self.app(scope, receive, send)


app = FastAPI(
    title="Document Intelligence Platform API",
    version="2.3.1",
    lifespan=lifespan,
)

app.add_middleware(_NonSSEGZipMiddleware, minimum_size=1000)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(documents_router)
app.include_router(chat_router)


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Liveness check endpoint."""
    return {"status": "ok", "version": "2.3.1"}


@app.get("/api/auth/status")
async def auth_status(
    x_access_code: str | None = Header(None, alias="X-Access-Code"),
) -> dict[str, bool]:
    """Report whether invite access codes are enabled and if the caller is authorized."""
    return {
        "requires_code": bool(configured_access_codes()),
        "authorized": is_access_authorized(x_access_code),
    }


@app.post("/api/auth/verify-turnstile")
async def verify_turnstile_session(
    request: Request,
    x_turnstile_token: str | None = Header(None, alias="X-Turnstile-Token"),
) -> dict[str, str | bool | int]:
    """Exchange a single-use Cloudflare Turnstile token for an IP-bound clearance token."""
    if not settings.turnstile_secret_key.strip():
        return {"verified": True, "token": "", "expires_in": 0}
    if not x_turnstile_token or not x_turnstile_token.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Turnstile token required.",
        )
    client_ip = get_client_ip(request)
    await verify_turnstile_with_cloudflare(x_turnstile_token, client_ip)
    return {
        "verified": True,
        "token": create_human_token(client_ip),
        "expires_in": 7200,
    }


@app.post("/api/admin/cleanup-inactive")
async def cleanup_inactive_tenants(
    inactive_days: int = 7,
    x_worker_secret: str | None = Header(None, alias="X-Worker-Secret"),
) -> dict[str, int]:
    """Delete workspaces, DB rows, and S3 files inactive for more than inactive_days."""
    expected = settings.worker_secret
    if not expected or not x_worker_secret or not hmac.compare_digest(x_worker_secret, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid worker secret.")

    cutoff = datetime.now(timezone.utc) - timedelta(days=inactive_days)
    storage = get_storage_service()
    cache = get_cache_service()
    deleted_tenants = 0
    deleted_s3 = 0

    async with async_session_factory() as session:
        await set_bypass_rls(session, True)
        stale_tenants = (
            await session.scalars(
                select(Tenant).where(
                    Tenant.slug != "default",
                    Tenant.last_active_at < cutoff,
                )
            )
        ).all()

        for tenant in stale_tenants:
            await set_bypass_rls(session, False)
            await set_tenant_rls(session, tenant.id)

            storage_keys = (
                await session.scalars(
                    select(DocumentVersion.storage_key).where(
                        DocumentVersion.tenant_id == tenant.id
                    )
                )
            ).all()
            for key in storage_keys:
                try:
                    storage.delete_object(key)
                    deleted_s3 += 1
                except Exception:
                    pass

            await cache.invalidate_tenant(tenant.id)
            for model in (
                MessageFeedback,
                Message,
                Conversation,
                IngestionJob,
                Chunk,
                DocumentVersion,
                Document,
            ):
                await session.execute(delete(model).where(model.tenant_id == tenant.id))
            await session.execute(delete(Tenant).where(Tenant.id == tenant.id))
            deleted_tenants += 1

        await session.commit()

    return {"deleted_tenants": deleted_tenants, "deleted_s3_objects": deleted_s3}
