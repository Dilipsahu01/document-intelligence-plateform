# Security and Multi-Tenancy

Document Intelligence isolates tenant data at the database, object-storage, and worker-control boundaries.

---

## 1. Transaction-Scoped Tenant Context

Every tenant-scoped request in the FastAPI API injects the active tenant identifier at the start of the database transaction using PostgreSQL transaction-local configuration:

```sql
SELECT set_config('app.tenant_id', :tid, true);
```

- **Transaction Local (`is_local = true`):** The `app.tenant_id` setting automatically clears when the transaction commits or rolls back, preventing tenant context leakage across pooled `asyncpg` connections.
- **Worker Context Switching:** The background worker claims queued jobs via a controlled lookup, then immediately disables bypass mode and binds `set_config('app.tenant_id', :tid, true)` before reading or writing tenant-owned chunks and job records.

---

## 2. PostgreSQL Row-Level Security (RLS)

All tenant-owned tables (`tenants`, `documents`, `document_versions`, `chunks`, `ingestion_jobs`, `conversations`, `messages`, `message_feedback`) enforce RLS policies keyed on `current_setting('app.tenant_id', true)::uuid`.

| Boundary | Enforcement Mechanism |
| :--- | :--- |
| **Database Queries** | RLS restricts `SELECT`, `INSERT`, `UPDATE`, and `DELETE` operations to rows matching `app.tenant_id`. |
| **Object Storage (S3)** | Objects are partitioned under `{tenant_id}/{document_id}/v{version}/{filename}` prefixes; cross-tenant key access is never exposed to clients. |
| **Worker Ingress (`/ingest`)** | Protected by `X-Worker-Secret` verified via constant-time `hmac.compare_digest`; unauthenticated or invalid requests return `401 Unauthorized`. |
| **Error Redaction** | External HTTP error strings are sanitized via regex (`_sanitize_error`) to strip `?key=`, `?api_key=`, `?token=`, `?secret=`, `?password=`, and `?auth=` query parameters before logging or persisting `error_message`. |
