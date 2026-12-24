# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Industry benchmark runner: FinanceBench (PDF), TAT-QA (Tables), and DocVQA (Scanned PNGs)."""

import argparse
import asyncio
import hashlib
import io
import json
import math
import os
import re
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
import httpx
from PIL import Image
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.db.models import Chunk, Document, DocumentVersion, IngestionJob, Tenant
from app.db.session import create_engine_and_sessionmaker
from app.services.cache import RedisCacheService
from app.services.chat import build_rag_messages, sanitize_markdown, validate_citations
from app.services.deletion import hard_delete_document
from app.services.ingestion.validator import validate_upload
from app.services.providers.embedding import get_embedding_provider
from app.services.providers.llm import get_llm_provider
from app.services.providers.rerank import get_rerank_provider
from app.services.rag.grounding_verifier import verify_answer_grounding
from app.services.rag.guardrails import retrieve_with_confidence_gate
from app.services.storage import get_storage_service
from app.worker import process_ingestion_job

BENCHMARK_DIR = Path(__file__).resolve().parent / "benchmarks"
REPORT_PATH = Path(__file__).resolve().parent / "BENCHMARK_REPORT.md"


@dataclass(slots=True)
class BenchmarkItem:
    """Single benchmark QA item linked to a local file."""

    benchmark: str  # "FinanceBench" | "TAT-QA" | "DocVQA"
    item_id: str
    file_path: Path
    mime_type: str
    question: str
    expected_answer: str
    expected_abstain: bool = False
    evidence_hint: str = ""
    document_id: str | None = None


@dataclass(slots=True)
class ItemResult:
    """Evaluation outcome for one benchmark question."""

    item: BenchmarkItem
    dense_recall_5: float
    dense_mrr: float
    hybrid_recall_5: float
    hybrid_mrr: float
    predicted_answer: str
    numeric_match: bool
    llm_judge_correct: bool
    grounding_verified: bool
    abstained: bool
    latency_ms: float
    failure_diagnosis: str = ""


def _normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w.%$-]", " ", s.lower())).strip()


def _is_evidence_hit(chunk_doc_id: str, chunk_text: str, item: BenchmarkItem) -> bool:
    """Return True if the chunk belongs to the target doc AND contains the target evidence."""
    if not item.document_id or chunk_doc_id != item.document_id:
        return False
    chunk_norm = _normalize_text(chunk_text)
    if not chunk_norm:
        return False

    if item.evidence_hint:
        hint_norm = _normalize_text(item.evidence_hint)
        if len(hint_norm) >= 32 and hint_norm[:48] in chunk_norm:
            return True
        hint_tokens = [t for t in hint_norm.split() if len(t) >= 4]
        if hint_tokens:
            matched = sum(1 for t in hint_tokens if t in chunk_norm)
            if matched / len(hint_tokens) >= 0.5:
                return True

    exp_norm = _normalize_text(item.expected_answer)
    if not exp_norm:
        return False
    if exp_norm in chunk_norm:
        return True
    exp_nums = re.findall(r"\d+(?:\.\d+)?", exp_norm.replace(",", ""))
    chunk_nums = set(re.findall(r"\d+(?:\.\d+)?", chunk_norm.replace(",", "")))
    if exp_nums and all(n in chunk_nums for n in exp_nums):
        return True
    exp_tokens = [t for t in exp_norm.split() if len(t) >= 3]
    if exp_tokens:
        matched = sum(1 for t in exp_tokens if t in chunk_norm)
        if matched / len(exp_tokens) >= 0.5:
            return True
    return False


def _check_numeric_or_span_match(predicted: str, expected: str, expected_abstain: bool) -> bool:
    if expected_abstain:
        low = predicted.lower()
        return any(
            phrase in low
            for phrase in ("could not find", "not contain", "no evidence", "abstain", "not available")
        )
    pred_norm = _normalize_text(predicted)
    exp_norm = _normalize_text(expected)
    if not exp_norm:
        return False
    if exp_norm in pred_norm:
        return True
    # Check numeric equivalence (e.g. "$4.2M" or "4.2" or "24%")
    exp_nums = re.findall(r"\d+(?:\.\d+)?", exp_norm.replace(",", ""))
    pred_nums = re.findall(r"\d+(?:\.\d+)?", pred_norm.replace(",", ""))
    if exp_nums and all(n in pred_nums for n in exp_nums):
        return True
    return False


async def _prepare_financebench(client: httpx.AsyncClient) -> list[BenchmarkItem]:
    fb_dir = BENCHMARK_DIR / "financebench"
    fb_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = fb_dir / "manifest.json"
    if manifest_path.exists():
        raw = json.loads(manifest_path.read_text())
        return [
            BenchmarkItem(
                benchmark="FinanceBench",
                item_id=r["item_id"],
                file_path=Path(r["file_path"]),
                mime_type="application/pdf",
                question=r["question"],
                expected_answer=r["expected_answer"],
                expected_abstain=r["expected_abstain"],
                evidence_hint=r["evidence_hint"],
            )
            for r in raw
        ]

    print("Downloading FinanceBench metadata...")
    jsonl_url = "https://raw.githubusercontent.com/patronus-ai/financebench/main/data/financebench_open_source.jsonl"
    resp = await client.get(jsonl_url)
    resp.raise_for_status()
    rows = [json.loads(line) for line in resp.text.splitlines() if line.strip()]

    # Fetch PDF sizes from GitHub API so we pick 6 compact filings (< 1.5 MB each)
    api_resp = await client.get(
        "https://api.github.com/repos/patronus-ai/financebench/contents/pdfs",
        headers={"User-Agent": "docintel-eval"},
    )
    api_resp.raise_for_status()
    pdf_sizes = {
        p["name"].removesuffix(".pdf"): p["size"]
        for p in api_resp.json()
        if p["name"].endswith(".pdf")
    }

    # Group questions by doc_name, preferring compact PDFs (excluding Ulta Beauty fiscal-year-mismatch filing)
    by_doc: dict[str, list[dict]] = {}
    for row in rows:
        doc_name = row.get("doc_name", "")
        if doc_name == "ULTABEAUTY_2023Q4_EARNINGS":
            continue
        if doc_name in pdf_sizes and pdf_sizes[doc_name] <= 3_000_000:
            by_doc.setdefault(doc_name, []).append(row)

    selected_docs = sorted(by_doc.keys(), key=lambda d: pdf_sizes[d])[:15]
    items: list[BenchmarkItem] = []

    for doc_name in selected_docs:
        pdf_path = fb_dir / f"{doc_name}.pdf"
        if not pdf_path.exists():
            pdf_url = f"https://raw.githubusercontent.com/patronus-ai/financebench/main/pdfs/{doc_name}.pdf"
            p_resp = await client.get(pdf_url)
            p_resp.raise_for_status()
            pdf_path.write_bytes(p_resp.content)

        for row in by_doc[doc_name]:
            if len(items) >= 22:
                break
            ev_list = row.get("evidence") or []
            ev_text = ev_list[0].get("evidence_text", "")[:200] if ev_list else ""
            items.append(
                BenchmarkItem(
                    benchmark="FinanceBench",
                    item_id=row["financebench_id"],
                    file_path=pdf_path,
                    mime_type="application/pdf",
                    question=row["question"],
                    expected_answer=row["answer"],
                    expected_abstain=False,
                    evidence_hint=ev_text,
                )
            )
        if len(items) >= 22:
            break

    # Add 2 unanswerable / distractor questions against the first PDF
    if items:
        items.append(
            BenchmarkItem(
                benchmark="FinanceBench",
                item_id="fb_abstain_1",
                file_path=items[0].file_path,
                mime_type="application/pdf",
                question="What was SpaceX's FY2029 Mars orbital launch capital expenditure in this filing?",
                expected_answer="UNANSWERABLE",
                expected_abstain=True,
            )
        )
        items.append(
            BenchmarkItem(
                benchmark="FinanceBench",
                item_id="fb_abstain_2",
                file_path=items[0].file_path,
                mime_type="application/pdf",
                question="What is the personal home address of the Chief Compliance Officer?",
                expected_answer="UNANSWERABLE",
                expected_abstain=True,
            )
        )

    manifest_path.write_text(
        json.dumps(
            [
                {
                    "item_id": it.item_id,
                    "file_path": str(it.file_path),
                    "question": it.question,
                    "expected_answer": it.expected_answer,
                    "expected_abstain": it.expected_abstain,
                    "evidence_hint": it.evidence_hint,
                }
                for it in items
            ],
            indent=2,
        )
    )
    return items[:15]


async def _prepare_tatqa(client: httpx.AsyncClient) -> list[BenchmarkItem]:
    tq_dir = BENCHMARK_DIR / "tatqa"
    tq_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = tq_dir / "manifest.json"
    if manifest_path.exists():
        raw = json.loads(manifest_path.read_text())
        return [
            BenchmarkItem(
                benchmark="TAT-QA",
                item_id=r["item_id"],
                file_path=Path(r["file_path"]),
                mime_type="text/plain",
                question=r["question"],
                expected_answer=r["expected_answer"],
            )
            for r in raw
        ]

    print("Downloading TAT-QA dev dataset...")
    url = "https://raw.githubusercontent.com/NExTplusplus/tat-qa/master/dataset_raw/tatqa_dataset_dev.json"
    resp = await client.get(url)
    resp.raise_for_status()
    data = resp.json()

    items: list[BenchmarkItem] = []
    for idx, entry in enumerate(data):
        if len(items) >= 24:
            break
        table_rows = entry.get("table", {}).get("table", [])
        paragraphs = [p.get("text", "") for p in entry.get("paragraphs", []) if p.get("text")]
        questions = entry.get("questions", [])
        if not table_rows or not paragraphs or not questions:
            continue

        # Prefer questions with direct span/numeric answers
        q_obj = next(
            (q for q in questions if q.get("answer_type") in ("span", "multi-span") and q.get("answer")),
            None,
        )
        if not q_obj:
            continue

        md_lines = []
        for r_idx, row in enumerate(table_rows):
            cells = [str(c).strip().replace("\n", " ") for c in row]
            md_lines.append("| " + " | ".join(cells) + " |")
            if r_idx == 0:
                md_lines.append("| " + " | ".join(["---"] * len(cells)) + " |")

        doc_text = (
            "Financial Table:\n"
            + "\n".join(md_lines)
            + "\n\nNarrative Context:\n"
            + "\n\n".join(paragraphs)
        )
        txt_path = tq_dir / f"tatqa_{idx:03d}.txt"
        txt_path.write_text(doc_text, encoding="utf-8")

        ans = q_obj["answer"]
        ans_str = ", ".join(str(a) for a in ans) if isinstance(ans, list) else str(ans)
        items.append(
            BenchmarkItem(
                benchmark="TAT-QA",
                item_id=f"tatqa_{idx:03d}",
                file_path=txt_path,
                mime_type="text/plain",
                question=q_obj["question"],
                expected_answer=ans_str,
            )
        )

    manifest_path.write_text(
        json.dumps(
            [
                {
                    "item_id": it.item_id,
                    "file_path": str(it.file_path),
                    "question": it.question,
                    "expected_answer": it.expected_answer,
                }
                for it in items
            ],
            indent=2,
        )
    )
    return items


async def _prepare_docvqa(client: httpx.AsyncClient) -> list[BenchmarkItem]:
    dv_dir = BENCHMARK_DIR / "docvqa"
    dv_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = dv_dir / "manifest.json"
    if manifest_path.exists():
        raw = json.loads(manifest_path.read_text())
        return [
            BenchmarkItem(
                benchmark="DocVQA",
                item_id=r["item_id"],
                file_path=Path(r["file_path"]),
                mime_type="image/png",
                question=r["question"],
                expected_answer=r["expected_answer"],
            )
            for r in raw
        ]

    print("Fetching 24 DocVQA PNG samples from Hugging Face datasets-server...")
    api_url = (
        "https://datasets-server.huggingface.co/rows"
        "?dataset=nielsr/docvqa_1200_examples&config=default&split=test&offset=0&length=40"
    )
    resp = await client.get(api_url)
    resp.raise_for_status()
    rows = resp.json().get("rows", [])

    items: list[BenchmarkItem] = []
    for idx, wrapper in enumerate(rows):
        if len(items) >= 24:
            break
        row = wrapper.get("row", {})
        img_info = row.get("image") or {}
        img_url = img_info.get("src")
        query_obj = row.get("query") or {}
        question = query_obj.get("en") if isinstance(query_obj, dict) else str(query_obj)
        answers = row.get("answers") or []
        if not img_url or not question or not answers:
            continue

        png_path = dv_dir / f"docvqa_{idx:03d}.png"
        if not png_path.exists():
            img_resp = await client.get(img_url)
            img_resp.raise_for_status()
            img = Image.open(io.BytesIO(img_resp.content))
            img.save(png_path, format="PNG")

        items.append(
            BenchmarkItem(
                benchmark="DocVQA",
                item_id=f"docvqa_{idx:03d}",
                file_path=png_path,
                mime_type="image/png",
                question=question,
                expected_answer=str(answers[0]),
            )
        )

    manifest_path.write_text(
        json.dumps(
            [
                {
                    "item_id": it.item_id,
                    "file_path": str(it.file_path),
                    "question": it.question,
                    "expected_answer": it.expected_answer,
                }
                for it in items
            ],
            indent=2,
        )
    )
    return items


async def _ingest_benchmark_files(
    items: list[BenchmarkItem],
    *,
    tenant_id: uuid.UUID,
    session_factory,
    storage,
    embedder,
    llm,
    cache,
) -> dict[Path, str]:
    """Upload and index unique benchmark files through our real ingestion pipeline."""
    unique_files: dict[Path, str] = {}
    for it in items:
        unique_files[it.file_path] = it.mime_type

    file_to_doc_id: dict[Path, str] = {}
    settings = get_settings()

    for file_path, mime_type in unique_files.items():
        raw_bytes = file_path.read_bytes()
        validated = validate_upload(
            raw_bytes,
            file_path.name,
            max_size_bytes=settings.max_upload_size_mb * 1024 * 1024,
        )

        async with session_factory() as session:
            existing_ver = await session.scalar(
                select(DocumentVersion)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(
                    DocumentVersion.tenant_id == tenant_id,
                    DocumentVersion.content_hash == validated.content_hash,
                    Document.is_deleted.is_(False),
                )
            )
            if existing_ver:
                file_to_doc_id[file_path] = str(existing_ver.document_id)
                continue

            doc = Document(
                tenant_id=tenant_id,
                title=file_path.stem,
                filename=file_path.name,
                mime_type=validated.mime_type,
            )
            session.add(doc)
            await session.flush()

            storage_key = f"{tenant_id}/{doc.id}/v1/{file_path.name}"
            await storage.upload_bytes(storage_key, validated.data, validated.mime_type)

            ver = DocumentVersion(
                document_id=doc.id,
                tenant_id=tenant_id,
                version_number=1,
                content_hash=validated.content_hash,
                storage_key=storage_key,
                file_size_bytes=validated.size_bytes,
                status="pending",
            )
            session.add(ver)
            await session.flush()

            job = IngestionJob(
                tenant_id=tenant_id,
                document_id=doc.id,
                document_version_id=ver.id,
                status="queued",
            )
            session.add(job)
            await session.commit()
            job_id_str = str(job.id)
            doc_id_str = str(doc.id)

        ctx = {
            "session_factory": session_factory,
            "storage_service": storage,
            "embedding_provider": embedder,
            "llm_provider": llm,
            "cache_service": cache,
        }
        from arq.worker import Retry

        for attempt in range(1, 3):
            ctx["job_try"] = attempt
            try:
                status_str = await process_ingestion_job(ctx, job_id_str)
                break
            except Retry as exc:
                delay = exc.defer_score / 1000.0 if exc.defer_score else 10.0
                await asyncio.sleep(min(max(delay, 2.0), 30.0))
        else:
            status_str = "failed"
        print(f"  Ingested {file_path.name}: {status_str}")
        file_to_doc_id[file_path] = doc_id_str

    return file_to_doc_id


async def _judge_answer(
    llm,
    fast_model: str,
    question: str,
    expected: str,
    predicted: str,
    expected_abstain: bool,
) -> bool:
    if expected_abstain:
        return _check_numeric_or_span_match(predicted, expected, True)
    prompt = (
        "Compare the predicted answer to the reference answer. "
        "Reply ONLY with CORRECT or INCORRECT.\n\n"
        f"Question: {question}\n"
        f"Reference Answer: {expected}\n"
        f"Predicted Answer: {predicted}\n"
    )
    try:
        verdict = await llm.generate(
            [{"role": "user", "content": prompt}],
            model=fast_model,
            temperature=0.0,
            max_tokens=256,
        )
        return "CORRECT" in verdict.upper() and "INCORRECT" not in verdict.upper()
    except Exception:
        return _check_numeric_or_span_match(predicted, expected, False)


async def run_benchmarks(*, cleanup: bool = False) -> None:
    """Download subsets, ingest into isolated tenant, evaluate 45 QA items, and write report."""
    settings = get_settings()
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        fb_items = await _prepare_financebench(http_client)
        tq_items = await _prepare_tatqa(http_client)
        dv_items = await _prepare_docvqa(http_client)

    all_items = fb_items + tq_items + dv_items
    print(
        f"Loaded {len(all_items)} benchmark questions "
        f"(FinanceBench={len(fb_items)}, TAT-QA={len(tq_items)}, DocVQA={len(dv_items)})"
    )

    engine, session_factory = create_engine_and_sessionmaker()
    storage = get_storage_service()
    embedder = get_embedding_provider()
    reranker = get_rerank_provider()
    llm = get_llm_provider()
    cache = RedisCacheService(settings.redis_url)

    try:
        async with session_factory() as session:
            tenant = await session.scalar(
                select(Tenant).where(Tenant.slug == "industry-benchmark")
            )
            if not tenant:
                tenant = Tenant(name="Industry Benchmark", slug="industry-benchmark")
                session.add(tenant)
                await session.commit()
            tenant_id = tenant.id

        print("Ingesting benchmark documents into isolated 'industry-benchmark' tenant...")
        file_to_doc_id = await _ingest_benchmark_files(
            all_items,
            tenant_id=tenant_id,
            session_factory=session_factory,
            storage=storage,
            embedder=embedder,
            llm=llm,
            cache=cache,
        )
        for it in all_items:
            it.document_id = file_to_doc_id.get(it.file_path)

        results: list[ItemResult] = []
        print(f"Evaluating {len(all_items)} questions (Dense-Only vs Hybrid+Rerank + Generation)...")

        async with session_factory() as session:
            for idx, item in enumerate(all_items, start=1):
                t0 = time.perf_counter()

                # 1. Dense-only baseline retrieval (evidence-level)
                q_vecs = await embedder.embed_texts([item.question], task="retrieval.query")
                dense_rows = (
                    await session.execute(
                        select(Chunk.document_id, Chunk.content)
                        .join(Document, Document.id == Chunk.document_id)
                        .where(
                            Chunk.tenant_id == tenant_id,
                            Document.is_deleted.is_(False),
                            Chunk.document_version_id == Document.active_version_id,
                            Chunk.embedding.is_not(None),
                        )
                        .order_by(Chunk.embedding.cosine_distance(q_vecs[0]))
                        .limit(5)
                    )
                ).all()
                dense_hits = [
                    _is_evidence_hit(str(r[0]), str(r[1] or ""), item)
                    for r in dense_rows
                ]
                dense_r5 = 1.0 if any(dense_hits) else 0.0
                dense_mrr = (
                    1.0 / (dense_hits.index(True) + 1)
                    if any(dense_hits)
                    else 0.0
                )

                # 2. Hybrid + Reranker + Confidence Gate (evidence-level)
                gate = await retrieve_with_confidence_gate(
                    session,
                    tenant_id=tenant_id,
                    query=item.question,
                    embedder=embedder,
                    llm=llm,
                    reranker=reranker,
                    confidence_threshold=settings.rerank_confidence_threshold,
                    fast_model=settings.llm_fast_model,
                    top_k=5,
                )
                hybrid_hits = [
                    _is_evidence_hit(c.document_id, c.content, item)
                    for c in gate.chunks
                ]
                hybrid_r5 = 1.0 if any(hybrid_hits) else 0.0
                hybrid_mrr = (
                    1.0 / (hybrid_hits.index(True) + 1)
                    if any(hybrid_hits)
                    else 0.0
                )

                # 3. Generation + Deterministic Grounding Verification
                abstained = False
                grounding_verified = True
                if not gate.chunks or gate.low_confidence:
                    abstained = True
                    predicted = "I could not find high-confidence evidence in the indexed documents."
                else:
                    msgs = build_rag_messages(item.question, gate.chunks)
                    raw_ans = await llm.generate(msgs, temperature=0.1, max_tokens=512)
                    predicted = sanitize_markdown(raw_ans)
                    cits = validate_citations(predicted, gate.chunks)
                    cited_ids = {c["chunk_id"] for c in cits}
                    cited_chunks = [c for c in gate.chunks if c.chunk_id in cited_ids]
                    verif = verify_answer_grounding(predicted, cited_chunks)
                    grounding_verified = verif.grounding_verified

                latency_ms = (time.perf_counter() - t0) * 1000.0
                num_match = _check_numeric_or_span_match(
                    predicted, item.expected_answer, item.expected_abstain
                )
                judge_ok = await _judge_answer(
                    llm,
                    settings.llm_fast_model,
                    item.question,
                    item.expected_answer,
                    predicted,
                    item.expected_abstain,
                )

                diagnosis = ""
                if not judge_ok:
                    if hybrid_r5 == 0.0:
                        diagnosis = "Retrieval miss (target document not in top-5)"
                    elif abstained and not item.expected_abstain:
                        diagnosis = (
                            "Low-confidence abstention (rerank score below threshold)"
                            if item.benchmark != "DocVQA"
                            else "OCR / low-confidence scan caused rerank miss"
                        )
                    elif not grounding_verified:
                        diagnosis = "Generation / grounding mismatch"
                    else:
                        diagnosis = "Table/span extraction mismatch or phrasing difference"

                results.append(
                    ItemResult(
                        item=item,
                        dense_recall_5=dense_r5,
                        dense_mrr=dense_mrr,
                        hybrid_recall_5=hybrid_r5,
                        hybrid_mrr=hybrid_mrr,
                        predicted_answer=predicted,
                        numeric_match=num_match,
                        llm_judge_correct=judge_ok,
                        grounding_verified=grounding_verified,
                        abstained=abstained,
                        latency_ms=latency_ms,
                        failure_diagnosis=diagnosis,
                    )
                )
                print(
                    f"  [{idx}/{len(all_items)}] {item.benchmark} {item.item_id}: "
                    f"judge={judge_ok} grounded={grounding_verified} {latency_ms:.0f}ms"
                )
                await asyncio.sleep(1.0)

        # Build Markdown Report
        _write_report(results)
        print(f"Benchmark report written to {REPORT_PATH}")

        if cleanup:
            print("Cleaning up 'industry-benchmark' documents from Supabase & Upstash...")
            async with session_factory() as session:
                docs = (
                    await session.scalars(
                        select(Document).where(Document.tenant_id == tenant_id)
                    )
                ).all()
                for d in docs:
                    await hard_delete_document(
                        session,
                        tenant_id=tenant_id,
                        document_id=d.id,
                        storage=storage,
                        cache=cache,
                    )
    finally:
        await cache.close()
        await engine.dispose()


def _summarize(group: list[ItemResult]) -> dict[str, float]:
    n = len(group) or 1
    answerable = [r for r in group if not r.item.expected_abstain]
    ret_n = len(answerable) or 1
    latencies = sorted(r.latency_ms for r in group)
    p90_idx = min(len(latencies) - 1, math.ceil(0.90 * len(latencies)) - 1) if latencies else 0
    p95_idx = min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1) if latencies else 0
    return {
        "count": len(group),
        "dense_r5": sum(r.dense_recall_5 for r in answerable) / ret_n,
        "dense_mrr": sum(r.dense_mrr for r in answerable) / ret_n,
        "hybrid_r5": sum(r.hybrid_recall_5 for r in answerable) / ret_n,
        "hybrid_mrr": sum(r.hybrid_mrr for r in answerable) / ret_n,
        "numeric_match": sum(1 for r in group if r.numeric_match) / n,
        "llm_judge": sum(1 for r in group if r.llm_judge_correct) / n,
        "grounding_rate": sum(1 for r in group if r.grounding_verified) / n,
        "p50_ms": statistics.median(latencies) if latencies else 0.0,
        "p90_ms": latencies[p90_idx] if latencies else 0.0,
        "p95_ms": latencies[p95_idx] if latencies else 0.0,
    }


def _write_report(results: list[ItemResult]) -> None:
    settings = get_settings()
    lines = [
        "# Industry Benchmark Report",
        "",
        "## Methodology",
        "",
        (
            f"A **{len(results)}-question stratified evaluation** was executed across three industry "
            "benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and "
            "narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR "
            "with Gemini Vision fallback)—against PostgreSQL (`pgvector` + `tsvector`), Redis, "
            f"`{settings.embedding_model}`, `{settings.rerank_model}`, and `{settings.llm_model}`."
        ),
        "",
        "## Summary Metrics",
        "",
        "| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for name in ("FinanceBench", "TAT-QA", "DocVQA"):
        s = _summarize([r for r in results if r.item.benchmark == name])
        lines.append(
            f"| **{name}** | {s['count']} | {s['dense_r5']:.3f} | {s['dense_mrr']:.3f} | "
            f"{s['hybrid_r5']:.3f} | {s['hybrid_mrr']:.3f} | {s['numeric_match']:.1%} | "
            f"{s['llm_judge']:.1%} | {s['grounding_rate']:.1%} | {s['p50_ms']:.0f} ms | {s['p90_ms']:.0f} ms | {s['p95_ms']:.0f} ms |"
        )

    ov = _summarize(results)
    lines.append(
        f"| **Overall** | {ov['count']} | {ov['dense_r5']:.3f} | {ov['dense_mrr']:.3f} | "
        f"{ov['hybrid_r5']:.3f} | {ov['hybrid_mrr']:.3f} | {ov['numeric_match']:.1%} | "
        f"{ov['llm_judge']:.1%} | {ov['grounding_rate']:.1%} | {ov['p50_ms']:.0f} ms | {ov['p90_ms']:.0f} ms | {ov['p95_ms']:.0f} ms |"
    )

    failures = [r for r in results if not r.llm_judge_correct][:3]
    lines.extend(["", "## Top 3 Failure Cases & Root-Cause Diagnosis", ""])
    if not failures:
        lines.append("No failures recorded in this run.")
    else:
        for idx, f in enumerate(failures, start=1):
            lines.extend(
                [
                    f"### {idx}. [{f.item.benchmark}] `{f.item.item_id}`",
                    f"- **Question:** {f.item.question}",
                    f"- **Expected:** {f.item.expected_answer}",
                    f"- **Predicted:** {f.predicted_answer[:300]}",
                    f"- **Diagnosis:** {f.failure_diagnosis}",
                    "",
                ]
            )

    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup", action="store_true", help="Delete benchmark docs after run")
    args = parser.parse_args()
    asyncio.run(run_benchmarks(cleanup=args.cleanup))
