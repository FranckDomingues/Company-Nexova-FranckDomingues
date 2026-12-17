"""HTTP client of the Nexova API (services/api). The MCP server never touches a database: it goes through the same
endpoints the backoffice uses, so the Incident Manager's validation and lifecycle rules apply unchanged.

IncidentsApi    POST /api/incidents · PATCH /api/incidents/{id}/status (lifecycle endpoint, never a generic PATCH)
                GET /api/incidents/{id} · GET /api/incidents?status&category&origin&branch
InventoryApi    GET /inventory/products · GET /inventory/products/{id} — it has no write method at all.
"""

from __future__ import annotations

from typing import Any

import httpx

from . import errors


class UpstreamFailure(Exception):
    def __init__(self, code: str, message: str, status: int | None = None, detail: Any = None):
        super().__init__(message)
        self.code, self.message, self.status, self.detail = code, message, status, detail


class _Base:
    def __init__(self, base_url: str, timeout: float, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise UpstreamFailure(errors.UPSTREAM_UNAVAILABLE, f"Nexova API timeout on {method} {path}") from exc
        except httpx.HTTPError as exc:
            raise UpstreamFailure(errors.UPSTREAM_UNAVAILABLE, f"Nexova API unreachable on {method} {path}") from exc
        if response.status_code >= 500:
            raise UpstreamFailure(errors.UPSTREAM_UNAVAILABLE, f"Nexova API returned {response.status_code}",
                                  response.status_code)
        return response

    @staticmethod
    def _detail(response: httpx.Response) -> Any:
        try:
            return response.json().get("detail")
        except (ValueError, AttributeError):
            return response.text[:300]

    async def aclose(self) -> None:
        await self._client.aclose()


class IncidentsApi(_Base):
    async def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = await self._request("POST", "/api/incidents", json=payload)
        if response.status_code != 201:
            raise UpstreamFailure(errors.UPSTREAM_ERROR, "Incident Manager rejected the ticket", response.status_code,
                                  self._detail(response))
        return response.json()

    async def get(self, incident_id: int) -> dict[str, Any] | None:
        response = await self._request("GET", f"/api/incidents/{incident_id}")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamFailure(errors.UPSTREAM_ERROR, "unexpected Incident Manager response", response.status_code,
                                  self._detail(response))
        return response.json()

    async def update_status(self, incident_id: int, status: str) -> tuple[int, Any]:
        """(HTTP status, body). 200 → updated ticket; 404 → not found; 400 → transition not allowed."""
        response = await self._request("PATCH", f"/api/incidents/{incident_id}/status", json={"status": status})
        if response.status_code in (200, 400, 404):
            return response.status_code, response.json() if response.status_code == 200 else self._detail(response)
        raise UpstreamFailure(errors.UPSTREAM_ERROR, "unexpected Incident Manager response", response.status_code,
                              self._detail(response))

    async def list(self, filters: dict[str, str]) -> list[dict[str, Any]]:
        response = await self._request("GET", "/api/incidents", params=filters)
        if response.status_code != 200:
            raise UpstreamFailure(errors.UPSTREAM_ERROR, "unexpected Incident Manager response", response.status_code,
                                  self._detail(response))
        return response.json()


class InventoryApi(_Base):
    """Read-only by construction: only GET requests exist in this class."""

    async def products(self) -> list[dict[str, Any]]:
        response = await self._request("GET", "/inventory/products")
        if response.status_code != 200:
            raise UpstreamFailure(errors.UPSTREAM_ERROR, "unexpected inventory response", response.status_code,
                                  self._detail(response))
        return response.json()

    async def product(self, asset_id: int) -> dict[str, Any] | None:
        response = await self._request("GET", f"/inventory/products/{asset_id}")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise UpstreamFailure(errors.UPSTREAM_ERROR, "unexpected inventory response", response.status_code,
                                  self._detail(response))
        return response.json()
