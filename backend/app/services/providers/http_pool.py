# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Shared event-loop-scoped httpx.AsyncClient pool for TCP/TLS connection reuse."""

import asyncio
from weakref import WeakKeyDictionary
import httpx

_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    WeakKeyDictionary()
)


def get_http_client() -> httpx.AsyncClient:
    """Return a shared pooled AsyncClient bound to the current running event loop."""
    loop = asyncio.get_running_loop()
    client = _CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=60.0,
            limits=httpx.Limits(
                max_connections=50,
                max_keepalive_connections=20,
                keepalive_expiry=60.0,
            ),
        )
        _CLIENTS[loop] = client
    return client


async def close_http_clients() -> None:
    """Close the pooled AsyncClient for the current event loop on shutdown."""
    loop = asyncio.get_running_loop()
    client = _CLIENTS.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()
