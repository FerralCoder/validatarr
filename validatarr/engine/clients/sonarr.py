"""Thin Sonarr client.

Kept deliberately separate from radarr.py rather than a shared `*arr`
abstraction — see docs/design/code-structure.md's "Why Sonarr and Radarr
stay separate clients" for the real behavioral differences that
justified this (different notification event models, different
recycle-bin configuration in practice, etc., all found during live
testing in docs/design/media-pass-features.md section 9).

Auth confirmed live: `X-Api-Key` header —
docs/design/service-integration.md.
"""

from __future__ import annotations

import httpx2


class SonarrClient:
    def __init__(self, base_url: str, api_key: str, http_client: httpx2.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self._headers = {"X-Api-Key": api_key}
        self._client = http_client or httpx2.AsyncClient()

    async def get(self, path: str) -> httpx2.Response:
        """Read-only GET passthrough — the engine never exposes a write
        through this method; see docs/design/mcp-tools.md's
        `query_service` tool, which this backs.
        """
        return await self._client.get(f"{self.base_url}{path}", headers=self._headers)

    async def system_status(self) -> dict:
        response = await self.get("/api/v3/system/status")
        response.raise_for_status()
        return response.json()

    async def remote_path_mappings(self) -> list[dict]:
        """The authoritative source for translating a native path to
        the one Sonarr's own (possibly containerized) filesystem view
        expects — confirmed live in docs/design/service-integration.md.
        """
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

    # --- manual import: the one write path this client exposes, via its
    # own explicit methods rather than a generic write passthrough
    # (engine-design.md's decision that writes need confirmable
    # endpoints, not a generic proxy) ---------------------------------

    async def manual_import_scan(self, folder: str) -> list[dict]:
        """Scans a staging folder and proposes a match per file.

        Never pass `seriesId` alongside `folder` — confirmed live
        (docs/design/service-integration.md) that doing so makes Sonarr
        scan the series' existing library folder instead of the given
        staging folder, not just filter within it.
        """
        response = await self._client.get(
            f"{self.base_url}/api/v3/manualimport",
            headers=self._headers,
            params={"folder": folder},
        )
        response.raise_for_status()
        return response.json()

    async def execute_manual_import(self, files: list[dict], import_mode: str = "move") -> dict:
        """Executes a previously-scanned import. Returns the queued
        command object (including its `id`, for get_command polling).
        """
        response = await self._client.post(
            f"{self.base_url}/api/v3/command",
            headers=self._headers,
            json={"name": "ManualImport", "files": files, "importMode": import_mode},
        )
        response.raise_for_status()
        return response.json()

    async def get_command(self, command_id: int) -> dict:
        response = await self.get(f"/api/v3/command/{command_id}")
        response.raise_for_status()
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
