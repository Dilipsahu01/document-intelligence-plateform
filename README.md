# Document Intelligence Platform (`v2.1.1`)

A cloud-native, multi-tenant **Retrieval-Augmented Generation (RAG)** platform engineered for accurate, verifiable document QA across `PDF`, `DOCX`, `TXT`, and scanned images (`PNG`/`JPG`/`WEBP`). Built with **FastAPI**, **PostgreSQL (`pgvector` HNSW + `tsvector` GIN)**, **Upstash Redis**, **Supabase Storage (S3)**, **Jina AI**, **Gemini 2.5 Flash / Groq / Claude**, and **Next.js 16**.

---

## Why This Architecture

- **Hybrid Retrieval + Cross-Encoder Reranking:** Combines `pgvector` (HNSW cosine similarity) and `tsvector` (GIN full-text search) via **Reciprocal Rank Fusion (RRF)**, then reranks candidates with `jina-reranker-v2-base-multilingual`.
- **Tiered OCR & Noise-Gated Vision:** Parses native text & Markdown tables via **PyMuPDF**, renders sparse scans at **300 DPI** for **Tesseract 5 OCR**, crops large embedded diagrams, and triggers **Gemini 2.5 Flash Vision** per page only when OCR confidence is low or text is corrupted.
- **Zero-Hallucination Guardrails:** Enforces a reranker confidence gate (`0.25`), **deterministic number/entity grounding verification**, `<untrusted_context>` prompt-injection isolation, scope/confidentiality guards, and **Strict Doc-Only Mode** (on by default).
- **Real-Time UX:** Streams tokens over **Server-Sent Events (SSE)** with clickable inline `[1]` `[2]` source evidence drawers, lazy-paginated chat history (`limit=10`), and thumbs-down **Redis semantic cache eviction**.

---

## System Architecture

### 1. Async Document Ingestion Pipeline (Queue & Worker)

```mermaid
flowchart LR
    UI["Next.js UI (Upload)"] -->|"1. POST /api/documents/upload"| API["FastAPI API"]
    API -->|"2. Magic-Byte + SHA-256 -> Store Raw File"| S3["Supabase Storage (S3)"]
    API -->|"3. Create Job (queued)"| PG["PostgreSQL (Metadata)"]
    API -->|"4. Enqueue job_id"| Queue["Upstash Redis (ARQ Queue)"]
    Queue -->|"5. Dequeue Job"| Worker["ARQ Worker"]
    S3 -->|"6. Download Raw File"| Worker
    Worker -->|"7. Parse + 300 DPI OCR + Noise-Gated Vision"| Worker
    Worker -->|"8. Chunk + Hash Reuse -> Embed"| JinaE["Jina Embeddings v3"]
    JinaE -->|"9. 1024-dim Vectors"| Worker
    Worker -->|"10. Store pgvector + tsvector & Mark indexed"| PG
    UI -.->|"Poll Status (queued -> parsing -> ocr -> chunking -> embedding -> indexed)"| API
```

### 2. Real-Time Grounded RAG & SSE Output Pipeline

```mermaid
flowchart LR
    UI["Next.js UI (Chat)"] -->|"1. POST /api/chat/stream"| API["FastAPI API"]
    API -->|"2. Rate Limit & Retrieval Cache"| Redis["Upstash Redis (TLS)"]
    API -->|"3. Multi-Turn Query Rewrite (if history)"| FastLLM["LLM Fast Model"]
    API -->|"4. Embed Query"| JinaE["Jina Embeddings v3"]
    API -->|"5. Hybrid Search (pgvector HNSW + tsvector GIN + RRF)"| PG["PostgreSQL"]
    PG -->|"Candidate Chunks"| API
    API -->|"6. Cross-Encoder Rerank"| JinaR["Jina Reranker v2"]
    JinaR -->|"Score < 0.25 -> Multi-Query Retry or Abstain"| API
    API -->|"7. Grounded Prompt (untrusted_context)"| LLM["Gemini 2.5 Flash / Groq / Claude"]
    LLM -->|"Stream Tokens"| API
    API -->|"8. Citation Check + Deterministic Number Verifier"| API
    API -->|"9. SSE Output (status, token, citations, grounding_verified, done)"| UI
```

---

## Technical Stack

| Layer | Technologies | Purpose |
| :--- | :--- | :--- |
| **Frontend** | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4 | SSE streaming chat, inline `[1]` citation drawers, lazy-paginated history, drag-and-drop upload |
| **Backend API** | FastAPI, SQLAlchemy Async (`asyncpg`), Alembic, `uv` | Async REST/SSE endpoints, multi-tenant isolation, query rewriting, grounding verification |
| **Async Worker & OCR** | ARQ, PyMuPDF, `python-docx`, `python-magic`, Tesseract 5 (`pytesseract`) | Magic-byte sniffing, 300 DPI OCR, embedded figure cropping, noise-gated Gemini Vision fallback |
| **Database & Search** | PostgreSQL, `pgvector` (HNSW), `tsvector` (GIN), RRF | Relational metadata, dense vector search, BM25-style keyword search, atomic `v1 -> v2` versioning |
| **Cache, Queue & Storage** | Upstash Redis (TLS), Supabase Storage (S3 path-style `boto3`) | Tag-invalidated query cache, sliding-window rate limiter, job queue, private object storage |
| **Cloud AI Providers** | Gemini (`2.5-flash`, `flash-lite`), Groq (`gpt-oss-120b`), Claude, Jina AI, Cohere | Provider-agnostic `LLMProvider`, `EmbeddingProvider`, and `RerankProvider` interfaces |
| **Evaluation & Load** | Pytest, Custom Eval Harness, Locust, GitHub Actions CI | Golden regression suite, FinanceBench / TAT-QA / DocVQA benchmarks, p95 latency profiling |

---

## Key Engineering Capabilities

1. **Multi-Tenant Lifecycle & Deduplication:**
   - Per-tenant `SHA-256` file deduplication, atomic `v1 -> v2` `active_version_id` pointer switching, and chunk-hash embedding reuse across versions.
   - Hard-deletion saga (`DELETE /api/documents/{id}`) with immediate query-time tombstones, Redis tag invalidation, S3 object deletion, and zero residual zombie chunks.
2. **Three-Tier Chat Routing:**
   - **Document Grounded:** Answers strictly from `<untrusted_context>` with `[chunk_N]` citations and deterministic number verification (`currencies`, `%`, `dates`, `IDs`).
   - **Strict Doc-Only Abstention:** Emits a `low_confidence_abstention` SSE event when reranker scores fall below `RERANK_CONFIDENCE_THRESHOLD`.
   - **Scope-Guarded Companion Mode:** When Strict Doc-Only Mode is toggled off, handles workspace/conceptual follow-ups using `<workspace_inventory>` awareness while declining unrelated off-topic requests.
3. **Feedback & Failure Loop:**
   - `POST /api/chat/feedback` logs `up`/`down` ratings and purges downvoted queries from Upstash Redis immediately; `eval/export_failures.py` exports failures into golden evaluation cases.

---

## Benchmarks & Load Metrics

### 42-Question Stratified Industry Evaluation

Evaluated against the live cloud stack (Supabase PostgreSQL `pgvector` + `tsvector`, Upstash Redis, Jina Embeddings v3, Jina Reranker v2, Gemini 2.5 Flash) across **FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables + prose), and **DocVQA** (scanned PNGs).

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 12 | `1.000` | `1.000` | `1.000` | **`1.000`** | `41.7%` | `41.7%` | `75.0%` | `3602 ms` | `5153 ms` |
| **TAT-QA** | 15 | `1.000` | `1.000` | `1.000` | `0.950` | **`73.3%`** | **`73.3%`** | `66.7%` | `4468 ms` | `6860 ms` |
| **DocVQA** | 15 | `0.800` | `0.756` | `0.800` | **`0.800`** | `46.7%` | `46.7%` | **`100.0%`** | `5041 ms` | `10409 ms` |
| **Overall** | 42 | `0.929` | `0.913` | `0.929` | **`0.911`** | **`54.8%`** | **`54.8%`** | **`81.0%`** | **`4217 ms`** | **`6782 ms`** |

### Golden Regression Suite (`eval/run_eval.py --cloud`)

| Retrieval Mode | Recall@5 | MRR | NDCG@5 | Abstention Accuracy |
| :--- | :---: | :---: | :---: | :---: |
| Dense-Only (`pgvector`) | `1.000` | `0.926` | `0.945` | `1.000` |
| **Hybrid (`pgvector` + `tsvector` RRF) + Jina Reranker** | **`1.000`** | **`1.000`** | **`1.000`** | **`1.000`** |

### Mixed-Workload Load Test (`loadtest/locustfile.py`)

- `GET /health`: `1 ms` median
- `POST /api/chat/stream`: `960 ms` median / `2700 ms` p95
- `POST /api/documents/upload`: `2600 ms` median / `2700 ms` p95

---

## Quick Start & Deployment

### Local Development (`uv` + Docker Compose)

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

### Tests & Evaluations

```bash
cd backend
uv run pytest -v
uv run python ../eval/run_eval.py --cloud
uv run python ../eval/run_industry_benchmarks.py --cleanup
```

### Cloud Deployment (Render + Vercel)

- **Backend API & Worker:** Defined in [render.yaml](render.yaml) as two Docker Web Services (`docintel-api` on `/health` and `docintel-worker` running `arq` + `/health` on port `8001`).
- **Frontend:** Deploy `frontend/` on Vercel with `NEXT_PUBLIC_API_URL` pointing to `docintel-api`.

---

## Author

**Dilip Sahu**
- **Email:** [dilipsahuop@gmail.com](mailto:dilipsahuop@gmail.com)
- **Portfolio:** [dilipsahu01.github.io](https://dilipsahu01.github.io/)
- **Resume:** [Dilip_Sahu_Resume.pdf](https://dilipsahu01.github.io/Dilip_Sahu_Resume.pdf)
- **GitHub:** [github.com/Dilipsahu01](https://github.com/Dilipsahu01/)
- **LinkedIn:** [linkedin.com/in/dilip-sahu-7b8789324](https://www.linkedin.com/in/dilip-sahu-7b8789324/)
- **LeetCode:** [leetcode.com/u/dilip_sahu01](https://leetcode.com/u/dilip_sahu01/)
