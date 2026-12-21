"""Deterministic number, currency, percentage, date, and identifier grounding verifier."""

import re
from dataclasses import dataclass

from app.services.retrieval import RetrievedChunk

_CHUNK_LABEL_PATTERN = re.compile(r"\[chunk_[^\]]+\]")
_CURRENCY_PATTERN = re.compile(r"[$€£¥]\s?\d+(?:[.,]\d+)?[KMBkmb]?")
_NUMBER_PCT_PATTERN = re.compile(r"\b\d+(?:[.,]\d+)?%?")
_DATE_PATTERN = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|Q[1-4]|FY\d{4})\b")
_CODE_PATTERN = re.compile(r"\b[A-Z]{2,}-\d+(?:-[A-Z0-9]+)?\b")


@dataclass(slots=True)
class GroundingVerificationResult:
    """Outcome of deterministic post-generation grounding verification."""

    grounding_verified: bool
    ungrounded_tokens: list[str]
    verified_numbers_count: int


def verify_answer_grounding(
    answer_text: str,
    cited_chunks: list[RetrievedChunk],
) -> GroundingVerificationResult:
    """Verify every number, currency, percentage, date, and code appears in cited chunks."""
    cleaned = _CHUNK_LABEL_PATTERN.sub("", answer_text)

    extracted: list[str] = []
    seen: set[str] = set()
    for pattern in (_CURRENCY_PATTERN, _DATE_PATTERN, _CODE_PATTERN, _NUMBER_PCT_PATTERN):
        for match in pattern.finditer(cleaned):
            tok = match.group(0).strip()
            if tok and tok not in seen:
                seen.add(tok)
                extracted.append(tok)

    if not extracted:
        return GroundingVerificationResult(
            grounding_verified=True,
            ungrounded_tokens=[],
            verified_numbers_count=0,
        )

    if not cited_chunks:
        return GroundingVerificationResult(
            grounding_verified=False,
            ungrounded_tokens=extracted,
            verified_numbers_count=0,
        )

    combined_context = " ".join(c.content for c in cited_chunks)
    normalized_context = combined_context.replace(",", "")

    ungrounded: list[str] = []
    verified_count = 0

    for tok in extracted:
        norm_tok = tok.replace(",", "")
        if tok in combined_context or norm_tok in normalized_context:
            verified_count += 1
        else:
            ungrounded.append(tok)

    return GroundingVerificationResult(
        grounding_verified=len(ungrounded) == 0,
        ungrounded_tokens=ungrounded,
        verified_numbers_count=verified_count,
    )
