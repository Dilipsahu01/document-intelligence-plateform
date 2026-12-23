# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Redis caching with tag-based invalidation and sliding-window rate limiting."""

import hashlib
import json
import time
import uuid
from functools import lru_cache
import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.config import get_settings


class RedisCacheService:
    """Tenant-scoped Redis cache with document-tag invalidation."""

    def __init__(self, redis_url: str) -> None:
        self._redis = aioredis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=10,
            socket_timeout=10,
            health_check_interval=30,
            retry_on_timeout=True,
        )

    @staticmethod
    def build_query_key(
        tenant_id: uuid.UUID,
        query: str,
        *,
        namespace: str = "retrieval",
        extra: str = "",
    ) -> str:
        normalized = " ".join(query.strip().lower().split())
        digest = hashlib.sha256(f"{normalized}|{extra}".encode("utf-8")).hexdigest()[:24]
        return f"cache:{tenant_id}:{namespace}:{digest}"

    async def get_json(self, key: str) -> dict | list | None:
        try:
            raw = await self._redis.get(key)
        except (RedisError, TimeoutError, OSError):
            return None
        if raw is None:
            return None
        return json.loads(raw)

    async def set_json(
        self,
        key: str,
        value: dict | list,
        *,
        tenant_id: uuid.UUID,
        document_ids: list[str] | None = None,
        ttl_seconds: int = 300,
    ) -> None:
        payload = json.dumps(value)
        try:
            pipe = self._redis.pipeline()
            pipe.set(key, payload, ex=ttl_seconds)
            tenant_tag = f"tag:{tenant_id}:all"
            pipe.sadd(tenant_tag, key)
            pipe.expire(tenant_tag, ttl_seconds)
            for doc_id in document_ids or []:
                doc_tag = f"tag:{tenant_id}:doc:{doc_id}"
                pipe.sadd(doc_tag, key)
                pipe.expire(doc_tag, ttl_seconds)
            await pipe.execute()
        except (RedisError, TimeoutError, OSError):
            pass

    async def invalidate_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> int:
        """Purge all cached entries referencing a specific document."""
        doc_tag = f"tag:{tenant_id}:doc:{document_id}"
        try:
            keys = list(await self._redis.smembers(doc_tag))
            deleted = 0
            if keys:
                deleted = await self._redis.delete(*keys)
            await self._redis.delete(doc_tag)
            return int(deleted)
        except (RedisError, TimeoutError, OSError):
            return 0

    async def invalidate_tenant(self, tenant_id: uuid.UUID) -> int:
        """Purge all cached entries for a tenant (e.g. on new version activation)."""
        tenant_tag = f"tag:{tenant_id}:all"
        try:
            keys = list(await self._redis.smembers(tenant_tag))
            deleted = 0
            if keys:
                deleted = await self._redis.delete(*keys)
            await self._redis.delete(tenant_tag)
            return int(deleted)
        except (RedisError, TimeoutError, OSError):
            return 0

    async def close(self) -> None:
        await self._redis.aclose()


class SlidingWindowRateLimiter:
    """Redis sorted-set sliding-window rate limiter per tenant."""

    def __init__(self, redis_url: str, max_requests: int = 30, window_seconds: int = 60) -> None:
        self._redis = aioredis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=10,
            socket_timeout=10,
            health_check_interval=30,
            retry_on_timeout=True,
        )
        self.max_requests = max_requests
        self.window_seconds = window_seconds

    async def check(self, identifier: uuid.UUID | str, scope: str = "tenant") -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds); fails open on transient Redis timeouts."""
        now = time.time()
        window_start = now - self.window_seconds
        key = f"ratelimit:{scope}:{identifier}"
        member = f"{now}:{uuid.uuid4().hex[:8]}"

        try:
            pipe = self._redis.pipeline()
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zcard(key)
            pipe.zadd(key, {member: now})
            pipe.expire(key, self.window_seconds + 1)
            _, current_count, _, _ = await pipe.execute()

            if current_count >= self.max_requests:
                await self._redis.zrem(key, member)
                oldest = await self._redis.zrange(key, 0, 0, withscores=True)
                retry_after = (
                    max(1, int(self.window_seconds - (now - oldest[0][1])))
                    if oldest
                    else self.window_seconds
                )
                return False, retry_after
            return True, 0
        except (RedisError, TimeoutError, OSError):
            return True, 0

    async def close(self) -> None:
        await self._redis.aclose()


@lru_cache
def get_cache_service() -> RedisCacheService:
    """Return a cached RedisCacheService instance."""
    return RedisCacheService(get_settings().redis_url)


@lru_cache
def get_rate_limiter() -> SlidingWindowRateLimiter:
    """Return a cached per-tenant chat SlidingWindowRateLimiter instance."""
    settings = get_settings()
    return SlidingWindowRateLimiter(
        settings.redis_url,
        max_requests=settings.rate_limit_requests_per_minute,
        window_seconds=60,
    )


@lru_cache
def get_ip_chat_rate_limiter() -> SlidingWindowRateLimiter:
    """Return a cached per-IP chat SlidingWindowRateLimiter instance."""
    settings = get_settings()
    return SlidingWindowRateLimiter(
        settings.redis_url,
        max_requests=settings.ip_chat_rate_limit_per_minute,
        window_seconds=60,
    )


@lru_cache
def get_ip_upload_rate_limiter() -> SlidingWindowRateLimiter:
    """Return a cached per-IP upload SlidingWindowRateLimiter instance."""
    settings = get_settings()
    return SlidingWindowRateLimiter(
        settings.redis_url,
        max_requests=settings.ip_upload_rate_limit_per_hour,
        window_seconds=3600,
    )
