"""MCP tool implementations — thin wrappers calling the engine's own
local HTTP API. See docs/design/mcp-tools.md for the full catalog.

Deliberately SDK-agnostic: this module is just async functions that
call the engine, with no dependency on the actual MCP protocol package.
See main.py's docstring for why the real MCP-protocol wiring is a known
stub tonight rather than guessed-at integration code.

Only the tools the thin-slice engine API (validatarr.engine.api.main)
actually supports are implemented here — the full preview/confirm-token
pattern from mcp-tools.md isn't wired up on the engine side yet, so
`start_job` below is a direct call, not yet gated by a token the way
the real design calls for. Noted honestly rather than pretending the
safety ceremony already exists.
"""

from __future__ import annotations

import httpx2


class EngineClient:
    """Every call carries the shared local token — docs/design/
    security.md. The MCP server never sees the real Sonarr/Radarr/
    Jellyfin API keys; it only ever talks to the engine's own API.
    """

    def __init__(
        self, base_url: str, local_token: str, http_client: httpx2.AsyncClient | None = None
    ):
        self.base_url = base_url.rstrip("/")
        self._headers = {"X-Validatarr-Token": local_token}
        self._client = http_client or httpx2.AsyncClient()

    async def get(self, path: str) -> httpx2.Response:
        return await self._client.get(f"{self.base_url}{path}", headers=self._headers)

    async def post(self, path: str, json: dict | None = None) -> httpx2.Response:
        return await self._client.post(f"{self.base_url}{path}", headers=self._headers, json=json)

    async def aclose(self) -> None:
        await self._client.aclose()


# --- read-only tools (mcp-tools.md) ---------------------------------------


async def get_engine_status(client: EngineClient) -> dict:
    response = await client.get("/api/status")
    response.raise_for_status()
    return response.json()


async def get_config(client: EngineClient) -> dict:
    """Already masked by the engine itself — see
    validatarr.engine.config.AppConfig.masked(). The MCP server never
    receives real secrets to begin with.
    """
    response = await client.get("/api/config")
    response.raise_for_status()
    return response.json()


async def list_jobs(client: EngineClient) -> list[dict]:
    response = await client.get("/api/jobs")
    response.raise_for_status()
    return response.json()


async def get_job(client: EngineClient, job_id: str) -> dict:
    response = await client.get(f"/api/jobs/{job_id}")
    response.raise_for_status()
    return response.json()


# --- direct state-changing tools (no preview token needed) -----------------


async def start_job(client: EngineClient, job_id: str) -> dict:
    response = await client.post(f"/api/jobs/{job_id}/start")
    response.raise_for_status()
    return response.json()


async def cancel_job(client: EngineClient, job_id: str) -> dict:
    response = await client.post(f"/api/jobs/{job_id}/cancel")
    response.raise_for_status()
    return response.json()
