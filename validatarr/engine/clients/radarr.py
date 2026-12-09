"""Thin Radarr client — same shape as sonarr.py, deliberately not a
shared base class with it. See sonarr.py's module docstring and
docs/design/code-structure.md for why.

Auth confirmed live: `X-Api-Key` header, same as Sonarr —
docs/design/service-integration.md.
"""

from __future__ import annotations

import httpx2


class RadarrClient:
    def __init__(self, base_url: str, api_key: str, http_client: httpx2.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self._headers = {"X-Api-Key": api_key}
        self._client = http_client or httpx2.AsyncClient()

    async def get(self, path: str) -> httpx2.Response:
        return await self._client.get(f"{self.base_url}{path}", headers=self._headers)

    async def system_status(self) -> dict:
        response = await self.get("/api/v3/system/status")
        response.raise_for_status()
        return response.json()

    async def remote_path_mappings(self) -> list[dict]:
        response = await self.get("/api/v3/remotepathmapping")
        response.raise_for_status()
        return response.json()

    async def get_root_folders(self) -> list[str]:
        """The configured library root paths — the path-allowlist
        (docs/design/security.md 1a, PR #3) treats these as scan-safe,
        unioned with every other active service's own roots. No
        `remote_path_mappings()` translation applied here; see
        validatarr/engine/paths.py's module docstring for why that's a
        known, separate limitation.
        """
        response = await self.get("/api/v3/rootfolder")
        response.raise_for_status()
        return [entry["path"] for entry in response.json()]

    async def aclose(self) -> None:
        await self._client.aclose()
