"""Thin Jellyfin client.

Auth confirmed live, and it's the one real surprise from testing: the
legacy `X-Emby-Token` header and `?api_key=` query param are BOTH
rejected (401) on this version — only
`Authorization: MediaBrowser Token="..."` works. See
docs/design/service-integration.md. Getting this wrong silently fails,
so it's worth stating plainly rather than leaving as an implementation
detail.
"""

from __future__ import annotations

import httpx2


class JellyfinClient:
    def __init__(self, base_url: str, api_key: str, http_client: httpx2.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f'MediaBrowser Token="{api_key}"'}
        self._client = http_client or httpx2.AsyncClient()

    async def get(self, path: str) -> httpx2.Response:
        return await self._client.get(f"{self.base_url}{path}", headers=self._headers)

    async def system_info(self) -> dict:
        response = await self.get("/System/Info")
        response.raise_for_status()
        return response.json()

    async def system_info_public(self) -> dict:
        """Unauthenticated — useful as a pure reachability check
        independent of whether the API key itself is valid.
        """
        response = await self._client.get(f"{self.base_url}/System/Info/Public")
        response.raise_for_status()
        return response.json()

    async def get_library_paths(self) -> list[str]:
        """Every configured library's filesystem path(s), flattened
        across libraries. Load-bearing for the path allowlist
        (docs/design/security.md 1a, PR #3) when no Sonarr/Radarr is
        active — Jellyfin is the one media server this project always
        requires, so its own reported paths are the allowlist's
        fallback source, not a stretch-goal convenience.
        """
        response = await self.get("/Library/VirtualFolders")
        response.raise_for_status()
        return [path for library in response.json() for path in library["Locations"]]

    async def aclose(self) -> None:
        await self._client.aclose()
