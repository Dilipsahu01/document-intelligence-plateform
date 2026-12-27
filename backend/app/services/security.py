# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Client IP extraction and invite access-code verification helpers."""

import hashlib
import hmac
import time

from fastapi import Header, HTTPException, Request, status
import httpx

from app.config import get_settings

_TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_HUMAN_TOKEN_TTL_SECONDS = 7200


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


def create_human_token(client_ip: str, ttl_seconds: int = _HUMAN_TOKEN_TTL_SECONDS) -> str:
    """Create a short-lived IP-bound HMAC token after Turnstile passes."""
    secret = get_settings().turnstile_secret_key.strip().encode("utf-8")
    exp = int(time.time()) + ttl_seconds
    payload = f"{client_ip}:{exp}".encode("utf-8")
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_human_token(token: str | None, client_ip: str) -> bool:
    """Validate a short-lived IP-bound HMAC human verification token."""
    secret = get_settings().turnstile_secret_key.strip()
    if not secret or not token or "." not in token:
        return False
    exp_str, sig = token.strip().split(".", 1)
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{client_ip}:{exp}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


async def verify_turnstile_with_cloudflare(token: str, client_ip: str) -> None:
    """Verify a single-use Cloudflare Turnstile token via siteverify."""
    secret = get_settings().turnstile_secret_key.strip()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                _TURNSTILE_VERIFY_URL,
                data={
                    "secret": secret,
                    "response": token.strip(),
                    "remoteip": client_ip,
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


async def require_turnstile(
    request: Request,
    x_turnstile_token: str | None = Header(None, alias="X-Turnstile-Token"),
    x_human_token: str | None = Header(None, alias="X-Human-Token"),
) -> None:
    """Verify Cloudflare Turnstile or IP-bound human clearance token when configured."""
    secret = get_settings().turnstile_secret_key.strip()
    if not secret:
        return
    client_ip = get_client_ip(request)
    if verify_human_token(x_human_token, client_ip):
        return
    if not x_turnstile_token or not x_turnstile_token.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Human verification required. Please refresh and try again.",
        )
    await verify_turnstile_with_cloudflare(x_turnstile_token, client_ip)
