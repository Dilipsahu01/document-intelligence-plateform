# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Export downvoted chat traces from message_feedback into golden_dataset.json schema."""

import asyncio
import json
import sys
from pathlib import Path
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.db.models import MessageFeedback
from app.db.session import create_engine_and_sessionmaker


async def export_downvoted_failures() -> list[dict]:
    """Fetch downvoted feedback rows and format them as golden-dataset candidates."""
    engine, session_factory = create_engine_and_sessionmaker()
    try:
        async with session_factory() as session:
            rows = (
                await session.scalars(
                    select(MessageFeedback)
                    .where(MessageFeedback.rating == "down")
                    .order_by(MessageFeedback.created_at.desc())
                )
            ).all()
            return [
                {
                    "id": f"fb_{str(r.id)[:8]}",
                    "slice": r.reason_code or "production_failure",
                    "query": r.rewritten_query or "",
                    "relevant_chunks": [],
                    "retrieved_chunk_ids": r.retrieved_chunk_ids,
                    "top_rerank_score": r.top_rerank_score,
                    "expected_abstain": False,
                }
                for r in rows
                if r.rewritten_query
            ]
    finally:
        await engine.dispose()


if __name__ == "__main__":
    items = asyncio.run(export_downvoted_failures())
    print(json.dumps({"exported_failures": items, "count": len(items)}, indent=2))
