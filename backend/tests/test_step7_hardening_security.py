# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Step 7 tests: Turnstile/HMAC clearance, worker auth/redaction, RLS after_begin, Redis failover, and GZip."""

import uuid

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
import httpx
from httpx import ASGITransport
import pytest
from redis.exceptions import RedisError
from sqlalchemy import text

from app.config import get_settings
from app.db.models import Tenant
from app.db.session import create_engine_and_sessionmaker, set_tenant_rls
from app.main import _NonSSEGZipMiddleware, app
from app.services.cache import RedisCacheService
from app.services.security import create_human_token, verify_human_token
from app.worker import _sanitize_error, app as worker_app


@pytest.mark.asyncio
async def test_turnstile_enforcement_and_human_token_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Turnstile 403 rejection and IP-bound HMAC X-Human-Token validation."""
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "test-turnstile-secret")
    get_settings.cache_clear()
    try:
        token = create_human_token("203.0.113.10", ttl_seconds=60)
        assert verify_human_token(token, "203.0.113.10") is True
        assert verify_human_token(token, "198.51.100.99") is False

        expired = create_human_token("203.0.113.10", ttl_seconds=-5)
        assert verify_human_token(expired, "203.0.113.10") is False

        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            no_tok = await client.post(
                "/api/chat/stream",
                headers={"X-Forwarded-For": "203.0.113.10"},
                json={"query": "hello"},
            )
            assert no_tok.status_code == 403

            bad_human = await client.post(
                "/api/chat/stream",
                headers={
                    "X-Forwarded-For": "203.0.113.10",
                    "X-Human-Token": "9999999999.invalidsig",
                },
                json={"query": "hello"},
            )
            assert bad_human.status_code == 403

            # Valid X-Human-Token passes Turnstile (reaches tenant check -> 404/422 or 200)
            valid_human = await client.post(
                "/api/chat/stream",
                headers={
                    "X-Forwarded-For": "203.0.113.10",
                    "X-Human-Token": token,
                    "X-Tenant-ID": str(uuid.uuid4()),
                },
                json={"query": "hello"},
            )
            assert valid_human.status_code != 403
    finally:
        monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_worker_auth_and_error_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify worker /ingest rejects invalid secrets and _sanitize_error redacts URL keys."""
    monkeypatch.setenv("WORKER_SECRET", "unit-test-worker-secret")
    get_settings.cache_clear()
    try:
        transport = ASGITransport(app=worker_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            missing = await client.post("/ingest", json={"document_id": str(uuid.uuid4())})
            assert missing.status_code == 401

            wrong = await client.post(
                "/ingest",
                headers={"X-Worker-Secret": "wrong-secret"},
                json={"document_id": str(uuid.uuid4())},
            )
            assert wrong.status_code == 401
    finally:
        monkeypatch.delenv("WORKER_SECRET", raising=False)
        get_settings.cache_clear()

    raw_err = RuntimeError(
        "Client error '400 Bad Request' for url "
        "'https://generativelanguage.googleapis.com/v1beta/models/gemini:generateContent"
        "?key=AIzaSecretValue123&token=tok_abc'"
    )
    sanitized = _sanitize_error(raw_err)
    assert "AIzaSecretValue123" not in sanitized
    assert "tok_abc" not in sanitized
    assert "key=[REDACTED]" in sanitized
    assert "token=[REDACTED]" in sanitized


@pytest.mark.asyncio
async def test_rls_persists_across_intermediate_commit() -> None:
    """Verify after_begin hook re-applies app.tenant_id after session.commit()."""
    engine, session_factory = create_engine_and_sessionmaker()
    try:
        async with session_factory() as session:
            tenant = Tenant(name="RLS Hook Tenant", slug=f"rls-hook-{uuid.uuid4().hex[:8]}")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

            await set_tenant_rls(session, tenant_id)
            await session.commit()

            # New transaction on the same AsyncSession must retain app.tenant_id
            current_tid = await session.scalar(text("SELECT current_setting('app.tenant_id', true)"))
            assert current_tid == str(tenant_id)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_redis_failover_switches_to_fallback_on_error() -> None:
    """Verify _FailoverRedisBase switches from primary to fallback on RedisError."""

    class FailingRedis:
        async def get(self, _key: str):
            raise RedisError("ERR max requests limit exceeded")

        async def aclose(self) -> None:
            return None

    class HealthyFallbackRedis:
        async def get(self, _key: str) -> str:
            return '{"ok": true}'

        async def aclose(self) -> None:
            return None

    cache = RedisCacheService("redis://localhost:6379/0", fallback_url="redis://localhost:6379/1")
    await cache.close()
    cache._clients = [FailingRedis(), HealthyFallbackRedis()]  # type: ignore[list-item]
    cache._active_idx = 0

    result = await cache.get_json("cache:test:key")
    assert result == {"ok": True}
    assert cache._active_idx == 1


@pytest.mark.asyncio
async def test_gzip_compresses_large_json_and_skips_sse_stream() -> None:
    """Verify _NonSSEGZipMiddleware compresses >1KB REST JSON and leaves /stream uncompressed."""
    test_app = FastAPI()
    test_app.add_middleware(_NonSSEGZipMiddleware, minimum_size=1000)

    @test_app.get("/api/documents")
    async def large_json():
        return {"items": ["x" * 100 for _ in range(30)]}

    @test_app.post("/api/chat/stream")
    async def sse_stream():
        async def gen():
            yield ": ping\n\n"
            yield "event: token\ndata: " + ("a" * 1500) + "\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    transport = ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        json_res = await client.get("/api/documents", headers={"Accept-Encoding": "gzip"})
        assert json_res.status_code == 200
        assert json_res.headers.get("content-encoding") == "gzip"

        sse_res = await client.post("/api/chat/stream", headers={"Accept-Encoding": "gzip"})
        assert sse_res.status_code == 200
        assert "gzip" not in sse_res.headers.get("content-encoding", "")


@pytest.mark.asyncio
async def test_cleanup_inactive_tenants_purges_old_and_keeps_recent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify /api/admin/cleanup-inactive requires X-Worker-Secret and purges >7d tenants."""
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv("WORKER_SECRET", "cleanup-test-secret")
    get_settings.cache_clear()
    engine, session_factory = create_engine_and_sessionmaker()
    old_id = uuid.uuid4()
    recent_id = uuid.uuid4()
    try:
        async with session_factory() as session:
            now = datetime.now(timezone.utc)
            session.add(
                Tenant(
                    id=old_id,
                    name="Stale Workspace",
                    slug=f"ws-old-{old_id.hex[:8]}",
                    last_active_at=now - timedelta(days=9),
                )
            )
            session.add(
                Tenant(
                    id=recent_id,
                    name="Active Workspace",
                    slug=f"ws-act-{recent_id.hex[:8]}",
                    last_active_at=now - timedelta(days=1),
                )
            )
            await session.commit()

        # Reload settings on app.main for this test
        import app.main as main_mod
        monkeypatch.setattr(main_mod, "settings", get_settings())

        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bad = await client.post("/api/admin/cleanup-inactive")
            assert bad.status_code == 401

            ok = await client.post(
                "/api/admin/cleanup-inactive?inactive_days=7",
                headers={"X-Worker-Secret": "cleanup-test-secret"},
            )
            assert ok.status_code == 200
            assert ok.json()["deleted_tenants"] >= 1

        async with session_factory() as session:
            assert await session.get(Tenant, old_id) is None
            assert await session.get(Tenant, recent_id) is not None
    finally:
        monkeypatch.delenv("WORKER_SECRET", raising=False)
        get_settings.cache_clear()
        await engine.dispose()
