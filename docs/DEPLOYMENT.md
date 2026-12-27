# Deployment and Configuration

Document Intelligence operates across five managed cloud services coordinated via GitHub Actions CI/CD.

---

## 1. Service Topology

| Component | Host / Provider | Region | Runtime / Role |
| :--- | :--- | :--- | :--- |
| **Frontend** | Vercel | Global Edge | Next.js 16 workspace and SSE chat interface. |
| **Backend API** | Render | Managed Web Service | FastAPI application serving REST + SSE endpoints. |
| **Ingestion Worker** | Azure Container Apps | `koreacentral` | `ghcr.io/dilipsahu01/docintel-worker` (`0.5 vCPU`, `1.0 GiB` RAM, port `8001`, `1–2` replicas). |
| **Database & Storage** | Supabase | `ap-southeast-1` | PostgreSQL 16 (`pgvector` + `tsvector` + RLS) and S3-compatible object storage. |
| **Cache & Rate Limiter** | Upstash Redis | Managed TLS | Primary (`REDIS_URL`) and automatic failover (`REDIS_URL_2`). |

### CI/CD Pipeline

1. Pull requests and pushes to `main` execute backend `pytest` (against `pgvector`, `redis`, and `minio` service containers), frontend `tsc --noEmit` + `next build`, and CodeQL analysis.
2. Merges to `main` trigger deploy hooks for Vercel and Render, build `backend/Dockerfile.worker` to `ghcr.io`, and update the Azure Container Apps revision using `az containerapp update` tagged with `${{ github.sha }}`.

---

## 2. Environment Variable Reference

### Infrastructure & Storage

| Variable | Description |
| :--- | :--- |
| `DATABASE_URL` | Async PostgreSQL connection string (`postgresql+asyncpg://...`). |
| `REDIS_URL` | Primary Upstash Redis TLS DSN (`rediss://...`). |
| `REDIS_URL_2` | Secondary Upstash Redis TLS DSN used for automatic failover. |
| `S3_ENDPOINT_URL` | S3-compatible object storage endpoint URL. |
| `S3_ACCESS_KEY_ID` | S3 access key identifier. |
| `S3_SECRET_ACCESS_KEY` | S3 secret access key. |
| `S3_BUCKET_NAME` | Target object storage bucket name. |
| `S3_REGION` | Storage bucket region identifier. |

### AI Providers (LLM, Embeddings, Reranker)

| Variable | Description |
| :--- | :--- |
| `LLM_PROVIDER` | Primary LLM provider (`gemini`, `groq`, or `anthropic`). |
| `GEMINI_API_KEY` | Google Gemini API key (used for generation and Vision fallback). |
| `GROQ_API_KEY` | Groq API key (optional fallback/selectable model). |
| `ANTHROPIC_API_KEY` | Anthropic Claude API key (optional selectable model). |
| `LLM_MODEL` | Primary generation model identifier. |
| `LLM_FAST_MODEL` | Low-latency model identifier for lightweight tasks. |
| `LLM_VISION_MODEL` | Multimodal vision model identifier for scanned pages/images. |
| `ENABLE_VISION_FALLBACK` | Enables (`true`) or disables (`false`) Vision OCR fallback. |
| `EMBEDDING_PROVIDER` | Cloud embedding provider identifier (e.g., `jina`). |
| `EMBEDDING_API_KEY` | API key for the configured embedding provider. |
| `EMBEDDING_MODEL` | Embedding model identifier (e.g., `jina-embeddings-v3`). |
| `EMBEDDING_DIMENSIONS` | Vector dimensionality matching `pgvector` schema (`1024`). |
| `RERANK_PROVIDER` | Cloud cross-encoder reranker provider identifier. |
| `RERANK_API_KEY` | API key for the reranker provider. |
| `RERANK_MODEL` | Reranker model identifier. |
| `RERANK_CONFIDENCE_THRESHOLD` | Minimum rerank score required before abstention (`0.25`). |

### Application, Worker & Security

| Variable | Description |
| :--- | :--- |
| `ENVIRONMENT` | Runtime environment flag (`development` or `production`). |
| `CORS_ORIGINS` | Comma-separated allowed frontend origins. |
| `WORKER_URL` | Base HTTPS URL of the Azure Container Apps ingestion worker. |
| `WORKER_SECRET` | Shared secret token sent in `X-Worker-Secret` for `POST /ingest`. |
| `PORT` | HTTP listening port for the worker container (`8001`). |
| `LOW_MEMORY_MODE` | Enables `150 DPI` rendering and reduced subprocess overhead (`true`). |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | Per-tenant sliding-window request limit (`30`). |
| `IP_CHAT_RATE_LIMIT_PER_MINUTE` | Per-IP chat request limit (`15`). |
| `IP_UPLOAD_RATE_LIMIT_PER_HOUR` | Per-IP document upload limit (`5`). |
| `MAX_UPLOAD_SIZE_MB` | Maximum permitted upload file size in megabytes. |
| `MAX_OUTPUT_TOKENS` | Maximum generated token limit per response (`1024`). |
| `ACCESS_CODES` | Optional comma-separated workspace access codes. |
