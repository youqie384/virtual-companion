from __future__ import annotations

import asyncio

import httpx

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def async_client(timeout: float) -> httpx.AsyncClient:
    try:
        return httpx.AsyncClient(timeout=timeout)
    except (ImportError, ValueError):
        return httpx.AsyncClient(timeout=timeout, trust_env=False)


async def post_json_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict,
    retries: int = 2,
) -> httpx.Response:
    """对 429/5xx 与瞬时超时做有限次退避重试。"""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = await client.post(url, headers=headers, json=json_body)
            if response.status_code in RETRYABLE_STATUS and attempt < retries:
                await asyncio.sleep(0.3 * (attempt + 1))
                continue
            response.raise_for_status()
            return response
        except httpx.TimeoutException as exc:
            last_exc = exc
            if attempt < retries:
                await asyncio.sleep(0.3 * (attempt + 1))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("unreachable")
