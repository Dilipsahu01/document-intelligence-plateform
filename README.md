# Document Intelligence

Document Intelligence (`https://document-intelligence-plateform.vercel.app/`) is a proprietary, multi-tenant Cloud-Native Hybrid RAG SaaS platform authored by Dilip Sahu. The system indexes PDF, DOCX, TXT, and scanned image documents and serves grounded answers with verified page citations by separating a synchronous SSE query plane from a memory-bounded asynchronous ingestion plane.

---

## System Architecture

```mermaid
flowchart LR
    subgraph QueryPlane["Synchronous Query Plane"]
        UI["Next.js 16 (Vercel)"] -->|"HTTPS / SSE (: ping keepalive)"| API["FastAPI API (Render)"]
        API -->|"Lua Rate Limit & Tag Cache (Failover)"| Redis["Upstash Redis (REDIS_URL -> REDIS_URL_2)"]
        API -->|"after_begin RLS + HNSW & GIN"| PG[("Supabase PostgreSQL")]
        API -->|"Rerank & Grounded Generation"| AI["Cloud Embedding / Jina Reranker / LLM"]
    end

    subgraph IngestionPlane["Asynchronous Ingestion Plane"]
        API -->|"Put Tenant-Prefixed Object"| S3[("Supabase S3 Storage")]
        API -->|"POST /ingest (X-Worker-Secret)"| Worker["Worker Service (Azure Container Apps, 1 GiB)"]
        Worker -->|"Stream Parse / OCR / Vision"| S3
        Worker -->|"pg_advisory_xact_lock + Upsert Chunks"| PG
    end
```

---

## Engineering Highlights

- **Multi-Tenant RLS Isolation:** Injects transaction-local `app.tenant_id` via `set_config(..., true)` and automatically re-applies it on subsequent transactions through SQLAlchemy `after_begin` hooks, paired with conditional `statement_cache_size=0` for PgBouncer compatibility and tenant-prefixed S3 paths.
- **Hybrid Retrieval & Grounding:** Executes single-round-trip `pgvector` HNSW + PostgreSQL `tsvector` GIN search fused with Reciprocal Rank Fusion (`k = 60`), followed by Jina cross-encoder reranking (`0.25` confidence gate), deterministic citation/numeric verification, and immediate `: ping` SSE keepalive emission.
- **1 GiB Memory-Bounded Ingestion:** Runs sequential `asyncio.Semaphore(1)` processing with per-page `pymupdf.TOOLS.store_shrink(100)` and `gc.collect()`, `pg_advisory_xact_lock` SHA-256 chunk deduplication, `5m` stale lock recovery via `FOR UPDATE SKIP LOCKED`, and a `60s` `_periodic_recovery_loop`.
- **Resilient Redis Failover:** Enforces sliding-window rate limits via an atomic `_SLIDING_WINDOW_LUA` script and performs transparent primary-to-fallback switching (`REDIS_URL` to `REDIS_URL_2`) on connection or quota errors.

---

## Documentation Index

| Document | Scope |
| :--- | :--- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | End-to-end SSE query (`: ping`, HNSW + GIN RRF, Jina reranker, guardrails) and HTTP-push ingestion pipelines. |
| [docs/SECURITY_AND_TENANCY.md](docs/SECURITY_AND_TENANCY.md) | `app.tenant_id` RLS policies, SQLAlchemy `after_begin` re-injection, PgBouncer `statement_cache_size=0`, and S3 isolation. |
| [docs/INGESTION_AND_RESILIENCE.md](docs/INGESTION_AND_RESILIENCE.md) | `1 GiB` memory bounds, `pg_advisory_xact_lock` deduplication, `60s` recovery sweeps, and atomic Redis Lua failover. |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Vercel, Render, Azure Container Apps, Supabase, and Upstash topology and environment variable reference. |

---

## Proprietary Copyright Notice

Copyright © 2026 Dilip Sahu. All Rights Reserved. Unauthorized copying, modification, distribution, or commercial use of this software and its documentation is strictly prohibited.
