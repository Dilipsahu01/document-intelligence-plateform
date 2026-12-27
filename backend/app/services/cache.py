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

from app.config import get_settings, normalize_redis_dsn


def _make_redis_client(redis_url: str) -> aioredis.Redis:
    return aioredis.from_url(
        normalize_redis_dsn(redis_url),
        decode_responses=True,
        socket_connect_timeout=10,
        socket_timeout=10,
        health_check_interval=30,
        retry_on_timeout=True,
    )


class _FailoverRedisBase:
    """Shared primary -> fallback Redis client switching on connection/quota errors."""

    def __init__(self, redis_url: str, fallback_url: str | None = None) -> None:
        if fallback_url is None:
            fallback_url = get_settings().redis_url_2
        primary = normalize_redis_dsn(redis_url)
        fallback = normalize_redis_dsn(fallback_url or "")
        self._clients: list[aioredis.Redis] = [_make_redis_client(primary)]
        if fallback and fallback != primary:
            self._clients.append(_make_redis_client(fallback))
        self._active_idx = 0

    @property
    def _redis(self) -> aioredis.Redis:
        return self._clients[self._active_idx]

    async def _with_failover(self, op):
        try:
            return await op(self._clients[self._active_idx])
        except (RedisError, TimeoutError, OSError):
            if len(self._clients) > 1:
                next_idx = (self._active_idx + 1) % len(self._clients)
                self._active_idx = next_idx
                return await op(self._clients[next_idx])
            raise

    async def close(self) -> None:
        for client in self._clients:
            await client.aclose()


class RedisCacheService(_FailoverRedisBase):
    """Tenant-scoped Redis cache with document-tag invalidation and failover."""

    def __init__(self, redis_url: str, fallback_url: str | None = None) -> None:
        super().__init__(redis_url, fallback_url)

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
            raw = await self._with_failover(lambda r: r.get(key))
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

        async def _write(r: aioredis.Redis) -> None:
            pipe = r.pipeline()
            pipe.set(key, payload, ex=ttl_seconds)
            tenant_tag = f"tag:{tenant_id}:all"
            pipe.sadd(tenant_tag, key)
            pipe.expire(tenant_tag, ttl_seconds)
            for doc_id in document_ids or []:
                doc_tag = f"tag:{tenant_id}:doc:{doc_id}"
                pipe.sadd(doc_tag, key)
                pipe.expire(doc_tag, ttl_seconds)
            await pipe.execute()

        try:
            await self._with_failover(_write)
        except (RedisError, TimeoutError, OSError):
            pass

    async def invalidate_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> int:
        """Purge all cached entries referencing a specific document."""
        doc_tag = f"tag:{tenant_id}:doc:{document_id}"

        async def _inv(r: aioredis.Redis) -> int:
            keys = list(await r.smembers(doc_tag))
            deleted = 0
            if keys:
                deleted = await r.delete(*keys)
            await r.delete(doc_tag)
            return int(deleted)

        try:
            return await self._with_failover(_inv)
        except (RedisError, TimeoutError, OSError):
            return 0

    async def invalidate_tenant(self, tenant_id: uuid.UUID) -> int:
        """Purge all cached entries for a tenant (e.g. on new version activation)."""
        tenant_tag = f"tag:{tenant_id}:all"

        async def _inv(r: aioredis.Redis) -> int:
            keys = list(await r.smembers(tenant_tag))
            deleted = 0
            if keys:
                deleted = await r.delete(*keys)
            await r.delete(tenant_tag)
            return int(deleted)

        try:
            return await self._with_failover(_inv)
        except (RedisError, TimeoutError, OSError):
            return 0


_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window_start = tonumber(ARGV[2])
local window_seconds = tonumber(ARGV[3])
local max_requests = tonumber(ARGV[4])
local member = ARGV[5]

redis.call('ZREMRANGEBYSCORE', key, 0, window_start)
local current_count = redis.call('ZCARD', key)
if current_count >= max_requests then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_after = window_seconds
    if oldest and oldest[2] then
        retry_after = math.max(1, math.floor(window_seconds - (now - tonumber(oldest[2]))))
    end
    return {0, retry_after}
end

redis.call('ZADD', key, now, member)
redis.call('EXPIRE', key, window_seconds + 1)
return {1, 0}
"""


class SlidingWindowRateLimiter(_FailoverRedisBase):
    """Redis sorted-set sliding-window rate limiter per tenant with failover."""

    def __init__(
        self,
        redis_url: str,
        max_requests: int = 30,
        window_seconds: int = 60,
        fallback_url: str | None = None,
    ) -> None:
        super().__init__(redis_url, fallback_url)
        self.max_requests = max_requests
        self.window_seconds = window_seconds

    async def check(self, identifier: uuid.UUID | str, scope: str = "tenant") -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds); fails open on transient Redis timeouts."""
        now = time.time()
        window_start = now - self.window_seconds
        key = f"ratelimit:{scope}:{identifier}"
        member = f"{now}:{uuid.uuid4().hex[:8]}"

        async def _check(r: aioredis.Redis) -> tuple[bool, int]:
            res = await r.eval(
                _SLIDING_WINDOW_LUA,
                1,
                key,
                str(now),
                str(window_start),
                str(self.window_seconds),
                str(self.max_requests),
                member,
            )
            return bool(int(res[0])), int(res[1])

        try:
            return await self._with_failover(_check)
        except (RedisError, TimeoutError, OSError):
            return True, 0


@lru_cache
def get_cache_service() -> RedisCacheService:
    """Return a cached RedisCacheService instance."""
    settings = get_settings()
    return RedisCacheService(settings.redis_url, fallback_url=settings.redis_url_2)


@lru_cache
def get_rate_limiter() -> SlidingWindowRateLimiter:
    """Return a cached per-tenant chat SlidingWindowRateLimiter instance."""
    settings = get_settings()
    return SlidingWindowRateLimiter(
        settings.redis_url,
        max_requests=settings.rate_limit_requests_per_minute,
        window_seconds=60,
        fallback_url=settings.redis_url_2,
    )


@lru_cache
def get_ip_chat_rate_limiter() -> SlidingWindowRateLimiter:
    """Return a cached per-IP chat SlidingWindowRateLimiter instance."""
    settings = get_settings()
    return SlidingWindowRateLimiter(
        settings.redis_url,
        max_requests=settings.ip_chat_rate_limit_per_minute,
        window_seconds=60,
        fallback_url=settings.redis_url_2,
    )


@lru_cache
def get_ip_upload_rate_limiter() -> SlidingWindowRateLimiter:
    """Return a cached per-IP upload SlidingWindowRateLimiter instance."""
    settings = get_settings()
    return SlidingWindowRateLimiter(
        settings.redis_url,
        max_requests=settings.ip_upload_rate_limit_per_hour,
        window_seconds=3600,
        fallback_url=settings.redis_url_2,
    )
