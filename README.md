# Document Intelligence Platform (`v2.3.1`)

A cloud-native, multi-tenant **Hybrid RAG** platform for ingesting PDFs, Word documents, plain text, and scanned images—delivering verifiable answers with hybrid vector + full-text search, cross-encoder reranking, deterministic number grounding, and clickable page citations.

> **Documentation:**
> [Technical Reference](TECHNICAL_REFERENCE.md) ·
> [Wiki Home](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki) ·
> [Architecture](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/Architecture) ·
> [Ingestion & OCR](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/Ingestion-and-OCR) ·
> [RAG & Guardrails](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/RAG-and-Guardrails) ·
> [CI/CD & Security](https://github.com/Dilipsahu01/document-intelligence-plateform/wiki/CICD-and-Security)

---

## Tech Stack

| Layer | Technologies | Role |
| :--- | :--- | :--- |
| **Frontend** | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4 | Streaming chat UI, inline citation drawers, paginated history, drag-and-drop upload |
| **Backend API** | FastAPI, SQLAlchemy Async, Alembic, HTTP connection pooling | Multi-tenant REST and SSE endpoints, query rewriting, deterministic grounding checks |
| **Async Workers & OCR** | FastAPI Worker, PyMuPDF, Tesseract 5, Cloud Vision fallback | Direct HTTP push ingestion, container-aware memory guard, duplicate detection, table parsing, OCR |
| **Database & Search** | PostgreSQL (`pgvector` HNSW, `tsvector` GIN), Row-Level Security | Tenant-isolated hybrid search, Reciprocal Rank Fusion, atomic version switching, job recovery |
| **Cache & Storage** | Redis, S3-compatible Object Storage | Query caching, sliding-window rate limiting, raw file storage |
| **AI & Reranking** | Google Gemini, Jina AI, Groq, Anthropic Claude, Cohere | Config-driven switching across LLM, embedding, and reranking providers |
| **Testing & Benchmarking** | Pytest, Custom Evaluation Harness, Locust | Automated regression suite, stratified industry benchmarks, load profiling |

---

## Core Engineering Highlights

- **Resilient, Memory-Bounded Ingestion:**
  - Dispatches ingestion via authenticated direct HTTP push from the API to the worker (`0` idle Redis polling) with automatic Postgres startup recovery for queued or interrupted jobs.
  - Enforces dynamic container memory budgeting (reserving 20% headroom) to prevent out-of-memory worker crashes on large PDFs.
  - Combines native table extraction with automatic Vision OCR fallback and retries transient failures with in-process exponential backoff.
- **Hybrid Retrieval & Grounding Guardrails:**
  - Fuses dense vector similarity and full-text search in a single database round-trip using Reciprocal Rank Fusion, followed by cross-encoder reranking.
  - Triggers multi-query expansion on medium-confidence retrievals and abstains automatically when evidence falls below the confidence gate.
  - Isolates retrieved context against prompt injection and deterministically verifies numeric claims, percentages, dates, and codes against cited sources.
- **Multi-Tenant Security & Lifecycle:**
  - Enforces database-level tenant isolation using PostgreSQL Row-Level Security across all tenant-scoped tables.
  - Supports zero-downtime document versioning with content-hash embedding reuse and full cross-store cleanup on deletion.

---

## Automation, CI/CD & Security

### Continuous Integration (CI)
- **Backend Regression Suite:** Executes 21 automated Pytest integration and unit checks covering schema integrity, ingestion, hybrid retrieval, Row-Level Security isolation, streaming chat, guardrails, and evaluation metrics.
- **Frontend Verification:** Runs strict TypeScript type checking and a full Next.js production build on every push and pull request.
- **Static Code Analysis:** Runs CodeQL security scanning across Python and TypeScript/JavaScript codebases.

### Continuous Deployment (CD)
- **CI-Gated Releases:** Automatic deployments on direct git pushes are disabled across hosting providers.
- **Hook-Triggered Production Deployments:** Production builds for the frontend, API server, and background workers are triggered via deployment hooks only after all CI and security checks pass on the main branch.
- **Release & Keep-Alive Automation:** Automatically publishes versioned GitHub Releases on release tags and maintains scheduled database health checks.

### Security & Runtime Controls
- **Access & Rate Limiting:** Protects endpoints with invite-only access codes and Redis sliding-window rate limits per tenant and client IP.
- **Supply-Chain Hygiene:** Enforces automated dependency updates via Dependabot alongside repository secret scanning and push protection.

---

## Benchmarks & Load Metrics

### 72-Question Stratified Industry Evaluation

Evaluated across **FinanceBench** (SEC 10-K/10-Q filings, 726 pages), **TAT-QA** (hybrid financial tables and prose), and **DocVQA** (scanned document images) using Gemini 2.5 Flash, Jina Embeddings v3, and Jina Reranker v3.5:

> **Benchmark Context:** This suite is an adversarial stress evaluation across 72–99 page multi-column SEC 10-Ks, complex financial tables, and noisy scanned images. Even under high document density, hybrid retrieval achieved **`95.5%` Recall@5 (`0.955`)** on FinanceBench; remaining end-to-end misses stem from financial domain ambiguity (e.g., top-line revenue vs. segment growth) rather than standard document extraction.

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 24 | `0.682` | `0.492` | **`0.955`** | **`0.742`** | `33.3%` | `70.8%` | `62.5%` | `5246 ms` | `17796 ms` |
| **TAT-QA** | 24 | `0.792` | `0.771` | **`0.875`** | **`0.826`** | **`66.7%`** | **`79.2%`** | `66.7%` | `4389 ms` | `6990 ms` |
| **DocVQA** | 24 | `0.708` | `0.654` | **`0.792`** | **`0.792`** | **`70.8%`** | `70.8%` | **`83.3%`** | `4559 ms` | `11699 ms` |
| **Overall** | 72 | `0.729` | `0.643` | **`0.871`** | **`0.788`** | **`56.9%`** | **`73.6%`** | **`70.8%`** | `4886 ms` | `13979 ms` |

### Mixed-Workload Load Test
- Health check endpoint: `1 ms` median
- Streaming chat endpoint: `960 ms` median / `2700 ms` p95
- Document upload endpoint: `2600 ms` median / `2700 ms` p95

---

## Quick Start

```bash
cp .env.example backend/.env
docker compose up -d --build --scale worker=4
docker compose exec api /app/.venv/bin/alembic upgrade head
```

```bash
cd frontend && npm ci && npm run dev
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
