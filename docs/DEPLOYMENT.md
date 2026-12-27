# Deployment and Configuration

Document Intelligence is deployed across five managed cloud services with automated CI/CD via GitHub Actions.

---

## 1. Service Topology

| Service | Platform | Region | Configuration |
| :--- | :--- | :--- | :--- |
| **Frontend** | Vercel | Global Edge | Next.js 16 SSE workspace (`https://document-intelligence-plateform.vercel.app/`). |
| **Backend API** | Render | Managed Web Service | FastAPI REST + SSE server (`https://docintel-api-2cvb.onrender.com`). |
| **Ingestion Worker** | Azure Container Apps | `koreacentral` | `ghcr.io/dilipsahu01/docintel-worker` (`0.5 vCPU`, `1.0 GiB`, port `8001`, `1–2` replicas). |
| **Database & Storage** | Supabase | `ap-southeast-1` | PostgreSQL 16 (`pgvector` + `tsvector` + RLS) and S3-compatible storage. |
| **Cache & Rate Limiter** | Upstash Redis | Managed TLS | Primary (`REDIS_URL`) and automatic failover (`REDIS_URL_2`). |

### CI/CD Workflow (`.github/workflows/ci.yml`)

- Pull requests and pushes to `main` run backend `pytest` (with `pgvector`, `redis`, and `minio` readiness checks), frontend `tsc --noEmit` + `next build`, and CodeQL scans.
- Merges to `main` trigger Vercel and Render deploy hooks, build `backend/Dockerfile.worker` to `ghcr.io`, and run `azure/login@v2` + `az containerapp update` tagged with `${{ github.sha }}`.

---

## 2. Environment Variable Reference

### Core Infrastructure

| Variable | Purpose |
| :--- | :--- |
| `DATABASE_URL` | Async PostgreSQL DSN (`postgresql+asyncpg://...`). |
| `REDIS_URL` | Primary Upstash Redis TLS DSN (`rediss://...`). |
| `REDIS_URL_2` | Secondary Upstash Redis TLS DSN for automatic failover. |
| `S3_ENDPOINT_URL` | S3-compatible object storage endpoint. |
| `S3_ACCESS_KEY_ID` | S3 access key identifier. |
| `S3_SECRET_ACCESS_KEY` | S3 secret access key. |
| `S3_BUCKET_NAME` | Target storage bucket name. |
| `S3_REGION` | Storage bucket region. |

### AI Providers

| Variable | Purpose |
| :--- | :--- |
| `LLM_PROVIDER` | Primary LLM provider (`gemini`, `groq`, or `anthropic`). |
| `GEMINI_API_KEY` | Google Gemini API key (generation and Vision fallback). |
| `GROQ_API_KEY` | Optional Groq API key. |
| `ANTHROPIC_API_KEY` | Optional Anthropic Claude API key. |
| `LLM_MODEL` | Primary generation model identifier. |
| `LLM_FAST_MODEL` | Fast model identifier for query rewriting. |
| `LLM_VISION_MODEL` | Vision model identifier for scanned pages/images. |
| `ENABLE_VISION_FALLBACK` | Enables (`true`) or disables (`false`) Vision OCR fallback. |
| `EMBEDDING_PROVIDER` | Cloud embedding provider (`jina`). |
| `EMBEDDING_API_KEY` | Embedding provider API key. |
| `EMBEDDING_MODEL` | Embedding model identifier (`jina-embeddings-v3`). |
| `EMBEDDING_DIMENSIONS` | Vector dimension count (`1024`). |
| `RERANK_PROVIDER` | Cross-encoder reranker provider (`jina`). |
| `RERANK_API_KEY` | Reranker provider API key. |
| `RERANK_MODEL` | Reranker model identifier. |
| `RERANK_CONFIDENCE_THRESHOLD` | Minimum rerank confidence before abstention (`0.25`). |

### Application, Worker & Limits

| Variable | Purpose |
| :--- | :--- |
| `ENVIRONMENT` | Environment name (`development` or `production`). |
| `CORS_ORIGINS` | Comma-separated allowed frontend origins. |
| `WORKER_URL` | Base HTTPS URL of the Azure Container Apps worker. |
| `WORKER_SECRET` | Shared secret for `X-Worker-Secret` on `POST /ingest`. |
| `PORT` | Worker HTTP listening port (`8001`). |
| `LOW_MEMORY_MODE` | Enables `150 DPI` low-memory PDF rendering (`true`). |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | Per-tenant chat rate limit (`30`). |
| `IP_CHAT_RATE_LIMIT_PER_MINUTE` | Per-IP chat rate limit (`15`). |
| `IP_UPLOAD_RATE_LIMIT_PER_HOUR` | Per-IP upload rate limit (`5`). |
| `MAX_UPLOAD_SIZE_MB` | Maximum upload file size in megabytes. |
| `MAX_OUTPUT_TOKENS` | Maximum response tokens per LLM call (`1024`). |
| `ACCESS_CODES` | Optional comma-separated workspace access codes. |
