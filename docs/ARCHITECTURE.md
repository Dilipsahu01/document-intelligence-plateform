# System Architecture

Document Intelligence decouples interactive retrieval and streaming response generation from CPU- and memory-intensive document ingestion.

---

## 1. End-to-End Data Flows

### Asynchronous Ingestion Plane

```mermaid
sequenceDiagram
    participant Client as Next.js Client (Vercel)
    participant API as FastAPI API (Render)
    participant S3 as Supabase S3
    participant DB as Supabase PostgreSQL
    participant Worker as Ingestion Worker (Azure)

    Client->>API: POST /api/documents/upload
    API->>S3: Put object under {tenant_id}/{doc_id}/v{n}/
    API->>DB: Insert document, version, and queued job
    API-->>Client: 202 Accepted (queued)
    API->>Worker: POST /ingest (X-Worker-Secret, document_id)
    Worker->>DB: Atomic claim (status -> processing)
    Worker->>S3: Download source asset
    Worker->>Worker: PyMuPDF parse / OCR / Vision fallback + chunking
    Worker->>DB: Upsert chunks + embeddings, mark indexed
```

- **Upload Durability:** The API persists the raw file to S3 and commits metadata to PostgreSQL (`status = 'queued'`) before issuing a non-blocking HTTP push (`POST /ingest`) to the Azure Container Apps worker.
- **Startup Recovery:** On boot, the worker resets orphaned `processing` jobs older than 15 minutes back to `queued` and enqueues all `queued` jobs once into its in-memory `asyncio.Queue`.

### Synchronous SSE Query Plane

```mermaid
sequenceDiagram
    participant Client as Next.js Client (Vercel)
    participant API as FastAPI API (Render)
    participant Redis as Upstash Redis
    participant DB as Supabase PostgreSQL
    participant AI as Cloud Reranker & LLM

    Client->>API: POST /api/chat (SSE stream)
    API->>Redis: Sliding-window rate limit & query cache lookup
    API->>DB: Single-round-trip HNSW + GIN hybrid search (RRF)
    API->>AI: Cross-encoder rerank candidate chunks
    API->>API: Confidence threshold & grounding verification
    API->>AI: Stream grounded answer with page citations
    API-->>Client: Server-Sent Events (tokens + citations)
```

---

## 2. Retrieval & Grounding Mechanics

| Stage | Mechanism | Parameters / Behavior |
| :--- | :--- | :--- |
| **Dense Retrieval** | `pgvector` HNSW index | Cosine similarity over 1024-dimensional embeddings on active, non-deleted document versions. |
| **Lexical Retrieval** | PostgreSQL `tsvector` GIN index | Exact keyword, identifier, and numeric token matching executed within the same database round-trip. |
| **Rank Fusion** | Reciprocal Rank Fusion (RRF) | Deduplicates dense and lexical candidates using `score = 1.0 / (60 + rank)` (`rrf_k = 60`). |
| **Reranking** | Cloud Cross-Encoder | Rescores top RRF candidates; falls back to RRF ordering if the external reranker is unavailable. |
| **Confidence Gate** | Threshold check | Evaluated against `RERANK_CONFIDENCE_THRESHOLD` (`0.25` default); low-confidence queries trigger retry/abstention. |
| **Grounding Verification** | Deterministic claim & citation check | Validates numeric spans, identifiers, and `[chunk_N]` citations against retrieved source chunks before finalizing output. |
