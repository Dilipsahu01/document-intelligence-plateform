# Security and Multi-Tenancy

Document Intelligence isolates tenant workloads across PostgreSQL, S3-compatible storage, and internal worker endpoints.

---

## 1. PostgreSQL Row-Level Security (RLS) & `after_begin` Hooks

Every tenant-scoped table (`tenants`, `documents`, `document_versions`, `chunks`, `ingestion_jobs`, `conversations`, `messages`, `message_feedback`) enforces RLS policies bound to `current_setting('app.tenant_id', true)::uuid`.

- **Transaction-Local Injection:** `set_tenant_rls` and `set_bypass_rls` in `backend/app/db/session.py` execute `SELECT set_config('app.tenant_id', :tid, true)` and persist the context on `session.info`.
- **Automatic Multi-Commit Re-Injection:** Because `is_local = true` clears PostgreSQL `set_config` values on `COMMIT` or `ROLLBACK`, `_reapply_rls_on_begin` (`@event.listens_for(Session, "after_begin")`) automatically re-executes `set_config` whenever a new transaction begins on an active `AsyncSession`.
- **PgBouncer Compatibility:** `create_engine_and_sessionmaker` conditionally sets `connect_args={"statement_cache_size": 0}` when `:6543` or `pgbouncer` is detected in `DATABASE_URL`, preventing prepared-statement collisions in transaction-pooling mode.

---

## 2. Storage, Worker Auth & Secret Redaction

| Boundary | Enforcement Control |
| :--- | :--- |
| **S3 Prefix Isolation** | Objects are stored under `{tenant_id}/{document_id}/v{version}/{filename}` keys; storage keys are never exposed to unauthenticated clients. |
| **Worker Authentication** | `POST /ingest` validates `X-Worker-Secret` using constant-time `hmac.compare_digest`, rejecting invalid requests with `401 Unauthorized`. |
| **Error Sanitization** | `_sanitize_error` in `backend/app/worker.py` strips `?key=`, `?api_key=`, `?token=`, `?secret=`, `?password=`, and `?auth=` query parameters before logging or saving `ingestion_jobs.error_message`. |
