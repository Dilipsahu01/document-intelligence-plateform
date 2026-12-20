"""Step 5 verification: Golden dataset retrieval & abstention regression gate."""

from pathlib import Path
import sys
import pytest

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL_DIR))

from run_eval import run_evaluation  # noqa: E402


@pytest.mark.asyncio
async def test_golden_dataset_regression_gate() -> None:
    """Enforce Recall@5, MRR, NDCG@5, and abstention thresholds on the golden set."""
    dataset_path = EVAL_DIR / "golden_dataset.json"
    metrics = await run_evaluation(dataset_path)

    assert metrics["recall_at_5"] >= 0.80
    assert metrics["mrr"] >= 0.60
    assert metrics["ndcg_at_5"] >= 0.70
    assert metrics["abstention_accuracy"] == 1.0
