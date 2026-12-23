# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Magic-byte file validation and SHA-256 content hashing."""

import hashlib
from dataclasses import dataclass
import magic

ALLOWED_MIME_TYPES: dict[str, set[str]] = {
    "application/pdf": {".pdf"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {".docx"},
    "text/plain": {".txt", ".md", ".csv"},
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/webp": {".webp"},
}


class FileValidationError(ValueError):
    """Raised when an uploaded file fails size, magic-byte, or type checks."""


@dataclass(slots=True)
class ValidatedFile:
    """Result of validating an uploaded file."""

    filename: str
    mime_type: str
    content_hash: str
    size_bytes: int
    data: bytes


def validate_upload(
    data: bytes,
    filename: str,
    *,
    max_size_bytes: int,
) -> ValidatedFile:
    """Validate file size, magic bytes, and extension consistency, then hash content."""
    if not data:
        raise FileValidationError("Uploaded file is empty.")

    size_bytes = len(data)
    if size_bytes > max_size_bytes:
        raise FileValidationError(
            f"File size ({size_bytes} bytes) exceeds limit ({max_size_bytes} bytes)."
        )

    detected_mime = magic.from_buffer(data[:4096], mime=True)

    # Some DOCX files are detected as application/zip by libmagic; check extension + ZIP signature
    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[1].lower()

    if detected_mime == "application/zip" and ext == ".docx":
        detected_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    if detected_mime not in ALLOWED_MIME_TYPES:
        raise FileValidationError(f"Unsupported file type detected: {detected_mime}")

    allowed_exts = ALLOWED_MIME_TYPES[detected_mime]
    if ext and ext not in allowed_exts:
        raise FileValidationError(
            f"File extension '{ext}' does not match detected MIME type '{detected_mime}'."
        )

    content_hash = hashlib.sha256(data).hexdigest()
    return ValidatedFile(
        filename=filename,
        mime_type=detected_mime,
        content_hash=content_hash,
        size_bytes=size_bytes,
        data=data,
    )
