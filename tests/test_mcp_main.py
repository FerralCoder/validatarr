"""Tests for validatarr.mcp_server.main — the actual MCP protocol
wiring (registration via the real `mcp` package's `@server.tool()`,
and dispatch via `server.call_tool`). The engine itself is mocked via
httpx2.MockTransport, per docs/design/testing-ci.md's fixture policy —
never a real engine process.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx2
import pytest

from validatarr.mcp_server import main
from validatarr.mcp_server.tools import EngineClient

_ALL_TOOL_NAMES = {
    "get_engine_status",
    "get_config",
    "list_jobs",
    "get_job",
    "create_job",
    "start_job",
    "cancel_job",
    "preview_sonarr_import",
    "confirm_sonarr_import",
    "preview_radarr_import",
    "confirm_radarr_import",
}


@pytest.fixture
def mock_engine(monkeypatch: pytest.MonkeyPatch):
    """Replaces main._engine_client (the thing every tool opens) with
    one backed by a MockTransport handler, so calling a real tool
    through the real mcp dispatch never touches the network.
    """

    def _install(handler: Callable[[httpx2.Request], httpx2.Response]) -> None:
        @asynccontextmanager
        async def fake_engine_client() -> AsyncIterator[EngineClient]:
            client = EngineClient(
                "http://127.0.0.1:8787",
                "tok",
                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
            )
            try:
                yield client
            finally:
                await client.aclose()

        monkeypatch.setattr(main, "_engine_client", fake_engine_client)

    return _install


@pytest.mark.asyncio
async def test_all_tools_are_registered() -> None:
    tools = await main.server.list_tools()
    assert {t.name for t in tools} == _ALL_TOOL_NAMES


@pytest.mark.asyncio
async def test_get_engine_status_round_trips_through_real_mcp_dispatch(mock_engine) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"status": "ok", "version": "0.1.0"})

    mock_engine(handler)

    result = await main.server.call_tool("get_engine_status", {})
    assert result.structured_content == {"status": "ok", "version": "0.1.0"}
    assert result.is_error is False


@pytest.mark.asyncio
async def test_create_job_tool_passes_folder_argument(mock_engine) -> None:
    seen_paths = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_paths.append(request.url.path)
        return httpx2.Response(201, json={"id": "abc", "folder": "/media/x"})

    mock_engine(handler)

    result = await main.server.call_tool("create_job", {"folder": "/media/x"})
    assert result.structured_content == {"id": "abc", "folder": "/media/x"}
    assert seen_paths == ["/api/jobs"]


@pytest.mark.asyncio
async def test_sonarr_import_tools_round_trip(mock_engine) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/sonarr/import/preview":
            return httpx2.Response(200, json={"token": "tok123", "files": []})
        return httpx2.Response(200, json={"status": "completed"})

    mock_engine(handler)

    preview = await main.server.call_tool("preview_sonarr_import", {"folder": "/staging"})
    assert preview.structured_content["token"] == "tok123"

    confirm = await main.server.call_tool("confirm_sonarr_import", {"token": "tok123"})
    assert confirm.structured_content == {"status": "completed"}


@pytest.mark.asyncio
async def test_tool_wraps_an_engine_error_as_an_unexpected_tool_error(mock_engine) -> None:
    # tools.py just lets response.raise_for_status() propagate (no extra
    # handling, per its own docstring) — the real mcp package is what
    # turns that into a proper tool-error result for a real client; this
    # confirms that conversion actually happens against the real SDK,
    # not just that the underlying httpx2 error is raised (already
    # covered in test_mcp_tools.py).
    from mcp.server.mcpserver.exceptions import UnexpectedToolError

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"detail": "job not found"})

    mock_engine(handler)

    with pytest.raises(UnexpectedToolError) as exc_info:
        await main.server.call_tool("get_job", {"job_id": "nope"})
    assert isinstance(exc_info.value.__cause__, httpx2.HTTPStatusError)
