"""Tests for validatarr.engine.manual_import — the preview/confirm-token
write path over Sonarr/Radarr's manual-import API. Mocked HTTP via
httpx2.MockTransport, per docs/design/testing-ci.md's fixture policy;
never a real Sonarr/Radarr instance.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from validatarr.engine.clients.sonarr import SonarrClient
from validatarr.engine.manual_import import (
    ImportPreview,
    ImportTokenError,
    _previews,
    confirm_import,
    preview_import,
)


def _mock_client(handler: Callable[[httpx2.Request], httpx2.Response]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


@pytest.fixture(autouse=True)
def _clear_previews() -> None:
    # The module-level preview store is shared across tests otherwise.
    _previews.clear()


@pytest.mark.asyncio
async def test_preview_import_scans_and_stores_a_token() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=[{"path": "/staging/ep1.mkv"}])

    client = SonarrClient("http://host:8989", "k", http_client=_mock_client(handler))
    preview = await preview_import(client, "/staging")

    assert preview.folder == "/staging"
    assert preview.files == [{"path": "/staging/ep1.mkv"}]
    assert preview.token in _previews
    await client.aclose()


@pytest.mark.asyncio
async def test_confirm_import_executes_the_frozen_scan_and_polls_to_completion() -> None:
    call_log = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        call_log.append(request.url.path)
        if request.url.path == "/api/v3/manualimport":
            return httpx2.Response(200, json=[{"path": "/staging/ep1.mkv"}])
        if request.url.path == "/api/v3/command":
            return httpx2.Response(200, json={"id": 99, "status": "started"})
        # First poll still running, second poll completed.
        status = "started" if call_log.count("/api/v3/command/99") == 1 else "completed"
        return httpx2.Response(200, json={"id": 99, "status": status})

    client = SonarrClient("http://host:8989", "k", http_client=_mock_client(handler))
    preview = await preview_import(client, "/staging")

    result = await confirm_import(client, preview.token, poll_interval=0)

    assert result == {"id": 99, "status": "completed"}
    assert preview.token not in _previews  # one-time use
    await client.aclose()


@pytest.mark.asyncio
async def test_confirm_import_unknown_token_raises() -> None:
    never_called = _mock_client(lambda r: httpx2.Response(500))
    client = SonarrClient("http://host:8989", "k", http_client=never_called)
    with pytest.raises(ImportTokenError):
        await confirm_import(client, "not-a-real-token")
    await client.aclose()


@pytest.mark.asyncio
async def test_confirm_import_expired_token_raises() -> None:
    never_called = _mock_client(lambda r: httpx2.Response(500))
    client = SonarrClient("http://host:8989", "k", http_client=never_called)
    stale = ImportPreview(
        token="stale-token",
        folder="/staging",
        files=[],
        created_at=datetime.now(UTC) - timedelta(minutes=11),
    )
    _previews[stale.token] = stale

    with pytest.raises(ImportTokenError):
        await confirm_import(client, stale.token)
    await client.aclose()


@pytest.mark.asyncio
async def test_confirm_import_is_one_time_use() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/v3/manualimport":
            return httpx2.Response(200, json=[])
        if request.url.path == "/api/v3/command":
            return httpx2.Response(200, json={"id": 1, "status": "completed"})
        return httpx2.Response(200, json={"id": 1, "status": "completed"})

    client = SonarrClient("http://host:8989", "k", http_client=_mock_client(handler))
    preview = await preview_import(client, "/staging")

    await confirm_import(client, preview.token)
    with pytest.raises(ImportTokenError):
        await confirm_import(client, preview.token)
    await client.aclose()


@pytest.mark.asyncio
async def test_confirm_import_gives_up_at_the_poll_timeout() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/v3/manualimport":
            return httpx2.Response(200, json=[])
        if request.url.path == "/api/v3/command":
            return httpx2.Response(200, json={"id": 1, "status": "started"})
        return httpx2.Response(200, json={"id": 1, "status": "started"})  # never completes

    client = SonarrClient("http://host:8989", "k", http_client=_mock_client(handler))
    preview = await preview_import(client, "/staging")

    result = await confirm_import(client, preview.token, poll_interval=0, poll_timeout=0)

    assert result == {"id": 1, "status": "started"}  # gives up, doesn't hang or raise
    await client.aclose()
