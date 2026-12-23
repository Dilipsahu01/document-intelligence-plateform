# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager
from fastapi import FastAPI, Header
from fastapi.middleware.cors import CORSMiddleware

from app.api.chat import router as chat_router
from app.api.documents import router as documents_router
from app.config import get_settings
from app.services.providers.http_pool import close_http_clients
from app.services.security import configured_access_codes, is_access_authorized

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle resources."""
    yield
    await close_http_clients()
    arq_pool = getattr(app.state, "arq_pool", None)
    if arq_pool is not None:
        await arq_pool.aclose()


app = FastAPI(
    title="Document Intelligence Platform API",
    version="2.3.1",
    lifespan=lifespan,
)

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
