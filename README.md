# Document Intelligence Platform (`v2.3.1`)

A cloud-native, multi-tenant **Hybrid RAG** platform for ingesting `PDF`, `DOCX`, `TXT`, and scanned images (`PNG`/`JPG`/`WEBP`)—delivering verifiable answers with hybrid vector + full-text search, cross-encoder reranking, deterministic number grounding, and clickable page citations.

> **Deep-Dive Documentation (GitHub Wiki):**
> [Wiki Home](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki) ·
> [Architecture](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/Architecture) ·
> [Ingestion & OCR (`512 MB` RAM)](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/Ingestion-and-OCR) ·
> [RAG & Guardrails](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/RAG-and-Guardrails) ·
> [CI/CD & Security](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/CICD-and-Security) ·
> [Roadmap](https://github.com/Dilipsahu01/document-intelligence-plateform/issues)

---

## Tech Stack

| Layer | Technologies | Role |
| :--- | :--- | :--- |
| **Frontend** | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4 | SSE streaming chat, inline `[1]` citation drawers, lazy-paginated history (`limit=10`), drag-and-drop upload |
| **Backend API** | FastAPI, SQLAlchemy Async (`asyncpg`), Alembic, `uv`, `httpx` pool | Multi-tenant REST/SSE endpoints, single-turn fast-path, query rewriting, deterministic grounding |
| **Async Worker & OCR** | ARQ, PyMuPDF (`low_memory_mode`, `store_shrink`), `python-docx`, Tesseract 5 | `512 MB` RAM ingestion, magic-byte + `SHA-256` dedup, 2-signal PDF scan/OCR gate, Vision fallback |
| **Database & Search** | Supabase PostgreSQL, `pgvector` (`1024`-dim HNSW), `tsvector` (GIN), RRF | Tenant- & version-scoped hybrid search, atomic `v1 -> v2` pointer switches, chunk-hash reuse |
| **Cache, Queue & Storage** | Upstash Redis (TLS), Supabase Storage (S3 path-style `boto3`, bucket `ink`) | ARQ job queue, tag-invalidated query cache, sliding-window rate limits, private raw-file storage |
| **AI & Reranking** | Gemini (`2.5-flash`, `flash-lite`), Jina (`embeddings-v3`, `reranker-v2`), Groq / Claude | Provider-agnostic `LLMProvider`, `EmbeddingProvider`, and `RerankProvider` interfaces |
| **Testing & Load** | Pytest (`20` CI tests), Custom Eval Harness, Locust | Schema/unit regression checks, FinanceBench / TAT-QA / DocVQA benchmarks, p95 latency profiling |

---

## Core Engineering Highlights

- **Memory-Bounded Ingestion (`512 MB` RAM):** Runs PyMuPDF in `low_memory_mode` with per-page `store_shrink(100)`, routes standalone images and `>70%` full-page scans or OCR-corrupted pages directly to **Gemini Vision**, and cleans cleanable digital text deterministically ([Ingestion & OCR Wiki](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/Ingestion-and-OCR)).
- **Hybrid Retrieval & Zero-Hallucination Guardrails:** Fuses `pgvector` HNSW + `tsvector` GIN via RRF, reranks with Jina Reranker (`0.25` confidence gate + 2-query retry), isolates context in `<untrusted_context>`, and verifies numeric claims in `grounding_verifier.py` ([RAG & Guardrails Wiki](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/RAG-and-Guardrails)).
- **Multi-Tenant Lifecycle & Hard-Deletion Saga:** Enforces `tenant_id` + `active_version_id` isolation, atomic `v1 -> v2` switches with chunk-hash embedding reuse, and full Postgres + S3 + Redis tag eviction on delete ([Architecture Wiki](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/Architecture)).

---

## Automation, CI/CD & Security

Every push and pull request is governed by automated checks before production deployment ([CI/CD & Security Wiki](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/CICD-and-Security)):

- **CI-Gated Production Deployments (`.github/workflows/ci.yml`):** Auto-deploy on push is disabled on Vercel (`frontend/vercel.json`) and Render. Only after `backend` (`pytest`), `frontend` (`tsc` + `next build`), and `CodeQL` pass on `main` does the `deploy` job trigger `VERCEL_DEPLOY_HOOK`, `RENDER_API_DEPLOY_HOOK`, and `RENDER_WORKER_DEPLOY_HOOK`.
- **Static Analysis & Supply-Chain Security:** **CodeQL** (Python + JS/TS) runs on PRs and pushes; **Dependabot** (`.github/dependabot.yml`) opens grouped dependency updates; **Secret Scanning & Push Protection** block leaked keys.
- **Release & Keep-Alive Automation:** `.github/workflows/release.yml` publishes GitHub Releases on `v*` tags, and `.github/workflows/keepalive.yml` pings Supabase every 3 days to prevent free-tier pausing.
- **Runtime Protection:** Invite-only `ACCESS_CODES` (`X-Access-Code` / `?code=`) and Upstash Redis sliding-window rate limits (`30/min` per tenant, `15/min` per IP for chat; `5/hr` per IP for uploads).

---

## Benchmarks & Load Metrics

### 42-Question Stratified Industry Evaluation

Evaluated (evidence-level Recall@5 & MRR) against the live cloud stack across **FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables + prose), and **DocVQA** (scanned PNGs):

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 12 | `1.000` | `0.817` | `0.900` | `0.703` | `41.7%` | `66.7%` | `75.0%` | `5099 ms` | `14685 ms` |
| **TAT-QA** | 15 | `0.933` | `0.933` | `0.933` | `0.850` | **`73.3%`** | **`86.7%`** | **`86.7%`** | `5168 ms` | `24395 ms` |
| **DocVQA** | 15 | `0.733` | `0.733` | **`0.867`** | **`0.867`** | `60.0%` | `66.7%` | **`86.7%`** | `5246 ms` | `11167 ms` |
| **Overall** | 42 | `0.875` | `0.829` | **`0.900`** | `0.820` | **`59.5%`** | **`73.8%`** | **`83.3%`** | `5164 ms` | `14674 ms` |

### Mixed-Workload Load Test (`loadtest/locustfile.py`)

- `GET /health`: `1 ms` median
- `POST /api/chat/stream`: `960 ms` median / `2700 ms` p95
- `POST /api/documents/upload`: `2600 ms` median / `2700 ms` p95

---

## Quick Start

```bash
cp .env.example backend/.env
docker compose up --build -d postgres redis minio

cd backend && uv sync && uv run alembic upgrade head
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
uv run arq app.worker.WorkerSettings
```

```bash
cd frontend && npm ci && npm run build && npm run start
```

---

## Author

**Dilip Sahu**
- **Email:** [dilipsahuop@gmail.com](mailto:dilipsahuop@gmail.com)
- **Portfolio:** [dilipsahu01.github.io](https://dilipsahu01.github.io/)
- **Resume:** [Dilip_Sahu_Resume.pdf](https://dilipsahu01.github.io/Dilip_Sahu_Resume.pdf)
- **GitHub:** [github.com/Dilipsahu01](https://github.com/Dilipsahu01/)
- **LinkedIn:** [linkedin.com/in/dilip-sahu-7b8789324](https://www.linkedin.com/in/dilip-sahu-7b8789324/)
- **LeetCode:** [leetcode.com/u/dilip_sahu01](https://leetcode.com/u/dilip_sahu01/)
