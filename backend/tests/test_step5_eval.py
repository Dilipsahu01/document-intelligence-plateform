# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Step 5 verification: Public benchmark schema, scoring edge cases, and aggregation invariants."""

import json
from pathlib import Path
import sys
import pytest

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL_DIR))

from run_industry_benchmarks import (  # noqa: E402
    BenchmarkItem,
    ItemResult,
    _check_numeric_or_span_match,
    _normalize_text,
    _summarize,
)


def _make_result(
    idx: int,
    *,
    dense_r5: float = 1.0,
    dense_mrr: float = 1.0,
    hybrid_r5: float = 1.0,
    hybrid_mrr: float = 1.0,
    numeric_match: bool = True,
    llm_judge_correct: bool = True,
    grounding_verified: bool = True,
    abstained: bool = False,
    latency_ms: float = 1000.0,
) -> ItemResult:
    item = BenchmarkItem(
        benchmark="FinanceBench",
        item_id=f"fb_{idx}",
        file_path=Path(f"doc_{idx}.pdf"),
        mime_type="application/pdf",
        question=f"Question {idx}?",
        expected_answer="$4.2M",
    )
    return ItemResult(
        item=item,
        dense_recall_5=dense_r5,
        dense_mrr=dense_mrr,
        hybrid_recall_5=hybrid_r5,
        hybrid_mrr=hybrid_mrr,
        predicted_answer="$4.2M [chunk_0]",
        numeric_match=numeric_match,
        llm_judge_correct=llm_judge_correct,
        grounding_verified=grounding_verified,
        abstained=abstained,
        latency_ms=latency_ms,
    )


@pytest.mark.parametrize(
    ("predicted", "expected", "expected_abstain", "want"),
    [
        ("Revenue reached $4.2M in Q3 [chunk_0].", "$4.2M", False, True),
        ("Total was 1,250.50 units.", "1,250.50", False, True),
        ("Operating margin was 24.5%.", "24.5%", False, True),
        ("Revenue was $9.9M.", "$4.2M", False, False),
        (
            "I could not find high-confidence evidence in your indexed documents.",
            "",
            True,
            True,
        ),
        ("Revenue was $4.2M.", "", True, False),
    ],
)
def test_numeric_span_and_abstention_matching(
    predicted: str, expected: str, expected_abstain: bool, want: bool
) -> None:
    """Verify normalization, exact/numeric matching, and abstention detection."""
    assert _normalize_text(" $1,250.50 ") == "$1 250.50"
    assert _check_numeric_or_span_match(predicted, expected, expected_abstain) is want


def test_summarize_empty_and_percentile_invariants() -> None:
    """Verify empty input safety and percentile/rate aggregation invariants."""
    empty = _summarize([])
    assert empty["count"] == 0
    assert empty["p50_ms"] == 0.0
    assert empty["p90_ms"] == 0.0
    assert empty["p95_ms"] == 0.0

    results = [
        _make_result(i, dense_mrr=0.5, hybrid_mrr=1.0, numeric_match=(i % 2 == 0), latency_ms=float(i * 100))
        for i in range(1, 11)
    ]
    summary = _summarize(results)
    assert summary["count"] == 10
    assert summary["dense_mrr"] == pytest.approx(0.5)
    assert summary["hybrid_mrr"] == pytest.approx(1.0)
    assert summary["numeric_match"] == pytest.approx(0.5)
    assert summary["p50_ms"] <= summary["p90_ms"] <= summary["p95_ms"]


def test_local_public_benchmark_manifests_schema() -> None:
    """Validate local public benchmark manifest JSON schemas when downloaded."""
    benchmarks_dir = EVAL_DIR / "benchmarks"
    if not benchmarks_dir.exists():
        pytest.skip("Public benchmark files are git-ignored and not downloaded in CI.")

    manifests = list(benchmarks_dir.glob("*/manifest.json"))
    if not manifests:
        pytest.skip("No benchmark manifests found locally.")

    for manifest_path in manifests:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert isinstance(data, list) and len(data) > 0, f"Empty manifest: {manifest_path}"
        for entry in data:
            assert "question" in entry and isinstance(entry["question"], str)
            assert "expected_answer" in entry
            assert "file" in entry or "file_path" in entry
