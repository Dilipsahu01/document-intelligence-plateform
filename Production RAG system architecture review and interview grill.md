# Production RAG system: architecture review and interview grill

Dec 20, 2026 · @xyz

## How to use this review

Every question separates a tutorial wrapper from a production system: the wrapper describes the happy path, while the production engineer describes what happens on failure, retry, deletion, concurrency and attack. Each question carries a “Listen for” line with the signals of a strong answer; a candidate who names a tool but not its failure mode has not run it in production.

- **Part 1** holds the interview questions, grouped into the six domains you listed. Your brief said seven, so say so if a seventh (for example data governance or model hosting) should be added.
- **Part 2** is a matrix of edge cases, each paired with the standard architectural pattern that handles it.
- **Scope:** upload, parse, OCR, index, retrieve, generate, evaluate, operate. Nothing here involves web scraping or browser automation.
- **Probing style:** after any answer, ask “how would you know that was broken in production?” and “what does the user see when it fails?”

## Part 1: The Senior Engineer Interview Grill

### Domain 1: Document and multimodal ingestion (PDFs, Word/text, PNGs)

The goal here is to find out whether the candidate treats parsing as a lossy, failure-prone pipeline with measurable quality, or as a single library call.

1. **Walk me through a 300-page, two-column PDF with nested tables, footnotes and a running header and footer, from upload to indexed chunk. Where does reading order break?**
   - Listen for: layout analysis (regions, columns, reading order) instead of raw text extraction; header and footer removal by cross-page repetition; footnote association; tables extracted to a structured form (HTML or markdown with header paths); per-page confidence scores.
2. **How do you decide, per page, between the embedded text layer, classic OCR and a vision-language model? What is the fallback ladder and the cost per page?**
   - Listen for: a cheap per-page classifier first (text-layer coverage, image area ratio); tiers of native text, then OCR, then VLM for low-confidence or complex pages; cost and latency per tier; per-document budget caps.
3. **A PNG arrives rotated 90 degrees, skewed, at 72 DPI, with a phone-camera shadow. What preprocessing runs, and how do you measure OCR quality without ground truth?**
   - Listen for: orientation detection, deskew, perspective correction, upscaling, denoise and binarization; word-level confidence and language-model sanity checks; character error rate on a labelled set; a visible “low-quality scan” signal to the user instead of silently indexing garbage.
4. **A table spans three pages with a repeated header, merged cells and a footnote on the last page. How does “what was Q3 revenue for APAC” retrieve it?**
   - Listen for: stitching across page boundaries; header propagation to every row; the whole table stored as a unit for generation and row-level serializations for retrieval; numeric fidelity checks; no summary-only indexing that loses the actual values.
5. **What happens with a password-protected PDF, a corrupt file, a decompression bomb, a 2 GB upload, a macro-enabled .docx, or a file whose extension lies about its type?**
   - Listen for: magic-byte sniffing rather than trusting extensions; size, page and pixel limits; parsers in sandboxed workers with CPU, memory, time and no-egress limits; antivirus scan; a password prompt flow that never stores the password; explicit terminal states (needs\_password, corrupt, quarantined) with actionable errors.
6. **How do large uploads reach storage, and where does the API server sit in that path?**
   - Listen for: presigned, resumable multipart uploads straight to object storage; checksum verification; an upload-complete event that triggers processing; no file bytes through app servers; lifecycle rules that clean up abandoned multipart uploads; per-tenant quotas.
7. **Define “duplicate.” How do you detect exact, near-duplicate and re-uploaded-with-small-edits files, and what do you do on a match?**
   - Listen for: a SHA-256 of raw bytes for exact matches; normalized-text hashes and chunk-level hashes to skip re-embedding; MinHash or SimHash for near-duplicates; tenant-scoped dedup so one tenant can never learn another’s files exist; a unique constraint on (tenant\_id, content\_hash) for race safety.
8. **How is provenance (page, bounding box, source version) preserved from parser to chunk to citation?**
   - Listen for: a canonical intermediate representation of blocks (type, page, bbox, reading order, confidence) stored as an artifact; chunks that reference block ids; the parser version stamped on every artifact; coordinates normalized for page rotation.
9. **A parser upgrade improves table extraction. How do you reprocess 4 million documents without downtime or broken citations?**
   - Listen for: versioned pipeline artifacts; a shadow index built by throttled backfill workers; evaluation on the golden set before cutover; an atomic alias swap; a rollback path.
10. **How do you handle Word and text files: tracked changes, comments, text boxes, embedded images, legacy .doc, UTF-16 or Windows-1252 encodings, RTL and CJK text?**
    - Listen for: format-specific converters run in a sandbox; an explicit policy on tracked changes; embedded images routed through the image pipeline; encoding detection and Unicode normalization; language detection that selects the keyword analyzer.
11. **Some PNGs are not text at all: charts, diagrams, screenshots, handwritten notes. What do you index?**
    - Listen for: image-type routing; VLM captioning and structured extraction for charts (the data points, not just a description); OCR text and caption stored separately; derived text marked as machine-generated with a confidence score.

### Domain 2: RAG architecture, query understanding and lifecycle management

The goal here is to find out whether the candidate can reason about retrieval quality as a measurable system, and whether they have thought through updates and deletions.

1. **How do you chunk a corpus of prose, tables, slides and OCR’d scans? Why not fixed 512-token windows everywhere?**
   - Listen for: structure-aware chunking on parsed blocks; tables as atomic units; section path and document title prepended to each chunk; parent-child (small-to-big) retrieval; separate treatment of noisy OCR text; every chunking decision validated on the golden set rather than by intuition.
2. **Why hybrid search? Give me a query where dense retrieval fails and BM25 wins, and the reverse. How do you fuse the results?**
   - Listen for: identifiers, error codes and names favor lexical search; paraphrases favor dense; reciprocal rank fusion or tuned score normalization; language-aware analyzers; the recall cost of post-filtering ANN results by tenant or ACL versus filtered search.
3. **Where does the cross-encoder reranker sit, what does it cost, and how do you choose candidate depth?**
   - Listen for: roughly 50 to 200 first-stage candidates reduced to 5 to 20; a measured NDCG lift against added p95 latency; skipping the rerank when first-stage confidence is high; a defined fallback when the reranker is down.
4. **The user says “compare it with the previous file” or “what about the second one?” Walk me through query understanding.**
   - Listen for: explicit conversation state that tracks which documents were cited in recent turns; rewriting into a standalone query; resolving referents against the user’s file list; asking a clarifying question when the referent is ambiguous; per-document retrieval quotas for comparisons; the rewrite logged for debugging and covered by a multi-turn eval set.
5. **How do you pack the context window: ordering, token budget, deduplication, diversity? Where does “lost in the middle” bite?**
   - Listen for: a budget split across system prompt, history, evidence and output; MMR or per-document caps; merging adjacent chunks; strongest evidence at the start and end; trimming history before trimming evidence.
6. **How do you make citations trustworthy? What stops the model from citing a chunk that does not support its claim?**
   - Listen for: chunk ids in the prompt and per-claim citations in structured output; server-side validation that every cited id was actually in context; an entailment or LLM check of claim against cited span; quote spans resolved back to page and bounding box.
7. **What happens when the answer is not in the documents, and when two documents conflict?**
   - Listen for: a calibrated abstention threshold; honest partial answers; conflicts surfaced with both citations and dates or versions rather than silently resolved.
8. **Some questions need more than top-K chunks: “summarize this 400-page report,” “list every contract with a termination clause,” “how many invoices exceed $10,000?” What do you do?**
   - Listen for: query routing between lookup, summarization and aggregation; hierarchical summaries built at ingestion; structured extraction into SQL for counts; bounded multi-step retrieval; honest stated limits.
9. **A user uploads v2 of an existing document. What is a document’s identity, and what happens to v1 chunks, vectors, keyword index entries, caches and citations in old chats?**
   - Listen for: a stable document\_id with versions; v2 built in a staged state and published by atomically switching an active\_version pointer; a query-time active-version filter as a safety net; cache keys or tags that include the document version; old citations pinned to the version they cited or flagged “source updated.”
10. **A user, or a privacy request, deletes a document. Prove to me no zombie data remains.**
    - Listen for: a deletion inventory (original file, parsed JSON, page images, thumbnails, chunks, vectors, keyword index, semantic and exact caches, logs and traces containing content, eval datasets, backups); an idempotent, status-tracked deletion saga; a query-time tombstone filter that takes effect immediately while physical purge is in flight; awareness that ANN deletes are lazy until compaction; a verification job that probes for residual ids; an audit record that holds no content.
11. **You change the embedding model. How do you migrate, and how do you serve queries during the migration?**
    - Listen for: model name and version stored with every vector; a new collection built in the background; each query embedded with the model matching the index it hits; an eval gate before an alias swap; never mixing vector spaces in one index.
12. **How did you choose top-K, chunk size, embedding model and reranker, and what evidence shows the choice matters?**
    - Listen for: ablations on the golden set, reported per modality and per question type, with cost and latency shown next to quality.

### Domain 3: Evaluation, accuracy and performance benchmarking

The goal here is to find out whether quality claims are backed by a versioned dataset and automated gates, and whether latency claims are backed by percentiles under realistic load.

**Quality and accuracy**

1. **How do you build the golden dataset? Who writes it, how large is it, and how does it cover tables, scanned PNGs, multi-hop questions, multi-turn conversations, unanswerable questions and adversarial inputs?**
   - Listen for: stratification by document type, modality and question type; seeding from anonymized production queries; expert-labelled gold evidence (page and span) plus reference answers; negative controls; hundreds of items at minimum so differences have statistical power; a versioned dataset in the repo; synthetic generation only with human review; a held-out split to prevent tuning to the test.
2. **Separate retrieval metrics from generation metrics. Define Recall@K, MRR and NDCG, and say which you gate on.**
   - Listen for: Recall@K as the ceiling on answer quality; MRR for the rank of the first relevant result; NDCG for graded relevance and reranker comparison; measured at both first stage and after rerank; generation measured by faithfulness, answer relevance, correctness against reference, citation precision and recall, and abstention accuracy; failures triaged as retrieval miss versus generation error.
3. **Why would I trust an LLM-as-a-judge score?**
   - Listen for: calibration against human labels (agreement statistics); a judge from a different model family than the generator; pinned judge prompt, version and temperature; tests for position and verbosity bias; periodic recalibration; spot-check sampling.
4. **Design the CI/CD regression gate. What blocks a merge, and how do you handle non-determinism and eval cost?**
   - Listen for: a fast smoke subset per pull request, a full nightly run and a pre-release run; thresholds relative to a baseline with confidence intervals; pinned model versions; cached retrieval and judge outputs; gates triggered by changes to prompts, models, chunking or parsers; a failure report that shows per-question diffs.
5. **Thumbs up and down are sparse and biased. How does online feedback become improvement?**
   - Listen for: implicit signals (copy, rephrase, regenerate, citation clicks, abandonment); reason codes on thumbs-down; a sampled human review queue; privacy-safe conversion of failures into golden-set items; feedback tied to a trace id with retrieval and prompt versions; sampled faithfulness scoring on live traffic.
6. **How do you measure OCR and parsing quality separately from RAG quality?**
   - Listen for: character and word error rate on labelled scans; table structure accuracy; reading-order accuracy; an analysis of whether a parser change actually moves Recall@K.

**Load and latency**

7. **Design the load test. How do you simulate concurrent ingestion plus streaming chat, and what are the pass criteria?**
   - Listen for: Locust or k6 scenarios with a realistic mix of file sizes, scan ratios, chat rate and conversation length; an open workload model (arrival rate) rather than a fixed pool of users; chat p95 that must hold while ingestion saturates workers; soak, spike and breakpoint tests; an LLM stand-in that reproduces real token timing and rate limits; production-sized index and corpus.
8. **Define the latency budget. How is TTFT decomposed, and what are the p95 and p99 targets?**
   - Listen for: a per-stage budget across auth, query rewrite, embedding, hybrid search, rerank, prompt assembly and LLM prefill; percentile targets rather than averages; separate tracking of TTFT, tokens per second and total time; tail causes (cold starts, queueing, retries, oversized prompts); levers such as parallelizing rewrite and embedding, a small rewrite model, early status events and prompt caching.
9. **Which dashboards and alerts do you run in production?**
   - Listen for: SLOs with error budgets; queue depth and age; ingestion time per stage; OCR failure rate; empty-retrieval and abstention rates; cache hit rates; tokens per tenant; provider 429 and error rates; sampled faithfulness; alerts on user-visible symptoms rather than only internal causes.

### Domain 4: Backend, concurrency and scalability

The goal here is to find out whether the candidate designs for at-least-once delivery, concurrent writers, hostile tenants and unreliable upstream APIs.

1. **Why a queue for ingestion, and which delivery semantics do you pick? Walk me through a job’s state machine.**
   - Listen for: a durable queue or workflow engine; at-least-once delivery, so every handler is idempotent; explicit states (uploaded, scanning, parsing, OCR, chunking, embedding, indexed, failed, quarantined); stage-level checkpoints so a retry resumes rather than restarts; heartbeats for long OCR jobs; a dead-letter queue with replay; separate worker pools sized to their resource profile (CPU parsing, GPU OCR, API-bound embedding).
2. **Two identical uploads arrive at the same instant, from one user’s double click and from two users in the same tenant. What prevents duplicate processing and duplicate vectors?**
   - Listen for: idempotency keys at the API; a database unique constraint on (tenant\_id, content\_hash) with upsert semantics rather than an application-level check; deterministic chunk ids so a re-run overwrites instead of duplicating; the transactional outbox pattern to link database writes to queue messages.
3. **Show me the relational schema and the vector index schema. How do they stay consistent?**
   - Listen for: tables for tenants, users, documents, document\_versions, ingestion jobs and stages, chunks, conversations, messages, citations, feedback and ACLs; the vector index holding only the id, the vector and the filter metadata (tenant, document, version, ACL tags, page, type); the relational store and object storage as the source of truth with the index rebuildable; a reconciliation job; a justified choice between pgvector and a dedicated vector database; HNSW or IVF parameters tuned for recall against latency and memory.
4. **How do you enforce tenant isolation and document-level permissions at retrieval time?**
   - Listen for: tenant\_id enforced inside a data-access layer rather than left to each caller; row-level security; the trade-off between per-tenant namespaces and a shared index with filters (noisy neighbors, blast radius, cost); ACLs resolved at query time and pushed into the filter; a post-retrieval authorization check as defense in depth; no leakage through caches, citations or error messages; cross-tenant canary documents in tests.
5. **Describe your caching layers: what is cached, under what key, and how is it invalidated?**
   - Listen for: an exact cache keyed on normalized query, tenant, ACL fingerprint, corpus or document versions, and prompt and model version; a tenant-scoped semantic cache with a calibrated similarity threshold and a measured false-hit rate, used only for context-independent questions; embedding and parsed-document caches; invalidation by document version tag and on deletion or permission change; single-flight protection against stampedes.
6. **How do you rate-limit per tenant fairly while protecting upstream LLM quotas?**
   - Listen for: token buckets per tenant across several dimensions (requests, tokens, pages); concurrency caps; weighted fair queuing so bulk ingestion cannot starve interactive chat; priority lanes; a global budget aware of provider limits; 429 responses with Retry-After surfaced in the UI.
7. **The LLM provider returns 429s, 500s or hangs. What happens?**
   - Listen for: per-stage timeouts; retries with exponential backoff and jitter inside a retry budget; a circuit breaker; a tested fallback model; graceful degradation to showing retrieved passages without synthesis; load shedding.
8. **What are the bottlenecks at 10x and 100x data, and how do you scale the search tier and the workers?**
   - Listen for: ANN memory footprint; sharding and replicas; the effect of index builds and compaction on query latency; autoscaling on queue age instead of CPU; GPU OCR pool cost; hot tenants; backup, restore and disaster recovery targets.
9. **Where does chat state live, and how is it bounded?**
   - Listen for: persisted messages that reference retrieved chunk ids and versions, enabling audit and replay; stateless API pods; windowed or summarized history; conversation-scoped document selections; retention policies.

### Domain 5: Frontend and user experience

The goal here is to find out whether the candidate treats the UI as a client of a long-running, failure-prone backend, rather than a chat box wired to an endpoint.

1. **How do you stream tokens to the browser: SSE, WebSockets or fetch streaming? Why?**
   - Listen for: SSE for one-way streaming with simple reconnect semantics; fetch with a readable stream when a POST body is needed; WebSockets only if bidirectional traffic is required; a typed event protocol (status, token, citation, error, done); disabled proxy buffering and heartbeat events; event ids for resume; render throttling per animation frame; markdown parsing that tolerates unclosed syntax.
2. **The user clicks Stop mid-stream or closes the tab. What happens in the browser, the API and the LLM call?**
   - Listen for: an AbortController on the client; server-side disconnect detection that cancels the upstream LLM request so tokens stop being billed; the partial answer persisted with a “stopped” status; idempotent message ids so a retry does not duplicate.
3. **A 200 MB scanned PDF takes four minutes to process. What does the user see?**
   - Listen for: resumable upload with progress; per-file stage status driven by the server (uploaded, scanning, extracting, OCR page X of Y, indexing, ready); state that survives a page refresh; specific, actionable failure messages with a retry; a stated policy on whether chat is allowed before the file is fully indexed; a completion notification.
4. **Where is optimistic UI safe and where is it dangerous?**
   - Listen for: optimistic message and file rows with client temporary ids reconciled to server ids; visible rollback on failure; never optimistic for an “indexed” status; deletion handled with a soft-delete and an undo window; multi-tab consistency.
5. **How does a click on citation \[3\] take the user to the exact evidence in a PDF or a PNG?**
   - Listen for: a citation payload with document id, version, page, normalized bounding boxes and a text quote; a PDF viewer overlay and an image-viewer overlay; coordinates that account for page rotation and render scale; a clear state when the source was updated or deleted; short-lived signed preview URLs with authorization; keyboard and screen-reader access.
6. **What do you show for empty, loading, partial and error states?**
   - Listen for: a first-run state with sample prompts; skeletons; “nothing relevant found in your documents” designed differently from a system error; a visible indication of which files are in scope; rate-limit messages with a countdown; reconnect handling; failed-document reasons such as password-protected or unreadable scan.
7. **How do you keep a long streaming conversation fast and accessible?**
   - Listen for: a virtualized message list; scroll anchoring that does not yank the view while the user reads earlier text; memoized markdown rendering; a considered aria-live strategy; reduced-motion support; behavior on flaky mobile networks.
8. **How do you collect feedback without annoying users, and what does each click carry?**
   - Listen for: thumbs with optional reason codes; a message or trace id mapped server-side to retrieval and prompt versions; citation-click and copy telemetry; consent and redaction.

### Domain 6: DevOps, security and cost/latency economics

The goal here is to find out whether the candidate assumes uploaded content is hostile, can debug a wrong answer from a trace, and can explain where the money goes.

1. **Show me how an uploaded PDF could attack the system through the LLM: white-on-white text, hidden layers, metadata, instructions inside an image that OCR then reads. What are your layered defenses?**
   - Listen for: retrieved content treated as untrusted data and never as instructions; clear structural separation in the prompt (necessary but not sufficient); least privilege, with no tools that can exfiltrate or mutate and confirmation for any that exist; output controls such as an allow-list for links and images so a markdown image cannot leak data; ingestion-time detection of hidden text (zero-size, off-page, same-color) and an injection classifier; a red-team suite running in CI; tenant isolation that limits the blast radius.
2. **What PII do you detect, where, and what is the policy once found?**
   - Listen for: detection at ingestion and on outputs (NER plus patterns with checksum validators); per-tenant policy to redact, mask, tokenize or tag-and-restrict; redaction before anything reaches logs, traces or eval sets; encryption in transit and at rest with per-tenant keys; contractual and technical controls when content goes to a third-party LLM (zero-retention endpoints, regional endpoints); audit logs.
3. **How do you manage API keys, database credentials and signing keys?**
   - Listen for: a secret manager; workload identity instead of static keys; rotation; no secrets in images, environment dumps or logs; scoped service accounts per environment; secret scanning in CI.
4. **How are services packaged and deployed, and what is different about the OCR and embedding workers?**
   - Listen for: minimal, non-root, pinned container images; separate node pools for CPU parsing and GPU work; sandboxing for untrusted file parsing (gVisor, Firecracker or seccomp) with no network egress; autoscaling on queue depth; graceful shutdown that requeues in-flight jobs; canary or blue-green delivery; expand-and-contract database migrations.
5. **A user says “the answer was wrong.” How do you debug it?**
   - Listen for: a distributed trace per request across API, rewrite, retrieval, rerank and LLM, with the trace id shown to support; stored artifacts (rewritten query, retrieved chunk ids and scores, prompt version, model version, token counts); the ability to replay the request against a new pipeline; PII-safe retention; a link back to the ingestion job of the cited document.
6. **Give me a cost model per 1,000 pages ingested and per 1,000 chat queries. Where does the money go?**
   - Listen for: ingestion costs of OCR or VLM per page, embedding tokens, storage and compute; query costs of rewrite, embedding, rerank and generation input and output tokens; the dominant terms identified with numbers; levers such as tiered parsing, skipping OCR on text-layer pages, dedup before embedding, truncated embedding dimensions, prompt caching, semantic caching, batch APIs for offline work, and per-tenant cost attribution with budgets.
7. **How do you route between models safely?**
   - Listen for: a small model for rewrite and classification, a larger one for complex synthesis; a router whose own accuracy is evaluated; escalation to a stronger model on low retrieval confidence; per-route quality measured on the golden set; shadow testing before rollout.
8. **Describe the pipeline from commit to production for a change to the chunking strategy.**
   - Listen for: unit and integration tests with fixture and adversarial files; the retrieval eval gate; static analysis, dependency, container and secret scans; infrastructure as code; a staging load test; feature flags and a canary; a reindex plan with a shadow index and alias swap; a rollback path; pipeline versions linked to index versions.
9. **What are your RPO and RTO? Do you back up the vector index or rebuild it, and how do deletions interact with backups?**
   - Listen for: object storage and the relational database as the source of truth with the index rebuildable; tested restore drills; backup retention aligned with deletion commitments, ideally via per-tenant key destruction (crypto-shredding).

## Part 2: Edge Cases and Failure Modes Matrix

### Domain 1: Ingestion edge cases

| Edge case | What goes wrong | Standard pattern |
| --- | --- | --- |
| Rotated (90 or 180 degrees) or skewed PNG | OCR returns gibberish or nothing and it is indexed silently | Orientation and skew detection before OCR, deskew, retry at alternate rotations, per-page confidence, low-confidence flag shown to the user |
| Low-DPI or phone-camera scan | Confusions such as 0/O and 1/l, small text lost | Upscale, denoise and binarize; VLM fallback on low-confidence regions; confidence-weighted indexing |
| Multi-column page read straight across | Sentences from two columns interleave | Layout-analysis model for regions and reading order; chunk by block, not by line |
| Table split across pages | Header missing on page 2, orphan rows in chunks | Cross-page table stitching; propagate header to each row chunk; store the whole table as a unit and rows as retrieval units |
| Nested or merged-cell table | Values attach to the wrong headers | Structure recognition to HTML with rowspan and colspan; header-path serialization; row and column count validation; VLM fallback |
| Repeated headers, footers, page numbers | Boilerplate pollutes chunks and retrieval | Detect by cross-page repetition and position; strip from text but keep as metadata |
| Mixed born-digital and scanned pages | OCR skipped on scans, or run on everything at high cost | Per-page routing on text-layer coverage; validate low-quality hidden text layers against an OCR sample |
| Password-protected or encrypted PDF | Job fails opaquely or hangs | Early detection; secure one-time password prompt, never persisted; terminal state needs\_password |
| Corrupt or truncated file | Parser crashes the worker | Repair attempt in a sandbox, otherwise quarantine with a clear error; per-file crash isolation; dead-letter queue |
| Decompression bomb, huge page count, giant image | Memory exhaustion, noisy neighbor | Size, page and pixel limits; sandboxed process with cgroup limits and timeouts |
| Extension or MIME mismatch, malware, macros | Parser exploited or malware stored | Magic-byte detection, antivirus scan, macro stripping, parsing in a no-egress sandbox |
| 2 GB upload on a flaky network | Timeout, restart from zero | Presigned resumable multipart upload, checksums, lifecycle cleanup of abandoned parts |
| Same file uploaded twice at once | Duplicate documents and vectors | Content hash plus unique constraint, idempotency key, deterministic chunk ids |
| v2 with one changed paragraph | Wasted embeddings, conflicting answers | Chunk-level hashes to reuse unchanged embeddings; document identity separate from version |
| Handwriting, stamps, watermarks | Noise or missing text | Handwriting-capable OCR or VLM tier; watermark suppression; confidence marking |
| Mixed languages, RTL, CJK | Wrong tokenization, poor keyword recall | Language ID per block; language-specific analyzers; multilingual embedding model |
| Charts and diagrams embedded in documents | Information lost by text-only extraction | Route images to captioning or chart-data extraction; link the result to the surrounding block |

### Domain 2: RAG architecture and lifecycle edge cases

| Edge case | What goes wrong | Standard pattern |
| --- | --- | --- |
| Multi-turn pronouns (“compare it with the previous file”) | Retrieval on an underspecified query returns random chunks | Standalone-query rewrite using conversation state and a registry of recently cited documents; clarifying question on ambiguity; per-document quotas for comparisons |
| Identifiers, error codes, names in the query | Dense search misses exact matches | Hybrid dense plus BM25 fused by reciprocal rank fusion; exact-match boosting |
| Vague or overly broad query | Low recall, speculative synthesis | Multi-query expansion used sparingly; clarification prompts |
| Tenant or ACL filter combined with ANN search | Post-filtering leaves few or zero results | Filtered ANN, per-tenant partitions, over-fetch factor |
| Answer spans two chunks or two documents | Partial answer | Adjacent-chunk expansion (small-to-big); per-document diversity when packing; bounded multi-hop retrieval |
| Context overflow, lost in the middle | Evidence truncated or ignored | Token budget allocator; rerank then pack; strongest evidence at the edges; trim history first |
| v1 and v2 of a document both retrievable | Model blends outdated and current facts | Active-version filter, version and date metadata in context, explicit conflict surfacing |
| Answer not in the corpus | Plausible hallucination | Retrieval-score threshold, grounded-answer prompt, abstention, post-generation faithfulness check |
| Citation points to an unsupported chunk | False trust in the answer | Structured citations validated server-side; entailment check; span-level quotes |
| Counting, aggregation, “summarize the whole document” | Top-K cannot answer | Query router; hierarchical summaries built at ingestion; structured extraction into SQL |
| Document v2 uploaded while users are chatting | Half-built version served, or both versions served | Staged build, atomic active-version pointer switch, query-time version filter, cache invalidation by document tag |
| Deleted document still appears in the semantic cache or in answers | Zombie data leak | Deletion saga covering object store, vectors, keyword index and caches; query-time tombstone filter; cache entries tagged by document id for purge; post-delete verification job |
| ANN deletes are lazy | Deleted vector still returned until compaction | Tombstone filter at query time, forced compaction, verification by id probe |
| Embedding model upgrade | Mixed vector spaces give meaningless scores | Versioned collections, dual-run evaluation, alias swap |
| Chunk boundary splits a sentence or a table | Meaning lost | Structure-aware chunking, targeted overlap, tables kept atomic |

### Domain 3: Evaluation and performance edge cases

| Edge case | What goes wrong | Standard pattern |
| --- | --- | --- |
| Golden set lacks tables and PNGs | Aggregate metrics stay green while table and OCR queries fail | Stratified dataset by modality and question type; per-slice reporting and per-slice gates |
| Small eval set | Noisy metrics, flaky gates | Confidence intervals, paired bootstrap tests, minimum sample sizes |
| Judge model bias or drift | Inflated faithfulness scores | Human-calibrated judge, different model family from the generator, pinned versions, periodic recalibration |
| Bad answer, unclear cause | Wrong component gets fixed | Decoupled retrieval metrics (Recall@K, MRR, NDCG) and generation metrics; failure taxonomy by quadrant |
| Tuning on the golden set | Production regressions despite green CI | Held-out split; refresh from sampled production queries |
| LLM non-determinism | Flaky CI | Temperature 0, repeated runs for borderline cases, cached retrieval stage |
| Eval cost blows up CI | Teams skip the gate | Tiered suites (smoke, nightly, release), sampling, cached stage outputs |
| Silent provider model update | Production regression with no deploy | Pinned model versions, scheduled canary evals, shadow traffic |
| Sparse, biased thumbs feedback | Learning the wrong lesson | Implicit signals, reason codes, sampled review queue, trace-linked feedback |
| Load test with an instant mock LLM | Optimistic p95 | Fake LLM with realistic token timing, or a real endpoint within quota; production-sized corpus and index |
| Closed-loop load generator | Coordinated omission hides queueing, understating p99 | Open-model arrival rates and latency histograms corrected for omission |
| Ingestion burst during chat | Chat p95 spikes | Isolated worker pools and queues, priority scheduling, mixed-workload load tests |
| Averages hide slow first tokens | Users see slow starts | Per-stage spans, percentile SLOs, TTFT tracked separately from total time |
| Cold start or index warmup | First queries after deploy are slow | Pre-warming, minimum replica counts, index preload before taking traffic |

### Domain 4: Backend and scalability edge cases

| Edge case | What goes wrong | Standard pattern |
| --- | --- | --- |
| Worker crash mid-job, at-least-once redelivery | Duplicate or partial processing | Idempotent stage handlers, checkpointed stages, deterministic ids, heartbeats |
| Poison message | Infinite retry loop | Max attempts, dead-letter queue, quarantine state, alerting, replay tooling |
| Database write succeeds but enqueue fails | Upload stuck forever | Transactional outbox or a workflow engine |
| Duplicate-upload race | Two rows, double vectors | Unique (tenant\_id, content\_hash) with ON CONFLICT, idempotency keys, advisory locks |
| Vector store and relational database drift | Orphan vectors or missing chunks | Relational store as source of truth, reconciliation job, version-stamped writes, rebuildable index |
| Missing tenant filter | Cross-tenant data leak | Enforced data-access layer, row-level security, per-tenant namespaces, canary-document tests, post-retrieval authorization |
| Permission revoked but cached answer still served | Unauthorized disclosure | ACL fingerprint in the cache key, invalidation on ACL change, authorization re-checked on read |
| Semantic cache false positive | Similar but different question gets the wrong answer | Tenant-scoped cache, calibrated high threshold, context-free queries only, entity-aware guard, measured false-hit rate |
| Cache stampede after invalidation | Thundering herd on the LLM | Single-flight request coalescing, jittered TTLs, stale-while-revalidate |
| Noisy-neighbor tenant | Starves other tenants | Per-tenant token buckets (requests, tokens, pages), weighted fair queuing, quotas, priority lanes |
| LLM 429s or timeouts | User-facing failures | Backoff with jitter, circuit breaker, fallback model, degrade to retrieval-only results, load shedding |
| Very large tenant or hot partition | Latency skew | Dedicated index or shard for large tenants |
| Index compaction during peak traffic | Query latency spikes | Read replicas, throttled or off-peak compaction |
| OCR job outlives the visibility timeout | Redelivery while still running | Heartbeat extension, workflow activity timeouts |
| Schema migration under live traffic | Outage or lock contention | Expand-and-contract migrations, online index builds |

### Domain 5: Frontend and UX edge cases

| Edge case | What goes wrong | Standard pattern |
| --- | --- | --- |
| Client disconnects mid-stream | Wasted tokens, half-saved message | Server detects disconnect, cancels the upstream LLM call, persists the partial answer with a status, idempotent message ids |
| User clicks Stop | UI says stopped while the server keeps generating | AbortController on the client with cancellation propagated to the LLM client |
| Proxy or CDN buffers the stream | Tokens arrive late and in bursts | Disable buffering, send heartbeats, use HTTP/2, test through the real infrastructure path |
| SSE drops on a mobile network change | Lost or duplicated tokens | Event ids with resume, or regenerate from persisted state |
| Page refresh during upload or OCR | Progress lost | Server-held job state; UI rehydrates by polling or subscribing; resumable uploads |
| Long OCR with no feedback | Users assume it hung | Stage-level progress (page X of Y), time estimates as ranges, completion notification |
| Optimistic upload row, server rejects | Ghost entries | Temporary ids reconciled to server ids; inline error with reason and retry |
| Optimistic delete, then failure | Document reappears with no explanation | Soft delete with undo window; explicit “deleting” state; rollback message |
| Citation bounding box misaligned | Highlight lands in the wrong place | Normalized coordinates stored with page rotation and dimensions; overlays rendered at the same scale; tests on rotated pages |
| Citation to a deleted or updated document | Dead link | Resolve at click time and show “source updated or removed”; version-pinned preview where retained |
| Signed preview URL expires or leaks | Broken preview or exposure | Short-lived, scoped signed URLs; re-authorize on demand |
| Partial markdown while streaming | Flicker, broken rendering | Incremental parser tolerant of unclosed syntax; throttled rendering |
| Auto-scroll during streaming | User cannot read earlier text | Stick to bottom only when already at bottom; “jump to latest” control |
| No-answer, empty and error states look alike | User cannot tell what to do | Distinct designs for “not found in your documents” and system errors with retry |
| Rate-limit response | Cryptic failure | Countdown from Retry-After, prompt kept and queued |

### Domain 6: DevOps, security and cost edge cases

| Edge case | What goes wrong | Standard pattern |
| --- | --- | --- |
| Indirect prompt injection in a PDF (hidden text, metadata) | Model follows attacker instructions or leaks data | Treat retrieved text as untrusted data; structural separation in the prompt; least-privilege with no outbound tools; link and image allow-list; hidden-text detection and injection classifier at ingestion; red-team suite in CI |
| Injection hidden in a PNG and surfaced by OCR | Same attack through the image path | Run the same detection on OCR text; flag low-contrast or tiny text; label provenance in the prompt |
| Exfiltration through a rendered markdown image or link | Sensitive text leaves in a URL | Strip or allow-list URLs, strict content security policy, render images only from owned domains |
| PII in documents, logs and traces | Compliance breach | Detection at ingestion and output; redaction before logging; per-tenant policies; encryption with per-tenant keys |
| PII sent to a third-party LLM | Policy or contract violation | Zero-retention and regional endpoints, redaction or tokenization before sending, tenant opt-outs |
| Malicious file attacks the parser | Remote code execution | Sandbox with no egress, non-root, time and memory limits, patched parser libraries |
| Leaked credentials | Account or data compromise | Secret manager, workload identity, rotation, secret scanning, log scrubbing |
| Cost runaway (huge document, loop, abuse) | Surprise bill | Per-tenant budgets, page and token caps, anomaly alerts, maximum agent steps |
| LLM provider outage | Total chat failure | Provider abstraction, tested fallback model, degrade-to-retrieval mode |
| Model or embedding deprecation | Forced, rushed migration | Version pinning, abstraction layer, migration playbook with an eval gate |
| Wrong answer with no trail | Cannot reproduce or debug | OpenTelemetry trace id, stored retrieval artifacts, request replay |
| New chunking or parser version regresses quality | Silent accuracy drop | Eval gate, canary or shadow index, alias swap with rollback |
| Backups still hold deleted data | Deletion commitment broken | Defined retention windows, crypto-shredding with per-tenant keys |
| GPU shortage or cold start | Ingestion latency spikes | Queue-based autoscaling, warm pool, CPU fallback tier |

## Scoring rubric: tutorial wrapper versus production system

A candidate who has run this in production volunteers the failure mode, the metric and the rollback in the same breath as the design.

| Dimension | Tutorial wrapper | Production system |
| --- | --- | --- |
| Parsing | One library call per file type | Per-page routing, layout analysis, confidence scores, sandboxed workers |
| Retrieval | Dense top-K only | Hybrid search, reranking, filters pushed into the index, tuned on a golden set |
| Multi-turn | Concatenated history | Rewrite with referent tracking and clarification |
| Lifecycle | Re-upload creates duplicates; delete removes the file only | Versioned documents, atomic publish, deletion saga with verification |
| Evaluation | Spot checks by eye | Versioned golden set, decoupled retrieval and generation metrics, CI gates |
| Load | “It worked on my laptop” | Open-model load tests with TTFT and p95/p99 budgets under mixed ingestion and chat |
| Tenancy | Filter added in the handler | Enforced in the data-access layer, tested with canary documents |
| Caching | Cache keyed on question text | Keys include tenant, ACL, versions and model; invalidated on delete |
| Security | Trusts document text | Treats documents as hostile input; least privilege; output controls |
| Cost | Unknown until the invoice | Per-stage cost model, routing, budgets and attribution |
