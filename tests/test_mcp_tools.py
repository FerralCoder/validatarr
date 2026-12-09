"""Tests for validatarr.mcp_server.tools — mocked engine HTTP via
httpx2.MockTransport, per docs/design/testing-ci.md's fixture policy.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx2
import pytest

from validatarr.mcp_server.tools import (
    EngineClient,
    cancel_job,
    confirm_radarr_import,
    confirm_sonarr_import,
    create_job,
    get_config,
    get_engine_status,
    get_job,
    list_jobs,
    preview_radarr_import,
    preview_sonarr_import,
    start_job,
)


def _mock_client(handler: Callable[[httpx2.Request], httpx2.Response]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


@pytest.mark.asyncio
async def test_engine_client_sends_local_token_header() -> None:
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.update(request.headers)
        return httpx2.Response(200, json={"status": "ok"})

    client = EngineClient("http://127.0.0.1:8787", "the-token", http_client=_mock_client(handler))
    result = await get_engine_status(client)
    assert result == {"status": "ok"}
    assert seen.get("x-validatarr-token") == "the-token"
    await client.aclose()


@pytest.mark.asyncio
async def test_get_config_returns_masked_data_as_is() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"sonarr": {"api_key": "********"}})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    result = await get_config(client)
    assert result["sonarr"]["api_key"] == "********"
    await client.aclose()


@pytest.mark.asyncio
async def test_list_and_get_job() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/jobs":
            return httpx2.Response(200, json=[{"id": "abc", "status": "queued"}])
        return httpx2.Response(200, json={"id": "abc", "status": "queued"})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    jobs = await list_jobs(client)
    assert jobs[0]["id"] == "abc"
    job = await get_job(client, "abc")
    assert job["status"] == "queued"
    await client.aclose()


@pytest.mark.asyncio
async def test_start_and_cancel_job_post_to_the_right_paths() -> None:
    seen_paths = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_paths.append(request.url.path)
        return httpx2.Response(200, json={"ok": True})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    await start_job(client, "abc")
    await cancel_job(client, "abc")
    assert seen_paths == ["/api/jobs/abc/start", "/api/jobs/abc/cancel"]
    await client.aclose()


@pytest.mark.asyncio
async def test_create_job_posts_folder() -> None:
    seen_body = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_body.update(json.loads(request.content))
        return httpx2.Response(201, json={"id": "abc", "folder": "/media/x"})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    job = await create_job(client, "/media/x")
    assert job["folder"] == "/media/x"
    assert seen_body == {"folder": "/media/x"}
    await client.aclose()


@pytest.mark.asyncio
async def test_sonarr_import_preview_and_confirm_hit_the_right_paths() -> None:
    seen_paths = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/api/sonarr/import/preview":
            return httpx2.Response(200, json={"token": "tok123", "files": []})
        return httpx2.Response(200, json={"status": "completed"})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    preview = await preview_sonarr_import(client, "/staging")
    assert preview["token"] == "tok123"
    result = await confirm_sonarr_import(client, "tok123")
    assert result["status"] == "completed"
    assert seen_paths == ["/api/sonarr/import/preview", "/api/sonarr/import/confirm"]
    await client.aclose()


@pytest.mark.asyncio
async def test_radarr_import_preview_and_confirm_hit_the_right_paths() -> None:
    seen_paths = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/api/radarr/import/preview":
            return httpx2.Response(200, json={"token": "tok456", "files": []})
        return httpx2.Response(200, json={"status": "completed"})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    preview = await preview_radarr_import(client, "/staging")
    assert preview["token"] == "tok456"
    result = await confirm_radarr_import(client, "tok456", import_mode="copy")
    assert result["status"] == "completed"
    assert seen_paths == ["/api/radarr/import/preview", "/api/radarr/import/confirm"]
    await client.aclose()


@pytest.mark.asyncio
async def test_tool_raises_on_engine_error_response() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"detail": "job not found"})

    client = EngineClient("http://127.0.0.1:8787", "tok", http_client=_mock_client(handler))
    with pytest.raises(httpx2.HTTPStatusError):
        await get_job(client, "does-not-exist")
    await client.aclose()
