"""Client for podinfo, the downstream service of the enrich route; its /delay and /status routes inject latency and errors."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from pydantic import BaseModel

from app.telemetry import Telemetry

TIMEOUT_SECONDS = 15.0


class PodinfoInfo(BaseModel):
    hostname: str
    version: str


class UpstreamError(Exception):
    pass


class UpstreamTimeout(UpstreamError):
    pass


class PodinfoClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def info(self, delay_seconds: int | None = None, status: int | None = None) -> PodinfoInfo:
        """Calls /delay and /status first when asked, then reads hostname and version from /."""
        if delay_seconds is not None:
            await self._get(f"/delay/{delay_seconds}")
        if status is not None:
            await self._get(f"/status/{status}")
        response = await self._get("/")
        try:
            return PodinfoInfo.model_validate(response.json())
        except ValueError as exc:
            raise UpstreamError("podinfo respondeu um corpo ilegível") from exc

    async def _get(self, path: str) -> httpx.Response:
        try:
            response = await self._http.get(path)
        except httpx.TimeoutException as exc:
            raise UpstreamTimeout(f"podinfo não respondeu em {TIMEOUT_SECONDS:g} s em {path}") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"podinfo inacessível em {path}: {exc}") from exc
        if response.status_code >= 400:
            raise UpstreamError(f"podinfo respondeu {response.status_code} em {path}")
        return response


@asynccontextmanager
async def open_podinfo(
    base_url: str | None, telemetry: Telemetry, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[PodinfoClient | None]:
    """Yields None when no base URL is configured, so the enrich route answers without podinfo."""
    if not base_url:
        yield None
        return
    async with httpx.AsyncClient(base_url=base_url, timeout=TIMEOUT_SECONDS, transport=transport) as http:
        telemetry.instrument_client(http)
        yield PodinfoClient(http)
