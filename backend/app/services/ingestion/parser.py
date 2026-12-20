"""Tiered multi-format document parser with OCR and Vision LLM fallback."""

import io
from dataclasses import dataclass, field
import pymupdf
from docx import Document as DocxDocument
from PIL import Image, ImageFilter, ImageOps
import pytesseract

from app.services.providers.base import LLMProvider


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


def _ocr_image_bytes(image_bytes: bytes) -> tuple[str, float]:
    """Preprocess image (EXIF, grayscale, 2x upscale, autocontrast, sharpen) and run Tesseract OCR."""
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)
    gray = ImageOps.grayscale(img)
    if gray.width < 1500:
        scale = 2
        gray = gray.resize(
            (gray.width * scale, gray.height * scale),
            resample=Image.Resampling.BICUBIC,
        )
    gray = ImageOps.autocontrast(gray, cutoff=1)
    gray = gray.filter(ImageFilter.SHARPEN)
    try:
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


async def _parse_pdf(
    data: bytes,
    llm_provider: LLMProvider | None = None,
    has_llm_key: bool = False,
    enable_vision_fallback: bool = False,
) -> ParseResult:
    doc = pymupdf.open(stream=data, filetype="pdf")
    blocks: list[ParsedBlock] = []
    used_ocr = False

    try:
        page_count = len(doc)
        for page_idx in range(page_count):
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

            # 2. Extract prose blocks outside detected table regions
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
                blocks.append(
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

            # Tier 2 / 3 fallback: if native text layer is sparse, render page and run OCR / Vision
            if page_text_chars < 40:
                pix = page.get_pixmap(dpi=200)
                png_bytes = pix.tobytes("png")
                ocr_text, ocr_conf = _ocr_image_bytes(png_bytes)
                if len(ocr_text.strip()) >= 20:
                    used_ocr = True
                    blocks.append(
                        ParsedBlock(
                            text=ocr_text.strip(),
                            block_type="ocr",
                            page_number=page_num,
                            bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                            confidence=round(ocr_conf, 3),
                            used_ocr=True,
                        )
                    )
                elif enable_vision_fallback and has_llm_key and llm_provider is not None:
                    used_ocr = True
                    vision_text = await llm_provider.extract_image_text(
                        png_bytes, mime_type="image/png"
                    )
                    if vision_text.strip():
                        blocks.append(
                            ParsedBlock(
                                text=vision_text.strip(),
                                block_type="ocr",
                                page_number=page_num,
                                bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                                confidence=0.85,
                                used_ocr=True,
                                low_confidence_scan=False,
                            )
                        )
                else:
                    used_ocr = True
                    fallback_text = ocr_text.strip() or "[Low-confidence scan: no readable text extracted]"
                    blocks.append(
                        ParsedBlock(
                            text=fallback_text,
                            block_type="ocr",
                            page_number=page_num,
                            bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                            confidence=round(ocr_conf, 3),
                            used_ocr=True,
                            low_confidence_scan=True,
                        )
                    )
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
) -> ParseResult:
    ocr_text, ocr_conf = _ocr_image_bytes(data)
    blocks: list[ParsedBlock] = []
    if len(ocr_text.strip()) >= 15:
        blocks.append(
            ParsedBlock(
                text=ocr_text.strip(),
                block_type="ocr",
                page_number=1,
                bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                confidence=round(ocr_conf, 3),
                used_ocr=True,
                low_confidence_scan=False,
            )
        )
    elif enable_vision_fallback and has_llm_key and llm_provider is not None:
        vision_text = await llm_provider.extract_image_text(data, mime_type=mime_type)
        if vision_text.strip():
            blocks.append(
                ParsedBlock(
                    text=vision_text.strip(),
                    block_type="ocr",
                    page_number=1,
                    bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                    confidence=0.85,
                    used_ocr=True,
                    low_confidence_scan=False,
                )
            )
    else:
        fallback_text = ocr_text.strip() or "[Low-confidence scan: no readable text extracted]"
        blocks.append(
            ParsedBlock(
                text=fallback_text,
                block_type="ocr",
                page_number=1,
                bbox={"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0},
                confidence=round(ocr_conf, 3),
                used_ocr=True,
                low_confidence_scan=True,
            )
        )
    return ParseResult(blocks=blocks, page_count=1, used_ocr=True)


async def parse_document(
    data: bytes,
    mime_type: str,
    *,
    llm_provider: LLMProvider | None = None,
    has_llm_key: bool = False,
    enable_vision_fallback: bool = False,
) -> ParseResult:
    """Route a validated document to the appropriate tiered parser."""
    if mime_type == "application/pdf":
        return await _parse_pdf(
            data,
            llm_provider=llm_provider,
            has_llm_key=has_llm_key,
            enable_vision_fallback=enable_vision_fallback,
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
        )
    raise ValueError(f"Unsupported MIME type for parsing: {mime_type}")
