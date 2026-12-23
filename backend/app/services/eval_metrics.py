# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Retrieval and abstention evaluation metrics (Recall@K, MRR, NDCG@K)."""

import math
from dataclasses import dataclass


@dataclass(slots=True)
class EvalQueryResult:
    """Per-query evaluation outcome."""

    query_id: str
    slice_name: str
    recall_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float
    abstained_correctly: bool | None


def recall_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int = 5) -> float:
    """Fraction of relevant items found in the top-K retrieved items."""
    if not relevant_ids:
        return 1.0
    top_k = set(retrieved_ids[:k])
    return len(top_k & relevant_ids) / len(relevant_ids)


def reciprocal_rank(retrieved_ids: list[str], relevant_ids: set[str]) -> float:
    """1 / rank of the first relevant item (1-indexed), or 0.0 if none found."""
    if not relevant_ids:
        return 1.0
    for idx, item_id in enumerate(retrieved_ids, start=1):
        if item_id in relevant_ids:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(retrieved_ids: list[str], relevant_ids: set[str], k: int = 5) -> float:
    """Binary-relevance Normalized Discounted Cumulative Gain at K."""
    if not relevant_ids:
        return 1.0
    dcg = 0.0
    for idx, item_id in enumerate(retrieved_ids[:k], start=1):
        if item_id in relevant_ids:
            dcg += 1.0 / math.log2(idx + 1)

    ideal_hits = min(len(relevant_ids), k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0
