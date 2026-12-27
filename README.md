# Document Intelligence

Document Intelligence is a proprietary, multi-tenant Cloud-Native Hybrid RAG SaaS platform for indexing PDF, DOCX, TXT, and scanned image documents and serving grounded answers with verified page citations. The system separates a synchronous query plane (Next.js 16 on Vercel, FastAPI on Render, Upstash Redis, Supabase PostgreSQL) from a memory-bounded asynchronous ingestion plane (Azure Container Apps, Supabase S3 Storage, Supabase PostgreSQL).

---

## System Architecture

```mermaid
flowchart LR
    subgraph QueryPlane["Synchronous Query Plane"]
        UI["Next.js 16 (Vercel)"] -->|"HTTPS / SSE"| API["FastAPI API (Render)"]
        API -->|"Cache & Rate Limit (Failover)"| Redis["Upstash Redis (Primary -> Fallback)"]
        API -->|"app.tenant_id RLS + HNSW & GIN"| PG[("Supabase PostgreSQL")]
        API -->|"Rerank & Grounded Generation"| AI["Cloud Embedding / Reranker / LLM"]
    end

    subgraph IngestionPlane["Asynchronous Ingestion Plane"]
        API -->|"Store Raw Asset"| S3[("Supabase S3 Storage")]
        API -->|"POST /ingest (X-Worker-Secret)"| Worker["Worker Service (Azure Container Apps, 1 GiB)"]
        Worker -->|"Stream & Parse / OCR / Vision"| S3
        Worker -->|"Embed & Upsert Chunks"| PG
    end
```

---

## Core Engineering Capabilities

- **Multi-Tenant Isolation:** Transaction-scoped `app.tenant_id` injection via PostgreSQL `set_config(..., true)` enforces Row-Level Security (RLS) across tenant tables, paired with tenant-prefixed S3 object paths.
- **Single-Round-Trip Hybrid Retrieval:** Combines `pgvector` HNSW dense similarity and PostgreSQL `tsvector` GIN lexical search using Reciprocal Rank Fusion (`k = 60`), followed by cross-encoder reranking and deterministic grounding verification against a `0.25` confidence threshold.
- **Bounded-Memory Ingestion:** Executes sequential single-concurrency document processing (`1 GiB` RAM ceiling) via authenticated HTTP push (`POST /ingest`), PyMuPDF streaming, OCR/Vision fallback, SHA-256 chunk deduplication, and PostgreSQL startup recovery.
- **Resilient Caching & Rate Limiting:** Uses sliding-window rate limits and tag-invalidated query caching on Upstash Redis with automatic primary-to-fallback failover (`REDIS_URL` to `REDIS_URL_2`).

---

## Documentation Index

| Document | Scope |
| :--- | :--- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | End-to-end ingestion/SSE query data flows, HNSW + GIN hybrid search, RRF scoring, reranking, and grounding verification. |
| [docs/SECURITY_AND_TENANCY.md](docs/SECURITY_AND_TENANCY.md) | Transaction-scoped `app.tenant_id` injection, PostgreSQL RLS policies, worker authentication, and S3 tenant prefix isolation. |
| [docs/INGESTION_AND_OPS.md](docs/INGESTION_AND_OPS.md) | `1 GiB` memory-bounding strategies, OCR/Vision fallback triggers, SHA-256 chunk reuse, rate limiting, and Redis failover. |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Multi-cloud service topology (Vercel, Render, Azure Container Apps, Supabase, Upstash) and environment variable reference. |

---

## Copyright & Proprietary License

Copyright (c) 2026 Dilip Sahu. **All Rights Reserved.**

This repository and all contained source code, configurations, and documentation are proprietary and confidential. Unauthorized copying, modification, distribution, or commercial use is strictly prohibited without prior written permission from the copyright holder. Refer to [LICENSE](LICENSE) for full terms.
