# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Tiered multi-format document parser with OCR and Vision LLM fallback."""

import gc
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
import pymupdf
from docx import Document as DocxDocument
from PIL import Image, ImageFilter, ImageOps
import pytesseract

from app.services.providers.base import LLMProvider

_DEFAULT_LOW_MEMORY_LIMIT_MB = 512.0
_MEMORY_RESERVE_RATIO = 0.20  # Reserve 20% headroom before container OOM


def _get_container_memory_limit_mb() -> float:
    """Detect container cgroup memory limit (v2/v1) or host MemTotal in MB."""
    for cg_path in (
        Path("/sys/fs/cgroup/memory.max"),
        Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    ):
        try:
            if cg_path.exists():
                raw = cg_path.read_text().strip()
                if raw and raw != "max":
                    limit_bytes = int(raw)
                    # Ignore cgroup v1 'no limit' sentinel values (> 1 TB)
                    if 0 < limit_bytes < 1024**4:
                        return limit_bytes / (1024.0 * 1024.0)
        except Exception:
            pass

    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            for line in meminfo.read_text().splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return kb / 1024.0
    except Exception:
        pass

    return _DEFAULT_LOW_MEMORY_LIMIT_MB


def _get_process_rss_mb() -> float:
    """Return current process resident memory in MB on Linux, or 0.0 if unavailable."""
    try:
        status_path = Path("/proc/self/status")
        if status_path.exists():
            for line in status_path.read_text().splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return kb / 1024.0
    except Exception:
        pass
    return 0.0


def _enforce_memory_budget(reserve_ratio: float = _MEMORY_RESERVE_RATIO) -> None:
    """Abort parsing gracefully once RSS reaches (1 - reserve_ratio) of container memory."""
    total_mb = _get_container_memory_limit_mb()
    limit_mb = total_mb * (1.0 - reserve_ratio)
    rss = _get_process_rss_mb()
    if rss >= limit_mb:
        gc.collect()
        rss = _get_process_rss_mb()
        if rss >= limit_mb:
            raise MemoryError(
                f"Worker RSS ({rss:.0f} MB) reached {100 * (1.0 - reserve_ratio):.0f}% "
                f"of {total_mb:.0f} MB container budget; aborting before OOM."
            )


@dataclass(slots=True)
class ParsedBlock:
    """Canonical intermediate representation of an extracted document block."""

    text: str
    block_type: str  # "prose" | "table" | "ocr"
    page_number: int
    bbox: dict[str, float] | None = None
    confidence: float = 1.0
    used_ocr: bool = False
    low_confidence_scan: bool = False


@dataclass(slots=True)
class ParseResult:
    """Output of tiered document parsing."""

    blocks: list[ParsedBlock] = field(default_factory=list)
    page_count: int = 1
    used_ocr: bool = False


def _ocr_image_bytes(image_bytes: bytes, *, low_memory_mode: bool = False) -> tuple[str, float]:
    """Preprocess image (EXIF, grayscale, bounded upscale, autocontrast, sharpen) and run Tesseract OCR."""
    img = Image.open(io.BytesIO(image_bytes))
    try:
        img = ImageOps.exif_transpose(img)
        gray = ImageOps.grayscale(img)
        max_dim = 1200 if low_memory_mode else 2000
        if not low_memory_mode and gray.width < 1000 and max(gray.width, gray.height) * 2 <= 1800:
            gray = gray.resize(
                (gray.width * 2, gray.height * 2),
                resample=Image.Resampling.BICUBIC,
            )
        elif max(gray.width, gray.height) > max_dim:
            ratio = float(max_dim) / max(gray.width, gray.height)
            gray = gray.resize(
                (max(1, int(gray.width * ratio)), max(1, int(gray.height * ratio))),
                resample=Image.Resampling.BILINEAR,
            )
        gray = ImageOps.autocontrast(gray, cutoff=1)
        gray = gray.filter(ImageFilter.SHARPEN)
        data = pytesseract.image_to_data(
            gray,
            config="--psm 6",
            output_type=pytesseract.Output.DICT,
        )
        words = []
        confs = []
        for txt, conf in zip(data.get("text", []), data.get("conf", [])):
            cleaned = (txt or "").strip()
            if cleaned:
                words.append(cleaned)
                try:
                    c = float(conf)
                    if c >= 0:
                        confs.append(c / 100.0)
                except (TypeError, ValueError):
                    pass
        avg_conf = sum(confs) / len(confs) if confs else 0.0
        return " ".join(words), avg_conf
    except pytesseract.TesseractNotFoundError:
        return "", 0.0
    finally:
        img.close()


_VISION_OCR_PROMPT = (
    "Analyze this document page or image with exact fidelity for search indexing.\n"
    "Rules:\n"
    "- Printed text & forms: Preserve all names, roll/registration numbers, dates, percentages, and values verbatim.\n"
    "- Tables: Format as clean GitHub-style Markdown tables (| col | col |).\n"
    "- Charts, graphs, or plots: State the chart type, axes/labels, key trends, peaks/ranges, parameter relationships, "
    "and list all labeled diagnostic/numeric values verbatim.\n"
    "- Photos or scenes with little/no text: Concisely describe the visible subjects, objects, and setting.\n"
    "- Non-English labels: Preserve English verbatim and transcribe or translate non-English labels clearly without garbled symbols.\n"
    "- Do not invent unseen numbers."
)

_ALLOWED_NON_ASCII = set("₹°–—‘’“”•·±×÷≤≥≈%©®™")
_WEIRD_ASCII_CHARS = set("{}\\~^`\ufffd")
_MID_WORD_SYMBOL_RE = re.compile(r"\b[A-Za-z0-9]+[<>?+|\\{}\[\]~^]+[A-Za-z0-9]*")
_MIXED_CASE_ANOMALY_RE = re.compile(
    r"\b(?:[A-Z][a-z]+[A-Z]|[a-z]+[A-Z]|[A-Z]{2,}[a-z]+[A-Z])[a-zA-Z]*\b"
)


def _has_full_page_scan(page: pymupdf.Page, page_area: float) -> bool:
    """Detect scanned PDF pages with >70% full-page raster image coverage."""
    if page_area <= 0:
        return False
    try:
        for info in page.get_image_info(xrefs=False):
            bbox = info.get("bbox")
            if not bbox or len(bbox) != 4:
                continue
            ix0, iy0, ix1, iy1 = bbox
            img_area = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
            if (img_area / page_area) > 0.70:
                return True
    except Exception:
        return False
    return False


def _is_allowed_unicode_char(ch: str) -> bool:
    """Allow standard math, Greek, punctuation, and ligature Unicode blocks used in papers."""
    if ch in _ALLOWED_NON_ASCII:
        return True
    code = ord(ch)
    return (
        0x0370 <= code <= 0x03FF  # Greek & Coptic
        or 0x2000 <= code <= 0x209F  # General punctuation, super/subscripts
        or 0x2190 <= code <= 0x23FF  # Arrows, math operators, misc technical
        or 0x25A0 <= code <= 0x27BF  # Geometric shapes, dingbats
        or 0x2A00 <= code <= 0x2AFF  # Supplemental math operators
        or 0xFB00 <= code <= 0xFB06  # Typographic ligatures (fi, fl, etc.)
    )


def _is_noisy_text(text: str, ocr_conf: float | None = None) -> bool:
    """Detect garbled OCR or corrupted text layers without flagging math papers or tables."""
    if ocr_conf is not None and ocr_conf < 0.65:
        return True
    stripped = text.strip()
    if not stripped:
        return False

    non_space = [ch for ch in stripped if not ch.isspace() and ch not in "|-"]
    if not non_space:
        return False

    weird_count = sum(
        1
        for ch in non_space
        if ch in _WEIRD_ASCII_CHARS or (ord(ch) > 127 and not _is_allowed_unicode_char(ch))
    )
    if (weird_count / len(non_space)) > 0.03:
        return True

    if len(_MID_WORD_SYMBOL_RE.findall(stripped)) >= 2:
        return True

    tokens = [t.strip(".,:;()|[]") for t in stripped.split()]
    tokens = [t for t in tokens if t]
    if len(tokens) >= 15:
        mixed_case_count = len(_MIXED_CASE_ANOMALY_RE.findall(stripped))
        if mixed_case_count >= 5 and (mixed_case_count / len(tokens)) > 0.08:
            return True
    if len(tokens) >= 20:
        single_alpha = sum(
            1 for t in tokens if len(t) == 1 and t.isalpha() and t.lower() not in {"a", "i"}
        )
        if (single_alpha / len(tokens)) > 0.22:
            return True
    return False


async def _extract_image_region_block(
    img_bytes: bytes,
    mime_type: str,
    page_number: int,
    bbox: dict[str, float],
    min_ocr_chars: int = 20,
    llm_provider: LLMProvider | None = None,
    has_llm_key: bool = False,
    enable_vision_fallback: bool = False,
    emit_low_confidence_placeholder: bool = True,
    low_memory_mode: bool = False,
) -> ParsedBlock | None:
    """Run Tesseract OCR on an image region, falling back to cloud Vision when sparse or noisy."""
    if low_memory_mode and enable_vision_fallback and has_llm_key and llm_provider is not None:
        vision_text = await llm_provider.extract_image_text(
            img_bytes, mime_type=mime_type, prompt=_VISION_OCR_PROMPT
        )
        if vision_text.strip():
            return ParsedBlock(
                text=vision_text.strip(),
                block_type="ocr",
                page_number=page_number,
                bbox=bbox,
                confidence=0.9,
                used_ocr=True,
                low_confidence_scan=False,
            )

    ocr_text, ocr_conf = _ocr_image_bytes(img_bytes, low_memory_mode=low_memory_mode)
    has_enough_chars = len(ocr_text.strip()) >= min_ocr_chars
    noisy_or_low_conf = _is_noisy_text(ocr_text, ocr_conf)

    if has_enough_chars and not noisy_or_low_conf:
        return ParsedBlock(
            text=ocr_text.strip(),
            block_type="ocr",
            page_number=page_number,
            bbox=bbox,
            confidence=round(ocr_conf, 3),
            used_ocr=True,
            low_confidence_scan=False,
        )
    if enable_vision_fallback and has_llm_key and llm_provider is not None:
        vision_text = await llm_provider.extract_image_text(
            img_bytes, mime_type=mime_type, prompt=_VISION_OCR_PROMPT
        )
        if vision_text.strip():
            return ParsedBlock(
                text=vision_text.strip(),
                block_type="ocr",
                page_number=page_number,
                bbox=bbox,
                confidence=0.9,
                used_ocr=True,
                low_confidence_scan=False,
            )
    if has_enough_chars:
        return ParsedBlock(
            text=ocr_text.strip(),
            block_type="ocr",
            page_number=page_number,
            bbox=bbox,
            confidence=round(ocr_conf, 3),
            used_ocr=True,
            low_confidence_scan=True,
        )
    if not emit_low_confidence_placeholder:
        return None
    fallback_text = ocr_text.strip() or "[Low-confidence scan: no readable text extracted]"
    return ParsedBlock(
        text=fallback_text,
        block_type="ocr",
        page_number=page_number,
        bbox=bbox,
        confidence=round(ocr_conf, 3),
        used_ocr=True,
        low_confidence_scan=True,
    )


async def _parse_pdf(
    data: bytes,
    llm_provider: LLMProvider | None = None,
    has_llm_key: bool = False,
    enable_vision_fallback: bool = False,
    low_memory_mode: bool = False,
) -> ParseResult:
    doc = pymupdf.open(stream=data, filetype="pdf")
    blocks: list[ParsedBlock] = []
    used_ocr = False
    seen_xrefs: set[int] = set()
    extracted_figures = 0

    try:
        page_count = len(doc)
        for page_idx in range(page_count):
            if low_memory_mode:
                _enforce_memory_budget()
            page = doc[page_idx]
            page_num = page_idx + 1
            rect = page.rect
            width = rect.width or 1.0
            height = rect.height or 1.0
            page_text_chars = 0

            # 1. Extract structured tables via PyMuPDF find_tables()
            table_bboxes: list[tuple[float, float, float, float]] = []
            try:
                finder = page.find_tables()
                for tbl in finder.tables:
                    rows = tbl.extract()
                    if not rows:
                        continue
                    md_lines: list[str] = []
                    for r_idx, row in enumerate(rows):
                        cells = [
                            (str(c) if c is not None else "").strip().replace("\n", " ")
                            for c in row
                        ]
                        md_lines.append("| " + " | ".join(cells) + " |")
                        if r_idx == 0:
                            md_lines.append("| " + " | ".join(["---"] * len(cells)) + " |")
                    table_md = "\n".join(md_lines).strip()
                    if table_md:
                        tx0, ty0, tx1, ty1 = tbl.bbox
                        table_bboxes.append((tx0, ty0, tx1, ty1))
                        page_text_chars += len(table_md)
                        blocks.append(
                            ParsedBlock(
                                text=table_md,
                                block_type="table",
                                page_number=page_num,
                                bbox={
                                    "x0": round(tx0 / width, 4),
                                    "y0": round(ty0 / height, 4),
                                    "x1": round(tx1 / width, 4),
                                    "y1": round(ty1 / height, 4),
                                },
                                confidence=1.0,
                                used_ocr=False,
                            )
                        )
            except Exception:
                pass

            # 2. Extract prose blocks outside detected table regions, sorted in row-major reading order
            page_prose_blocks: list[ParsedBlock] = []
            text_dict = page.get_text("dict")
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                bx0, by0, bx1, by1 = block.get("bbox", (0, 0, width, height))
                cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
                if any(tx0 <= cx <= tx1 and ty0 <= cy <= ty1 for tx0, ty0, tx1, ty1 in table_bboxes):
                    continue
                lines_text = []
                for line in block.get("lines", []):
                    spans = [span.get("text", "") for span in line.get("spans", [])]
                    line_str = "".join(spans).strip()
                    if line_str:
                        lines_text.append(line_str)
                block_text = "\n".join(lines_text).strip()
                if not block_text:
                    continue
                page_text_chars += len(block_text)
                page_prose_blocks.append(
                    ParsedBlock(
                        text=block_text,
                        block_type="prose",
                        page_number=page_num,
                        bbox={
                            "x0": round(bx0 / width, 4),
                            "y0": round(by0 / height, 4),
                            "x1": round(bx1 / width, 4),
                            "y1": round(by1 / height, 4),
                        },
                        confidence=1.0,
                        used_ocr=False,
                    )
                )

            # Row-major sort (2% page-height buckets) keeps form labels paired with their values
            page_prose_blocks.sort(
                key=lambda b: (round((b.bbox or {}).get("y0", 0.0) * 50), (b.bbox or {}).get("x0", 0.0))
            )

            # Collect native table + prose blocks for this page first so we can check page-level noise
            page_native_blocks: list[ParsedBlock] = []
            # Native tables were already appended to blocks; move this page's tables into page_native_blocks
            while blocks and blocks[-1].page_number == page_num and blocks[-1].block_type == "table":
                page_native_blocks.append(blocks.pop())
            page_native_blocks.reverse()
            page_native_blocks.extend(page_prose_blocks)

            # Tier 2 / 3 fallback: if native text layer is sparse, render page and run OCR / Vision
            if page_text_chars < 40:
                blocks.extend(page_native_blocks)
                pix = page.get_pixmap(dpi=150 if low_memory_mode else 200)
                png_bytes = pix.tobytes("png")
                pix = None
                block = await _extract_image_region_block(
                    png_bytes,
                    mime_type="image/png",
                    page_number=page_num,
                    bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                    min_ocr_chars=20,
                    llm_provider=llm_provider,
                    has_llm_key=has_llm_key,
                    enable_vision_fallback=enable_vision_fallback,
                    emit_low_confidence_placeholder=True,
                    low_memory_mode=low_memory_mode,
                )
                if block is not None:
                    used_ocr = True
                    blocks.append(block)
            else:
                page_native_text = "\n".join(b.text for b in page_native_blocks)
                is_scan_page = _has_full_page_scan(page, width * height)
                replaced_by_vision = False
                if (
                    (is_scan_page or _is_noisy_text(page_native_text))
                    and enable_vision_fallback
                    and has_llm_key
                    and llm_provider is not None
                ):
                    vision_pix = page.get_pixmap(dpi=150 if low_memory_mode else 200)
                    vision_png = vision_pix.tobytes("png")
                    vision_pix = None
                    try:
                        vision_text = await llm_provider.extract_image_text(
                            vision_png, mime_type="image/png", prompt=_VISION_OCR_PROMPT
                        )
                    except Exception:
                        # Fall back to extracted native text when Vision API is unavailable/rejected
                        vision_text = ""
                    if vision_text.strip():
                        used_ocr = True
                        replaced_by_vision = True
                        blocks.append(
                            ParsedBlock(
                                text=vision_text.strip(),
                                block_type="ocr",
                                page_number=page_num,
                                bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                                confidence=0.9,
                                used_ocr=True,
                                low_confidence_scan=False,
                            )
                        )
                if not replaced_by_vision:
                    blocks.extend(page_native_blocks)
                    # Skip embedded-figure OCR subprocesses in 512MB low-memory mode (captions stay indexed)
                    if not low_memory_mode:
                        try:
                            img_infos = page.get_image_info(xrefs=True)
                        except Exception:
                            img_infos = []
                        for info in img_infos:
                            if extracted_figures >= 6:
                                break
                            xref = int(info.get("xref") or 0)
                            if xref <= 0 or xref in seen_xrefs:
                                continue
                            ibbox = info.get("bbox")
                            if not ibbox or len(ibbox) != 4:
                                continue
                            ix0, iy0, ix1, iy1 = ibbox
                            if (ix1 - ix0) < width * 0.15 or (iy1 - iy0) < height * 0.12:
                                continue
                            icx, icy = (ix0 + ix1) / 2.0, (iy0 + iy1) / 2.0
                            if any(tx0 <= icx <= tx1 and ty0 <= icy <= ty1 for tx0, ty0, tx1, ty1 in table_bboxes):
                                continue
                            seen_xrefs.add(xref)
                            try:
                                clip = pymupdf.Rect(ix0, iy0, ix1, iy1) & rect
                                if clip.is_empty:
                                    continue
                                fig_pix = page.get_pixmap(clip=clip, dpi=150)
                                region_png = fig_pix.tobytes("png")
                                fig_pix = None
                                extracted_figures += 1
                            except Exception:
                                continue
                            region_block = await _extract_image_region_block(
                                region_png,
                                mime_type="image/png",
                                page_number=page_num,
                                bbox={
                                    "x0": round(clip.x0 / width, 4),
                                    "y0": round(clip.y0 / height, 4),
                                    "x1": round(clip.x1 / width, 4),
                                    "y1": round(clip.y1 / height, 4),
                                },
                                min_ocr_chars=20,
                                llm_provider=llm_provider,
                                has_llm_key=has_llm_key,
                                enable_vision_fallback=enable_vision_fallback,
                                emit_low_confidence_placeholder=False,
                            )
                            if region_block is not None:
                                used_ocr = True
                                blocks.append(region_block)

            # Release PyMuPDF C-heap caches after each page to stay under 512MB RAM
            try:
                pymupdf.TOOLS.store_shrink(100)
            except Exception:
                pass
            gc.collect()
    finally:
        doc.close()

    return ParseResult(blocks=blocks, page_count=page_count, used_ocr=used_ocr)


def _parse_docx(data: bytes) -> ParseResult:
    doc = DocxDocument(io.BytesIO(data))
    blocks: list[ParsedBlock] = []

    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            blocks.append(ParsedBlock(text=text, block_type="prose", page_number=1))

    for table in doc.tables:
        rows_md: list[str] = []
        for idx, row in enumerate(table.rows):
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            rows_md.append("| " + " | ".join(cells) + " |")
            if idx == 0:
                rows_md.append("| " + " | ".join(["---"] * len(cells)) + " |")
        if rows_md:
            blocks.append(
                ParsedBlock(
                    text="\n".join(rows_md),
                    block_type="table",
                    page_number=1,
                )
            )

    return ParseResult(blocks=blocks, page_count=1, used_ocr=False)


def _parse_txt(data: bytes) -> ParseResult:
    text = ""
    for encoding in ("utf-8", "utf-16", "windows-1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    blocks: list[ParsedBlock] = []
    for para in text.split("\n\n"):
        cleaned = para.strip()
        if not cleaned:
            continue
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        pipe_lines = sum(1 for ln in lines if ln.startswith("|") and ln.endswith("|"))
        b_type = "table" if lines and pipe_lines >= max(2, len(lines) // 2) else "prose"
        blocks.append(ParsedBlock(text=cleaned, block_type=b_type, page_number=1))
    return ParseResult(blocks=blocks, page_count=1, used_ocr=False)


async def _parse_image(
    data: bytes,
    mime_type: str,
    llm_provider: LLMProvider | None = None,
    has_llm_key: bool = False,
    enable_vision_fallback: bool = False,
    low_memory_mode: bool = False,
) -> ParseResult:
    # In 512MB low-memory mode, call cloud Vision directly to avoid 300MB Tesseract subprocess spikes
    if low_memory_mode and enable_vision_fallback and has_llm_key and llm_provider is not None:
        vision_text = await llm_provider.extract_image_text(
            data, mime_type=mime_type, prompt=_VISION_OCR_PROMPT
        )
        if vision_text.strip():
            return ParseResult(
                blocks=[
                    ParsedBlock(
                        text=vision_text.strip(),
                        block_type="ocr",
                        page_number=1,
                        bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                        confidence=0.9,
                        used_ocr=True,
                        low_confidence_scan=False,
                    )
                ],
                page_count=1,
                used_ocr=True,
            )

    block = await _extract_image_region_block(
        data,
        mime_type=mime_type,
        page_number=1,
        bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
        min_ocr_chars=15,
        llm_provider=llm_provider,
        has_llm_key=has_llm_key,
        enable_vision_fallback=enable_vision_fallback,
        emit_low_confidence_placeholder=True,
        low_memory_mode=low_memory_mode,
    )
    blocks = [block] if block is not None else []
    return ParseResult(blocks=blocks, page_count=1, used_ocr=True)


async def parse_document(
    data: bytes,
    mime_type: str,
    *,
    llm_provider: LLMProvider | None = None,
    has_llm_key: bool = False,
    enable_vision_fallback: bool = False,
    low_memory_mode: bool = False,
) -> ParseResult:
    """Route a validated document to the appropriate tiered parser."""
    if mime_type == "application/pdf":
        return await _parse_pdf(
            data,
            llm_provider=llm_provider,
            has_llm_key=has_llm_key,
            enable_vision_fallback=enable_vision_fallback,
            low_memory_mode=low_memory_mode,
        )
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return _parse_docx(data)
    if mime_type == "text/plain":
        return _parse_txt(data)
    if mime_type.startswith("image/"):
        return await _parse_image(
            data,
            mime_type,
            llm_provider=llm_provider,
            has_llm_key=has_llm_key,
            enable_vision_fallback=enable_vision_fallback,
            low_memory_mode=low_memory_mode,
        )
    raise ValueError(f"Unsupported MIME type for parsing: {mime_type}")
