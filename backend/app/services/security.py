# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Client IP extraction and invite access-code verification helpers."""

from fastapi import Header, HTTPException, Request, status

from app.config import get_settings


def get_client_ip(request: Request) -> str:
    """Extract real client IP behind Cloudflare/Render proxies."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def configured_access_codes() -> set[str]:
    """Return configured non-empty access codes from settings."""
    raw = get_settings().access_codes
    return {c.strip() for c in raw.split(",") if c.strip()}


def is_access_authorized(x_access_code: str | None) -> bool:
    """Return True when access codes are disabled or provided code matches."""
    codes = configured_access_codes()
    if not codes:
        return True
    if not x_access_code:
        return False
    return x_access_code.strip() in codes


async def require_access_code(
    x_access_code: str | None = Header(None, alias="X-Access-Code"),
) -> None:
    """Enforce invite access-code header when ACCESS_CODES is configured."""
    if not is_access_authorized(x_access_code):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid access code required.",
        )
