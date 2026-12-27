# Ingestion and Resilience

The ingestion worker (`backend/app/worker.py`) operates on Azure Container Apps within a strict `1.0 GiB` RAM allocation (`0.5 vCPU`, `minReplicas: 1`, `maxReplicas: 2`).

---

## 1. Bounded-Memory Ingestion (`1 GiB` RAM)

- **Sequential Consumer:** `POST /ingest` enqueues `document_id` onto an in-memory `asyncio.Queue` drained by `_consumer_loop` under `asyncio.Semaphore(1)`, preventing concurrent PDF parsing spikes.
- **Per-Page Memory Reclamation:** `backend/app/services/ingestion/parser.py` renders sparse/scanned pages at `150 DPI` in low-memory mode, immediately sets `pix = None`, calls `pymupdf.TOOLS.store_shrink(100)`, and invokes `gc.collect()` after every page. If Vision OCR fails on a page that already has native text (`>= 40` chars), the parser falls back to native text extraction.
- **Atomic SHA-256 Deduplication:** Before querying existing `Chunk.content_hash` embeddings, the worker acquires transaction-scoped advisory locks in deterministic sorted order (`SELECT pg_advisory_xact_lock(hashtext(:h))`), serializing concurrent uploads of identical documents so embeddings are reused rather than recomputed.

---

## 2. Recovery Sweeps & Retry Policy

- **Startup & Periodic Sweep:** `_recover_queued_jobs` resets stale `parsing`/`ocr`/`chunking`/`embedding` jobs older than `5 minutes` using `UPDATE ... WHERE id IN (... FOR UPDATE SKIP LOCKED)`. Alongside startup recovery, `_periodic_recovery_loop` runs every `60 seconds` to enqueue stranded `queued` jobs older than `60s` (caused by missed `5.0s` HTTP pushes while `minReplicas: 1` remains warm).
- **Transient Backoff:** In-process retries execute up to 2 attempts with `5s` and `15s` delays for transient upstream failures before transitioning the job to `failed`.

---

## 3. Atomic Redis Rate Limiting & Failover

- **Atomic Lua Script:** `SlidingWindowRateLimiter.check` in `backend/app/services/cache.py` executes `_SLIDING_WINDOW_LUA` via `EVAL` (`ZREMRANGEBYSCORE`, `ZCARD`, `ZRANGE`, `ZADD`, `EXPIRE`) in a single atomic operation, eliminating multi-step pipeline races.
- **Primary-to-Fallback Failover:** `_FailoverRedisBase` maintains `[REDIS_URL, REDIS_URL_2]`. When `_with_failover` catches `(RedisError, TimeoutError, OSError)` (including Upstash monthly quota exhaustion), `_active_idx` switches to the fallback client and retries the command immediately. If all Redis endpoints fail, cache operations degrade to no-ops and rate limiting fails open.
