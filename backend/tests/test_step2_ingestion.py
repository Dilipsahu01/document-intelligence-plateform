"""Step 2 verification: upload validation, MinIO storage, ARQ enqueue, parsing, and worker."""

import io
import uuid
import pymupdf
from docx import Document as DocxDocument
import httpx
from httpx import ASGITransport
import pytest
from sqlalchemy import select

from PIL import Image
from app.db.models import Chunk, Document, DocumentVersion, IngestionJob, Tenant
from app.db.session import create_engine_and_sessionmaker
from app.main import app
from app.services.ingestion.chunker import chunk_blocks
from app.services.ingestion.parser import parse_document
from app.services.providers.base import EmbeddingProvider, LLMProvider
from app.services.storage import get_storage_service
from app.worker import process_ingestion_job


class CountingFakeEmbedder(EmbeddingProvider):
    """Deterministic 1024-dim embedder that tracks how many texts were embedded."""

    def __init__(self) -> None:
        self.embedded_texts: list[str] = []

    async def embed_texts(
        self, texts: list[str], *, task: str = "retrieval.passage"
    ) -> list[list[float]]:
        self.embedded_texts.extend(texts)
        return [[0.05] * 1024 for _ in texts]


def _make_pdf_bytes(paragraphs: list[str]) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for p in paragraphs:
        page.insert_text((72, y), p, fontsize=12)
        y += 30
    buf = doc.tobytes()
    doc.close()
    return buf


def _make_docx_bytes() -> bytes:
    doc = DocxDocument()
    doc.add_paragraph("Annual compliance summary for global operations.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Region"
    table.cell(0, 1).text = "Revenue"
    table.cell(1, 0).text = "APAC"
    table.cell(1, 1).text = "$4.2M"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_docx_and_txt_parsers() -> None:
    """Verify DOCX table extraction and TXT decoding."""
    docx_res = await parse_document(
        _make_docx_bytes(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert any(b.block_type == "prose" and "compliance" in b.text for b in docx_res.blocks)
    assert any(b.block_type == "table" and "| Region | Revenue |" in b.text for b in docx_res.blocks)

    txt_res = await parse_document(b"First paragraph.\n\nSecond paragraph.", "text/plain")
    assert len(txt_res.blocks) == 2

    # Markdown table detection + header preservation when splitting large tables
    rows = "\n".join(f"| Row {i} | ${i * 10}M | +{i}% |" for i in range(1, 60))
    md_table = f"| Region | Revenue | Growth |\n| --- | --- | --- |\n{rows}\n\nSummary prose."
    tbl_res = await parse_document(md_table.encode("utf-8"), "text/plain")
    assert tbl_res.blocks[0].block_type == "table"
    assert tbl_res.blocks[1].block_type == "prose"

    chunks = chunk_blocks(tbl_res.blocks, document_title="TableDoc", max_chars=250)
    table_chunks = [c for c in chunks if c.metadata["block_type"] == "table"]
    assert len(table_chunks) >= 2
    assert all("| Region | Revenue | Growth |" in c.content for c in table_chunks)


@pytest.mark.asyncio
async def test_low_text_png_graceful_fallback_without_vision() -> None:
    """Verify low-text PNG marks low_confidence_scan=True instead of calling Vision LLM."""

    class NeverCallVisionLLM(LLMProvider):
        async def generate(self, messages, *, model=None, temperature=0.2, max_tokens=1024):
            return ""

        async def stream(self, messages, *, model=None, temperature=0.2, max_tokens=1024):
            yield ""

        async def extract_image_text(self, image_bytes, mime_type="image/png", prompt=""):
            raise AssertionError("Vision LLM should not be called when disabled")

    img = Image.new("RGB", (64, 64), color=(240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    res = await parse_document(
        buf.getvalue(),
        "image/png",
        llm_provider=NeverCallVisionLLM(),
        has_llm_key=True,
        enable_vision_fallback=False,
    )
    assert len(res.blocks) == 1
    assert res.blocks[0].low_confidence_scan is True
    assert res.blocks[0].used_ocr is True


@pytest.mark.asyncio
async def test_upload_dedup_minio_and_worker_chunk_hash_reuse() -> None:
    """Verify upload -> MinIO -> ARQ -> worker -> v2 chunk-hash embedding reuse."""
    tenant_slug = f"test-tenant-{uuid.uuid4().hex[:8]}"
    engine, session_factory = create_engine_and_sessionmaker()
    storage = get_storage_service()
    embedder = CountingFakeEmbedder()

    async with session_factory() as session:
        tenant = Tenant(name="Test Tenant", slug=tenant_slug)
        session.add(tenant)
        await session.commit()
        tenant_id = tenant.id

    try:
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Magic-byte mismatch rejection (plain text disguised as .pdf)
            bad_res = await client.post(
                "/api/documents/upload",
                headers={"X-Tenant-ID": str(tenant_id)},
                files={"file": ("evil.pdf", b"not actually a pdf file", "application/pdf")},
            )
            assert bad_res.status_code == 400

            # 2. Upload valid v1 PDF
            pdf_v1 = _make_pdf_bytes(
                ["Section 1: APAC revenue reached $4.2M in Q3 2026."]
            )
            up1 = await client.post(
                "/api/documents/upload",
                headers={"X-Tenant-ID": str(tenant_id)},
                files={"file": ("report.pdf", pdf_v1, "application/pdf")},
                data={"title": "Q3 Report"},
            )
            assert up1.status_code == 202
            body1 = up1.json()
            assert body1["deduplicated"] is False
            assert body1["version_number"] == 1
            doc_id = body1["document_id"]
            v1_id = body1["document_version_id"]
            job1_id = body1["job_id"]

            # 3. Duplicate upload returns deduplicated=True
            dup = await client.post(
                "/api/documents/upload",
                headers={"X-Tenant-ID": str(tenant_id)},
                files={"file": ("report.pdf", pdf_v1, "application/pdf")},
            )
            assert dup.status_code == 200
            assert dup.json()["deduplicated"] is True
            assert dup.json()["document_version_id"] == v1_id

            # 4. Run worker on v1 job
            ctx = {
                "session_factory": session_factory,
                "storage_service": storage,
                "embedding_provider": embedder,
            }
            res1 = await process_ingestion_job(ctx, job1_id)
            assert res1 == "indexed"
            assert len(embedder.embedded_texts) == 1

            # Verify job status endpoint
            job_res = await client.get(
                f"/api/documents/jobs/{job1_id}",
                headers={"X-Tenant-ID": str(tenant_id)},
            )
            assert job_res.status_code == 200
            assert job_res.json()["status"] == "indexed"

            # 5. Upload v2 of the same document with 1 unchanged block + 1 new block
            pdf_v2 = _make_pdf_bytes(
                [
                    "Section 1: APAC revenue reached $4.2M in Q3 2026.",
                    "Section 2: EMEA operating margin improved by 300 bps.",
                ]
            )
            up2 = await client.post(
                "/api/documents/upload",
                headers={"X-Tenant-ID": str(tenant_id)},
                files={"file": ("report_v2.pdf", pdf_v2, "application/pdf")},
                data={"document_id": doc_id},
            )
            assert up2.status_code == 202
            body2 = up2.json()
            assert body2["version_number"] == 2
            job2_id = body2["job_id"]

            embed_count_before_v2 = len(embedder.embedded_texts)
            res2 = await process_ingestion_job(ctx, job2_id)
            assert res2 == "indexed"
            # Only the 1 NEW chunk should be embedded; Section 1 chunk hash is reused!
            assert len(embedder.embedded_texts) == embed_count_before_v2 + 1

            async with session_factory() as session:
                doc = await session.get(Document, uuid.UUID(doc_id))
                assert doc is not None
                assert str(doc.active_version_id) == body2["document_version_id"]

                v2_chunks = (
                    await session.scalars(
                        select(Chunk).where(
                            Chunk.document_version_id == uuid.UUID(body2["document_version_id"])
                        )
                    )
                ).all()
                assert len(v2_chunks) == 2
    finally:
        async with session_factory() as session:
            t = await session.get(Tenant, tenant_id)
            if t:
                await session.delete(t)
                await session.commit()
        await engine.dispose()
