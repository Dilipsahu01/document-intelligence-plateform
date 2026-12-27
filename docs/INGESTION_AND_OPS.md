# Ingestion and Operations

The ingestion service runs on Azure Container Apps (`0.5 vCPU`, `1.0 GiB` RAM, `minReplicas: 1`, `maxReplicas: 2`) and enforces deterministic memory and resilience controls.

---

## 1. Bounded-Memory Ingestion (`1 GiB` RAM)

| Control | Implementation |
| :--- | :--- |
| **Sequential Execution** | Incoming `POST /ingest` requests enqueue a `document_id` onto an in-memory `asyncio.Queue` consumed by a single sequential loop (`asyncio.Semaphore(1)`), preventing concurrent PDF/OCR spikes. |
| **Streaming Page Parsing** | PyMuPDF processes documents page by page, releasing rendered pixmap buffers immediately after extraction and invoking `gc.collect()` between batches. |
| **OCR & Vision Fallback** | Pages with sparse native text (`< 40` characters) or detected scan/noise anomalies render at `150 DPI` (low-memory mode) for OCR and Vision extraction. If Vision fails on a page that already contains native text, the parser falls back to the native text layer. |
| **SHA-256 Chunk Reuse** | Each chunk computes a SHA-256 `content_hash`. Re-uploaded or versioned documents reuse existing embeddings for unchanged chunks from PostgreSQL without re-calling the embedding API. |
| **Transient Retries** | In-process retry wrapper executes up to 2 retries with exponential backoff (`5s`, `15s`) for transient upstream errors before marking the job `failed`. |

---

## 2. Redis Resilience and Rate Limiting

### Primary-to-Fallback Failover

`_FailoverRedisBase` manages a client list `[REDIS_URL, REDIS_URL_2]` indexed by `_active_idx` (initially `0`):

1. All cache and rate-limit operations execute through `_with_failover`.
2. If the active Redis client raises `RedisError`, `TimeoutError`, or `OSError` (including Upstash monthly request quota exhaustion), `_active_idx` rotates to the fallback client and retries the operation immediately.
3. Subsequent operations remain pinned to the healthy fallback client for the process lifetime. If all Redis endpoints fail, cache reads/writes degrade to no-ops (`None`) without failing API requests.

### Rate Limiting & Cache Invalidation

- **Sliding-Window Rate Limiting:** Enforces per-tenant (`RATE_LIMIT_REQUESTS_PER_MINUTE`), per-IP chat (`IP_CHAT_RATE_LIMIT_PER_MINUTE`), and per-IP upload (`IP_UPLOAD_RATE_LIMIT_PER_HOUR`) limits.
- **Tag-Based Invalidation:** Cached query payloads are indexed in Redis sets (`tag:{tenant_id}:all` and `tag:{tenant_id}:doc:{document_id}`) and purged automatically when document versions change or are deleted.
