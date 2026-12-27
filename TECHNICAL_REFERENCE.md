# Technical Reference

This document maps the high-level architecture described in [README.md](README.md) to concrete source files, symbols, database migrations, environment variables, and CI/CD workflows.

---

## 1. Ingestion, Workers & Memory Guards

- **Worker Entrypoint (`backend/app/worker.py`):**
  - FastAPI worker service (`app`) exposing `GET /health` (zero DB/Redis queries) and `POST /ingest` (authenticated via `X-Worker-Secret` using `hmac.compare_digest`).
  - `lifespan`: Resets stale processing jobs (`> 15 min`) back to `'queued'`, recovers all queued `IngestionJob` rows on boot, and runs a single sequential consumer (`asyncio.Semaphore(1)` + `gc.collect()`).
  - `process_ingestion_job`: Executes an atomic `UPDATE ingestion_jobs ... WHERE status = 'queued' RETURNING id` claim, then runs parsing/OCR/chunking/embedding with up to 2 in-process retries (`5s`, `15s` backoff) for transient errors.
- **API Push (`backend/app/api/documents.py`):**
  - `_push_job_to_worker`: Fires a non-blocking `POST {WORKER_URL}/ingest` (`timeout=5.0`, `X-Worker-Secret`) after committing the `queued` job; failures log a warning without failing the `202` upload.
- **Document Parsing & Memory Budgeting (`backend/app/services/ingestion/parser.py`):**
  - `_get_container_memory_limit_mb`: Reads `/sys/fs/cgroup/memory.max` (cgroups v2), `/sys/fs/cgroup/memory/memory.limit_in_bytes` (cgroups v1), or `/proc/meminfo`.
  - `_enforce_memory_budget`: Checks `/proc/self/status` `VmRSS` before each PDF page and aborts cleanly with `MemoryError` at 80% of container memory (`_MEMORY_RESERVE_RATIO = 0.20`).
  - `low_memory_mode`: Uses PyMuPDF `store_shrink(100)` / `dpi=150` and routes scanned/sparse PDF pages and images directly to cloud Vision instead of spawning Tesseract subprocesses.
- **Validation & Chunking:**
  - `backend/app/services/ingestion/validator.py`: `validate_upload` checks magic bytes, file extensions, and `MAX_UPLOAD_SIZE_MB`.
  - `backend/app/services/ingestion/chunker.py`: `chunk_blocks` structures prose/tables and computes `SHA-256` `content_hash` for embedding reuse across document versions.

---

## 2. Hybrid Retrieval, Grounding & Provider Abstractions

- **Retrieval (`backend/app/services/retrieval.py`):**
  - `hybrid_search` / `hybrid_search_multi`: Executes dense `pgvector` HNSW cosine search and PostgreSQL `tsvector` GIN (`plainto_tsquery` + `ts_rank_cd`) in a single `UNION ALL` database round-trip, deduplicates via Reciprocal Rank Fusion (`rrf_k = 60`), and reranks candidates.
- **Confidence Gating & Query Expansion (`backend/app/services/rag/guardrails.py`):**
  - `retrieve_with_confidence_gate`: Triggers `generate_query_expansions` (`fast_model`) when `top_score < expansion_threshold` (`0.55`) and abstains when final `top_score < confidence_threshold` (`0.25`).
- **Chat & Grounding (`backend/app/services/chat.py`, `backend/app/services/rag/grounding_verifier.py`):**
  - `rewrite_query`, `build_rag_messages` (with `<untrusted_context>` delimiters and fiscal-year matching rules), `sanitize_markdown`, `validate_citations`.
  - `verify_answer_grounding`: Deterministically verifies numbers, percentages, currencies, dates, and ID codes against cited chunks (including cardinal/ordinal word equivalence for `1`–`12`).
- **Provider Interfaces (`backend/app/services/providers/`):**
  - `base.py`: `LLMProvider`, `EmbeddingProvider`, `RerankProvider`.
  - `llm.py`: `GeminiLLMProvider`, `GroqLLMProvider`, `AnthropicLLMProvider` (`get_llm_provider`).
  - `embedding.py`: `JinaEmbeddingProvider` (with HTTP `429` retry backoff), `CohereEmbeddingProvider` (`get_embedding_provider`).
  - `rerank.py`: `JinaRerankProvider`, `CohereRerankProvider` (`get_rerank_provider`).

---

## 3. Multi-Tenant Isolation, Caching & Deletion

- **Database Schema & RLS (`backend/alembic/versions/`):**
  - `0001_initial_schema.py`, `0002_feedback_and_guardrails.py`, `0003_tenant_rls.py`.
  - `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` applied to `documents`, `document_versions`, `chunks`, `ingestion_jobs`, `conversations`, `messages`, and `message_feedback` via `tenant_isolation` policies.
- **Session Scoping (`backend/app/db/session.py`, `backend/app/api/documents.py`):**
  - `resolve_tenant`: Resolves `X-Tenant-ID` (or `"default"` tenant) and calls `set_tenant_rls` (`set_config('app.tenant_id', ..., true)`).
  - `set_bypass_rls`: Used only for worker `job_id` lookup and `_sweep_orphaned_jobs`.
- **Hard Deletion & Rate Limiting:**
  - `backend/app/services/deletion.py`: `hard_delete_document` removes records from PostgreSQL, S3/MinIO, and Redis cache tags.
  - `backend/app/services/cache.py`: `RedisCacheService`, `SlidingWindowRateLimiter`.

---

## 4. CI/CD Workflows & Environment Configuration

- **GitHub Actions Workflows (`.github/workflows/`):**
  - `ci.yml`: Runs `backend` (`uv run pytest -v`), `frontend` (`npx tsc --noEmit`, `npm run build`), `CodeQL`, and `deploy` (triggers `VERCEL_DEPLOY_HOOK`, `RENDER_API_DEPLOY_HOOK`, `RENDER_WORKER_DEPLOY_HOOK` on `main`).
  - `release.yml`: Publishes GitHub Releases on `v*` tags.
  - `keepalive.yml`: Periodic database keep-alive ping.
- **Deployment & Access Config:**
  - `frontend/vercel.json`: Disables auto-deploy on git push so deployments remain CI-gated.
  - `render.yaml`: Defines `docintel-api` and `docintel-worker` Docker services.
  - `backend/app/services/security.py`: `require_access_code` (`ACCESS_CODES`, `X-Access-Code`, `?code=`).
  - `backend/app/config.py`: `Settings` (`RATE_LIMIT_REQUESTS_PER_MINUTE`, `IP_CHAT_RATE_LIMIT_PER_MINUTE`, `IP_UPLOAD_RATE_LIMIT_PER_HOUR`, `LOW_MEMORY_MODE`, `ENABLE_VISION_FALLBACK`).
