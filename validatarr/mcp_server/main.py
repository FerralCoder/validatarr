"""MCP server entrypoint — a genuinely separate process from the engine
(the Claude desktop app manages its lifecycle, not the engine itself —
docs/design/architecture.md).

Wires tools.py's SDK-agnostic functions into the real `mcp` package.
That package jumped to a 2.x major version since this project last
confidently knew its API, so this was deliberately left a stub until
checked against the real installed package rather than guessed:
`FastMCP` was renamed to `MCPServer` (now `mcp.server.mcpserver.
MCPServer` — the old `mcp.server.fastmcp` module raises
ModuleNotFoundError on import in 2.x, with a message pointing here),
but the decorator-based `@server.tool()` registration style tools.py
was written against is otherwise unchanged. Each tool below is a thin
wrapper with a plain-typed signature (what becomes the tool's JSON
schema) that opens one EngineClient, delegates to the already-tested
logic in tools.py, and closes it — the MCP SDK itself converts any
exception a tool raises (e.g. `tools.py`'s `response.raise_for_status()`)
into a proper tool-error result, so no extra error handling belongs
here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer

from validatarr.engine.config import load_config
from validatarr.mcp_server import tools
from validatarr.mcp_server.tools import EngineClient

server = MCPServer("validatarr")


@asynccontextmanager
async def _engine_client() -> AsyncIterator[EngineClient]:
    """A fresh client per call — infrequent, interactive tool calls,
    not a hot path, so there's no real cost to not keeping one around
    between calls (same reasoning as the engine's own arr clients in
    api/main.py).
    """
    config = load_config()
    client = EngineClient(
        f"http://127.0.0.1:{config.engine.port}", config.engine.local_token or ""
    )
    try:
        yield client
    finally:
        await client.aclose()


# --- read-only tools --------------------------------------------------


@server.tool()
async def get_engine_status() -> dict[str, Any]:
    """The engine's health and version."""
    async with _engine_client() as client:
        return await tools.get_engine_status(client)


@server.tool()
async def get_config() -> dict[str, Any]:
    """Current Sonarr/Radarr/Jellyfin/engine settings, secrets masked."""
    async with _engine_client() as client:
        return await tools.get_config(client)


@server.tool()
async def list_jobs() -> list[dict[str, Any]]:
    """Every job the engine knows about, queue and history together."""
    async with _engine_client() as client:
        return await tools.list_jobs(client)


@server.tool()
async def get_job(job_id: str) -> dict[str, Any]:
    """One job's full detail, including live progress."""
    async with _engine_client() as client:
        return await tools.get_job(client, job_id)


# --- direct state-changing tools (no preview token needed) -----------


@server.tool()
async def create_job(folder: str) -> dict[str, Any]:
    """Scans `folder` and builds a new job's plan. Nothing is touched
    on disk yet — only `start_job` does real work.
    """
    async with _engine_client() as client:
        return await tools.create_job(client, folder)


@server.tool()
async def start_job(job_id: str) -> dict[str, Any]:
    """Starts running a job's plan in the background."""
    async with _engine_client() as client:
        return await tools.start_job(client, job_id)


@server.tool()
async def cancel_job(job_id: str) -> dict[str, Any]:
    """Cancels a running job between files; the current file's
    original is left untouched.
    """
    async with _engine_client() as client:
        return await tools.cancel_job(client, job_id)


# --- preview/confirm tools (token required): the Sonarr/Radarr manual-
# import write path. `preview_*_import` only scans; `confirm_*_import`
# is the one call that actually moves a file. -------------------------


@server.tool()
async def preview_sonarr_import(folder: str) -> dict[str, Any]:
    """Scans a staging folder in Sonarr and proposes a match per file.
    Returns a token to pass to confirm_sonarr_import — nothing is
    imported yet.
    """
    async with _engine_client() as client:
        return await tools.preview_sonarr_import(client, folder)


@server.tool()
async def confirm_sonarr_import(token: str, import_mode: str = "move") -> dict[str, Any]:
    """Executes exactly the scan a matching preview_sonarr_import call
    returned. The token is single-use and expires after 10 minutes.
    """
    async with _engine_client() as client:
        return await tools.confirm_sonarr_import(client, token, import_mode=import_mode)


@server.tool()
async def preview_radarr_import(folder: str) -> dict[str, Any]:
    """Scans a staging folder in Radarr and proposes a match per file.
    Returns a token to pass to confirm_radarr_import — nothing is
    imported yet.
    """
    async with _engine_client() as client:
        return await tools.preview_radarr_import(client, folder)


@server.tool()
async def confirm_radarr_import(token: str, import_mode: str = "move") -> dict[str, Any]:
    """Executes exactly the scan a matching preview_radarr_import call
    returned. The token is single-use and expires after 10 minutes.
    """
    async with _engine_client() as client:
        return await tools.confirm_radarr_import(client, token, import_mode=import_mode)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
