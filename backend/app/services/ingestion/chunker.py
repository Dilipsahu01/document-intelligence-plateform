# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Structure-aware chunker preserving tables, provenance, and chunk hashes."""

import hashlib
import re
from dataclasses import dataclass, field

from app.services.ingestion.parser import ParsedBlock

_CONTROL_CHARS_RE = re.compile(r"[\u200b-\u200d\ufeff\x00-\x08\x0b\x0c\x0e-\x1f]")
_HYPHEN_LINEBREAK_RE = re.compile(r"([A-Za-z])-\s*\n\s*([A-Za-z])")
_HORIZONTAL_SPACES_RE = re.compile(r"[ \t\r\f\v]+")


def _clean_extracted_text(text: str, *, is_table: bool = False) -> str:
    """Safely normalize extracted PDF/OCR text without mutating names, numbers, or SKUs."""
    cleaned = _CONTROL_CHARS_RE.sub("", text)
    if not is_table:
        cleaned = _HYPHEN_LINEBREAK_RE.sub(r"\1\2", cleaned)
    lines = [_HORIZONTAL_SPACES_RE.sub(" ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


@dataclass(slots=True)
class ChunkCandidate:
    """Prepared chunk ready for embedding and database insertion."""

    chunk_index: int
    content: str
    content_hash: str
    page_number: int
    bbox: dict[str, float] | None
    metadata: dict = field(default_factory=dict)


def _hash_text(text: str) -> str:
    normalized = " ".join(text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _split_with_overlap(text: str, max_chars: int = 800, overlap: int = 120) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            # Prefer breaking on newline or sentence/word boundary
            for sep in ("\n", ". ", " "):
                pos = text.rfind(sep, start + max_chars // 2, end)
                if pos != -1:
                    end = pos + len(sep)
                    break
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def _split_table_preserving_headers(table_text: str, max_chars: int = 1600) -> list[str]:
    """Split oversized Markdown tables by row while repeating header + separator."""
    if len(table_text) <= max_chars:
        return [table_text]
    lines = [ln for ln in table_text.splitlines() if ln.strip()]
    if len(lines) <= 3 or not lines[0].lstrip().startswith("|"):
        return _split_with_overlap(table_text, max_chars=max_chars, overlap=120)

    header = lines[:2] if len(lines) >= 2 and "---" in lines[1] else lines[:1]
    header_block = "\n".join(header)
    data_rows = lines[len(header) :]

    chunks: list[str] = []
    current_rows: list[str] = []
    current_len = len(header_block)

    for row in data_rows:
        if current_rows and current_len + len(row) + 1 > max_chars:
            chunks.append(header_block + "\n" + "\n".join(current_rows))
            current_rows = []
            current_len = len(header_block)
        current_rows.append(row)
        current_len += len(row) + 1

    if current_rows:
        chunks.append(header_block + "\n" + "\n".join(current_rows))
    return chunks or [table_text]


def chunk_blocks(
    blocks: list[ParsedBlock],
    *,
    document_title: str,
    max_chars: int = 800,
    overlap: int = 120,
) -> list[ChunkCandidate]:
    """Convert parsed blocks into structure-aware chunks, coalescing small same-page blocks."""
    candidates: list[ChunkCandidate] = []
    idx = 0

    # Coalesce consecutive prose/ocr blocks on the same page up to max_chars
    coalesced: list[ParsedBlock] = []
    for block in blocks:
        text = _clean_extracted_text(block.text, is_table=(block.block_type == "table"))
        if not text:
            continue
        if (
            coalesced
            and block.block_type != "table"
            and coalesced[-1].block_type == block.block_type
            and coalesced[-1].page_number == block.page_number
            and len(coalesced[-1].text) + len(text) + 1 <= max_chars
        ):
            prev = coalesced[-1]
            sep = " " if len(text) <= 40 or len(prev.text.splitlines()[-1]) <= 40 else "\n"
            prev.text = prev.text + sep + text
            prev.low_confidence_scan = prev.low_confidence_scan or block.low_confidence_scan
        else:
            coalesced.append(
                ParsedBlock(
                    text=text,
                    block_type=block.block_type,
                    page_number=block.page_number,
                    bbox=block.bbox,
                    confidence=block.confidence,
                    used_ocr=block.used_ocr,
                    low_confidence_scan=block.low_confidence_scan,
                )
            )

    for block in coalesced:
        text = block.text.strip()
        if not text:
            continue

        # Keep tables atomic up to 2*max_chars, or split with header propagation
        if block.block_type == "table":
            pieces = _split_table_preserving_headers(text, max_chars=max_chars * 2)
        else:
            pieces = _split_with_overlap(text, max_chars=max_chars, overlap=overlap)

        for piece in pieces:
            content = f"[{document_title} | p.{block.page_number}]\n{piece}"
            candidates.append(
                ChunkCandidate(
                    chunk_index=idx,
                    content=content,
                    content_hash=_hash_text(content),
                    page_number=block.page_number,
                    bbox=block.bbox,
                    metadata={
                        "block_type": block.block_type,
                        "confidence": block.confidence,
                        "used_ocr": block.used_ocr,
                        "low_confidence_scan": block.low_confidence_scan,
                    },
                )
            )
            idx += 1

    return candidates
