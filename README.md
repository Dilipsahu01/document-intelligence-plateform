# Document Intelligence Platform

A cloud-native, multi-tenant Retrieval-Augmented Generation (RAG) platform for multi-format document ingestion (`PDF`, `DOCX`, `TXT`, `PNG`), hybrid retrieval (`pgvector` + `tsvector`), cloud cross-encoder reranking, deterministic number-grounding verification, and Server-Sent Events (SSE) streaming chat with verified citations.

---

## Architecture

```mermaid
flowchart LR
    UI["Next.js 16 + Tailwind CSS (Vercel)"] -->|Upload / SSE Stream| API["FastAPI API (Render)"]
    API -->|Enqueue Job| Redis["Upstash Redis (TLS: Queue, Cache, Rate Limit)"]
    API -->|Raw File| S3["Supabase Storage (S3 Path-Style)"]
    Redis -->|Dequeue| Worker["ARQ Worker + Tesseract 5 OCR (Render)"]
    Worker -->|Download & Parse| S3
    Worker -->|Embed Chunks| Jina["Jina AI (Embeddings v3 & Reranker v2)"]
    Worker -->|Store Vectors & FTS| PG["Supabase PostgreSQL (pgvector + tsvector)"]
    API -->|Hybrid RRF + Rerank| PG
    API -->|Rerank| Jina
    API -->|Stream Grounded Answer| Groq["Groq Cloud LLM"]
```

---

## Technical Stack

* **Frontend:** Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4
* **Backend API:** FastAPI, SQLAlchemy Async (`asyncpg`), Alembic, `uv`
* **Worker & Ingestion:** ARQ (Redis async worker), PyMuPDF (`find_tables()` and layout block extraction), `python-docx`, `python-magic` (magic-byte sniffing), `pytesseract` (Tesseract 5 OCR with 2x bicubic upscaling and autocontrast)
* **Database & Vectors:** PostgreSQL with `pgvector` (HNSW cosine index) and `tsvector` (GIN full-text index)
* **Cache, Rate Limiting & Storage:** Upstash Redis (TLS, tag-invalidated query cache and sliding-window rate limiter), Supabase Storage (S3-compatible path-style endpoint)
* **Cloud AI Providers:** Abstract provider interfaces (`LLMProvider`, `EmbeddingProvider`, `RerankProvider`) supporting Groq (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`), Gemini, Jina AI (`jina-embeddings-v3`, `jina-reranker-v2-base-multilingual`), and Cohere via environment configuration

---

## Runtime Accuracy Guardrails & Lifecycle Management

1. **Tiered Ingestion, Versioning & Deduplication:**
   * Magic-byte validation (`python-magic`), per-tenant SHA-256 deduplication, atomic `v1 -> v2` `active_version_id` pointer switching, and chunk-hash embedding reuse across document versions.
   * Structured PDF and Markdown table extraction (`block_type="table"`) with header-preserving row splitting.
   * Hard-deletion saga (`DELETE /api/documents/{id}`) with immediate query-time tombstones, Redis tag invalidation, S3 object deletion, and residual chunk verification.
2. **Retrieval Confidence Gate & Multi-Query Retry:**
   * Evaluates the top reranker score against `RERANK_CONFIDENCE_THRESHOLD` (`0.25` default); triggers a two-query expansion via `LLM_FAST_MODEL` when below threshold, or emits a `low_confidence_abstention` SSE event if evidence remains weak.
3. **Deterministic Number & Entity Grounding Verifier:**
   * Extracts currencies, percentages, dates, and uppercase identifiers from generated responses and verifies verbatim presence in cited `[chunk_N]` passages (`grounding_verified`, `ungrounded_tokens`, `verified_numbers_count`).
4. **Prompt-Injection Defense & Feedback Cache-Busting:**
   * Wraps retrieved passages in `<untrusted_context>` delimiters, sanitizes external markdown links and images, and exposes `POST /api/chat/feedback` to purge downvoted queries from Redis cache while logging traces for `eval/export_failures.py`.

---

## Benchmark & Load Evaluation

### 42-Question Stratified Industry Evaluation

A **42-question stratified evaluation** was executed across three industry benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR with Gemini Vision fallback)—against the live cloud stack (Supabase PostgreSQL `pgvector` + `tsvector`, Upstash Redis, Jina Embeddings v3, Jina Reranker v2, and Gemini 2.5 Flash).

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 12 | `1.000` | `1.000` | `1.000` | **`1.000`** | `41.7%` | `41.7%` | `75.0%` | `3602 ms` | `4213 ms` | `5153 ms` |
| **TAT-QA** | 15 | `1.000` | `1.000` | `1.000` | `0.950` | **`73.3%`** | **`73.3%`** | `66.7%` | `4468 ms` | `6379 ms` | `6860 ms` |
| **DocVQA** | 15 | `0.800` | `0.756` | `0.800` | **`0.800`** | `46.7%` | `46.7%` | **`100.0%`** | `5041 ms` | `6782 ms` | `10409 ms` |
| **Overall** | 42 | `0.929` | `0.913` | `0.929` | **`0.911`** | **`54.8%`** | **`54.8%`** | **`81.0%`** | **`4217 ms`** | **`6337 ms`** | **`6782 ms`** |

### 42-Question Golden Regression Suite (`eval/run_eval.py --cloud`)

| Mode | Recall@5 | MRR | NDCG@5 | Abstention Accuracy |
| :--- | :---: | :---: | :---: | :---: |
| Dense-Only (`pgvector`) | `1.000` | `0.926` | `0.945` | `1.000` |
| **Hybrid (`pgvector` + `tsvector` RRF) + Jina Reranker** | **`1.000`** | **`1.000`** | **`1.000`** | **`1.000`** |

### Locust Mixed-Workload Load Test (`loadtest/locustfile.py`)

* `GET /health`: `1 ms` median
* `POST /api/chat/stream`: `960 ms` median / `2700 ms` p95
* `POST /api/documents/upload`: `2600 ms` median / `2700 ms` p95

---

## Local Development & Deployment

### Local Setup (`uv` + Docker Compose)

```bash
cp .env.example backend/.env
docker compose up --build -d postgres redis minio

cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
uv run arq app.worker.WorkerSettings
```

```bash
cd frontend
npm ci
npm run build
npm run start
```

### Verification & Evaluation

```bash
cd backend
uv run pytest -v
uv run python ../eval/run_eval.py --cloud
uv run python ../eval/run_industry_benchmarks.py --cleanup
```

### Cloud Deployment (Render + Vercel)

* **Backend API & Worker:** Defined in [render.yaml](render.yaml) as two Docker Web Services (`docintel-api` and `docintel-worker` with `/health` probes).
* **Frontend:** Deploy `frontend/` to Vercel with `NEXT_PUBLIC_API_URL` configured to the deployed `docintel-api` URL.
