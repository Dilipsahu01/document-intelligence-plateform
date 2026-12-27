# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Client IP extraction and invite access-code verification helpers."""

from fastapi import Header, HTTPException, Request, status
import httpx

from app.config import get_settings

_TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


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


async def require_turnstile(
    request: Request,
    x_turnstile_token: str | None = Header(None, alias="X-Turnstile-Token"),
) -> None:
    """Verify Cloudflare Turnstile token when TURNSTILE_SECRET_KEY is configured."""
    secret = get_settings().turnstile_secret_key.strip()
    if not secret:
        return
    if not x_turnstile_token or not x_turnstile_token.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Human verification required. Please refresh and try again.",
        )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                _TURNSTILE_VERIFY_URL,
                data={
                    "secret": secret,
                    "response": x_turnstile_token.strip(),
                    "remoteip": get_client_ip(request),
                },
            )
        result = resp.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Bot verification service unavailable. Please try again.",
        ) from exc

    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bot verification failed. Please refresh and try again.",
        )
