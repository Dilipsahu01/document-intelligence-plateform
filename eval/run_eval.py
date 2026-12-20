"""CLI runner for the golden dataset retrieval & abstention evaluation gate."""

import argparse
import asyncio
import hashlib
import json
import sys
import uuid
from pathlib import Path
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.db.models import Chunk, Document, DocumentVersion, Tenant
from app.db.session import create_engine_and_sessionmaker
from app.services.eval_metrics import ndcg_at_k, recall_at_k, reciprocal_rank
from app.services.providers.embedding import get_embedding_provider
from app.services.providers.rerank import get_rerank_provider
from app.services.retrieval import hybrid_search


def deterministic_embedding(text: str, dim: int = 1024) -> list[float]:
    """Deterministic vector fallback when running offline CI evals without API keys."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [((digest[i % len(digest)] / 255.0) - 0.5) * 0.1 for i in range(dim)]


async def run_evaluation(
    dataset_path: Path,
    *,
    use_cloud: bool = False,
) -> dict:
    """Seed golden corpus, run retrieval + abstention checks, and return metrics."""
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    engine, session_factory = create_engine_and_sessionmaker()

    chunk_key_to_id: dict[str, str] = {}
    tenant_id: uuid.UUID | None = None

    embedder = get_embedding_provider() if use_cloud else None
    reranker = get_rerank_provider() if use_cloud else None

    try:
        async with session_factory() as session:
            tenant = Tenant(name="Eval Tenant", slug=f"eval-{uuid.uuid4().hex[:8]}")
            session.add(tenant)
            await session.flush()
            tenant_id = tenant.id

            all_chunk_texts: list[str] = []
            for doc_spec in dataset["corpus"]:
                for c_spec in doc_spec["chunks"]:
                    all_chunk_texts.append(c_spec["content"])

            if embedder is not None:
                chunk_vecs = []
                for start in range(0, len(all_chunk_texts), 16):
                    batch = all_chunk_texts[start : start + 16]
                    chunk_vecs.extend(
                        await embedder.embed_texts(batch, task="retrieval.passage")
                    )
            else:
                chunk_vecs = [deterministic_embedding(t) for t in all_chunk_texts]

            vec_iter = iter(chunk_vecs)

            for doc_spec in dataset["corpus"]:
                doc = Document(
                    tenant_id=tenant_id,
                    title=doc_spec["title"],
                    filename=doc_spec["filename"],
                    mime_type="application/pdf",
                )
                session.add(doc)
                await session.flush()

                ver = DocumentVersion(
                    document_id=doc.id,
                    tenant_id=tenant_id,
                    version_number=1,
                    content_hash=hashlib.sha256(doc_spec["doc_key"].encode()).hexdigest(),
                    storage_key=f"eval/{doc.id}/v1/{doc_spec['filename']}",
                    file_size_bytes=512,
                    status="indexed",
                )
                session.add(ver)
                await session.flush()
                doc.active_version_id = ver.id

                for idx, c_spec in enumerate(doc_spec["chunks"]):
                    chunk = Chunk(
                        tenant_id=tenant_id,
                        document_id=doc.id,
                        document_version_id=ver.id,
                        chunk_index=idx,
                        content=c_spec["content"],
                        content_hash=hashlib.sha256(c_spec["content"].encode()).hexdigest(),
                        page_number=c_spec["page_number"],
                        embedding=next(vec_iter),
                    )
                    session.add(chunk)
                    await session.flush()
                    chunk_key_to_id[c_spec["chunk_key"]] = str(chunk.id)

            await session.commit()

            query_texts = [q["query"] for q in dataset["queries"]]
            if embedder is not None:
                query_vecs = []
                for start in range(0, len(query_texts), 16):
                    batch = query_texts[start : start + 16]
                    query_vecs.extend(
                        await embedder.embed_texts(batch, task="retrieval.query")
                    )
            else:
                query_vecs = [deterministic_embedding(t) for t in query_texts]

            async def _eval_mode(mode: str) -> dict[str, float]:
                recalls: list[float] = []
                mrrs: list[float] = []
                ndcgs: list[float] = []
                abstention_checks: list[bool] = []

                for q, q_vec in zip(dataset["queries"], query_vecs):
                    if mode == "dense_only":
                        rows = (
                            await session.execute(
                                select(Chunk.id, Chunk.content)
                                .where(Chunk.tenant_id == tenant_id)
                                .order_by(Chunk.embedding.cosine_distance(q_vec))
                                .limit(5)
                            )
                        ).all()
                        retrieved_ids = [str(r[0]) for r in rows]
                        retrieved_contents = [r[1] for r in rows]
                    else:
                        results = await hybrid_search(
                            session,
                            tenant_id=tenant_id,
                            query=q["query"],
                            query_embedding=q_vec,
                            reranker=reranker,
                            top_k=5,
                        )
                        retrieved_ids = [r.chunk_id for r in results]
                        retrieved_contents = [r.content for r in results]

                    relevant_ids = {chunk_key_to_id[k] for k in q["relevant_chunks"]}

                    if q["expected_abstain"]:
                        abstained = not any(
                            token in " ".join(retrieved_contents)
                            for token in ("CEO", "Wi-Fi", "hackathon", "SKU-1111", "ERR-9999", "dividend")
                        )
                        abstention_checks.append(abstained)
                    else:
                        recalls.append(recall_at_k(retrieved_ids, relevant_ids, k=5))
                        mrrs.append(reciprocal_rank(retrieved_ids, relevant_ids))
                        ndcgs.append(ndcg_at_k(retrieved_ids, relevant_ids, k=5))

                return {
                    "recall_at_5": round(sum(recalls) / len(recalls), 4),
                    "mrr": round(sum(mrrs) / len(mrrs), 4),
                    "ndcg_at_5": round(sum(ndcgs) / len(ndcgs), 4),
                    "abstention_accuracy": round(
                        sum(abstention_checks) / len(abstention_checks), 4
                    ),
                }

            hybrid_metrics = await _eval_mode("hybrid_rerank")
            if use_cloud:
                dense_metrics = await _eval_mode("dense_only")
                return {"dense_only": dense_metrics, "hybrid_rerank": hybrid_metrics}
            return hybrid_metrics
    finally:
        if tenant_id is not None:
            async with session_factory() as session:
                t = await session.get(Tenant, tenant_id)
                if t:
                    await session.delete(t)
                    await session.commit()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cloud", action="store_true", help="Use live Jina Embeddings & Reranker")
    args = parser.parse_args()

    path = Path(__file__).resolve().parent / "golden_dataset.json"
    summary = asyncio.run(run_evaluation(path, use_cloud=args.cloud))
    print(json.dumps(summary, indent=2))

    gate = summary["hybrid_rerank"] if args.cloud else summary
    assert gate["recall_at_5"] >= 0.80, f"Recall@5 below gate: {gate['recall_at_5']}"
    assert gate["mrr"] >= 0.70, f"MRR below gate: {gate['mrr']}"
    assert gate["ndcg_at_5"] >= 0.75, f"NDCG@5 below gate: {gate['ndcg_at_5']}"
    assert gate["abstention_accuracy"] == 1.0, "Abstention check failed"
