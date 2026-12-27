# System Architecture

Document Intelligence separates real-time Server-Sent Events (SSE) query execution from memory-bounded asynchronous document ingestion.

---

## 1. Synchronous SSE Query Pipeline

```mermaid
sequenceDiagram
    participant Client as Next.js 16 (Vercel)
    participant API as FastAPI API (Render)
    participant Redis as Upstash Redis
    participant DB as Supabase PostgreSQL
    participant AI as Jina Reranker & LLM

    Client->>API: POST /api/chat
    API-->>Client: Immediate SSE keepalive (": ping\n\n")
    API->>Redis: Atomic _SLIDING_WINDOW_LUA check & cache lookup
    API->>DB: Single-round-trip HNSW + GIN hybrid search (RRF k=60)
    API->>AI: Jina cross-encoder rerank (fallback to RRF order)
    API->>API: Threshold gate (0.25) & deterministic grounding check
    API->>AI: Stream grounded response
    API-->>Client: SSE tokens + verified page citations
```

- **Immediate TTFB Flushing:** `event_generator` in `backend/app/api/chat.py` yields `": ping\n\n"` with `"X-Accel-Buffering": "no"` before query rewriting, embedding, or reranking executes, preventing edge-proxy idle timeouts. It also polls `request.is_disconnected()` to abort in-flight generation if the client disconnects.
- **Hybrid Search & Reranking:** `backend/app/services/retrieval.py` executes dense (`pgvector` HNSW) and lexical (`tsvector` GIN) branches in one database round-trip, deduplicates via RRF (`1.0 / (60 + rank)`), and rescores top candidates via the Jina cross-encoder.
- **Deterministic Guardrails:** `backend/app/services/rag/guardrails.py` checks confidence against `RERANK_CONFIDENCE_THRESHOLD` (`0.25`) and validates numeric spans, identifiers, and `[chunk_N]` citations against retrieved source chunks.

---

## 2. Asynchronous Ingestion Pipeline

```mermaid
sequenceDiagram
    participant API as FastAPI API (Render)
    participant S3 as Supabase S3
    participant DB as Supabase PostgreSQL
    participant Worker as Azure Worker (1 GiB)

    API->>S3: Store raw file under {tenant_id}/{doc_id}/v{n}/
    API->>DB: Commit document, version, and queued job
    API->>Worker: Non-blocking POST /ingest (5.0s timeout, X-Worker-Secret)
    Worker->>DB: Atomic claim (status -> processing)
    Worker->>S3: Download source asset
    Worker->>Worker: Sequential parse (PyMuPDF / OCR / Vision) & chunking
    Worker->>DB: pg_advisory_xact_lock + upsert chunks & embeddings
```

- **Non-Blocking Push & Recovery:** `POST /api/documents/upload` commits the `queued` job before firing `_push_job_to_worker` (`5.0s` timeout). Missed pushes or worker restarts are recovered automatically by `_recover_queued_jobs` and `_periodic_recovery_loop`.
