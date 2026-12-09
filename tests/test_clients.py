"""Tests for the thin Sonarr/Radarr/Jellyfin clients.

Mocked HTTP via httpx2.MockTransport — never a real server, per
docs/design/testing-ci.md's fixture policy. The auth-header assertions
mirror what was actually confirmed live in
docs/design/service-integration.md, not just the API docs.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx2
import pytest

from validatarr.engine.clients.jellyfin import JellyfinClient
from validatarr.engine.clients.radarr import RadarrClient
from validatarr.engine.clients.sonarr import SonarrClient


def _mock_client(handler: Callable[[httpx2.Request], httpx2.Response]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


@pytest.mark.asyncio
async def test_sonarr_sends_x_api_key_header() -> None:
    seen_headers = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_headers.update(request.headers)
        return httpx2.Response(200, json={"version": "4.0.20.3014"})

    client = SonarrClient("http://host:8989", "sonarrkey", http_client=_mock_client(handler))
    result = await client.system_status()
    assert result["version"] == "4.0.20.3014"
    assert seen_headers.get("x-api-key") == "sonarrkey"
    await client.aclose()


@pytest.mark.asyncio
async def test_radarr_sends_x_api_key_header() -> None:
    seen_headers = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_headers.update(request.headers)
        return httpx2.Response(200, json={"version": "6.4.4.10685"})

    client = RadarrClient("http://host:7878", "radarrkey", http_client=_mock_client(handler))
    result = await client.system_status()
    assert result["version"] == "6.4.4.10685"
    assert seen_headers.get("x-api-key") == "radarrkey"
    await client.aclose()


@pytest.mark.asyncio
async def test_sonarr_remote_path_mappings() -> None:
    mapping = {"host": "host-ip", "remotePath": "D:\\example\\", "localPath": "/media/example/"}

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=[mapping])

    client = SonarrClient("http://host:8989", "k", http_client=_mock_client(handler))
    mappings = await client.remote_path_mappings()
    assert mappings[0]["localPath"] == "/media/example/"
    await client.aclose()


@pytest.mark.asyncio
async def test_sonarr_get_root_folders_returns_just_the_paths() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=[{"id": 1, "path": "/media/TV"}])

    client = SonarrClient("http://host:8989", "k", http_client=_mock_client(handler))
    assert await client.get_root_folders() == ["/media/TV"]
    await client.aclose()


@pytest.mark.asyncio
async def test_radarr_get_root_folders_returns_just_the_paths() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=[{"id": 1, "path": "/media/Movies"}])

    client = RadarrClient("http://host:7878", "k", http_client=_mock_client(handler))
    assert await client.get_root_folders() == ["/media/Movies"]
    await client.aclose()


@pytest.mark.asyncio
async def test_jellyfin_get_library_paths_flattens_across_libraries() -> None:
    libraries = [
        {"Name": "TV", "Locations": ["/media/TV"]},
        {"Name": "Movies", "Locations": ["/media/Movies", "/media/Movies4K"]},
    ]

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=libraries)

    client = JellyfinClient("http://host:8096", "k", http_client=_mock_client(handler))
    paths = await client.get_library_paths()
    assert paths == ["/media/TV", "/media/Movies", "/media/Movies4K"]
    await client.aclose()


@pytest.mark.asyncio
async def test_jellyfin_uses_mediabrowser_authorization_header_not_legacy() -> None:
    # The real, confirmed finding: X-Emby-Token and ?api_key= are both
    # rejected on this version; only the Authorization header works.
    # This test locks that in so a future refactor can't silently
    # regress back to the legacy (now-broken) header.
    def handler(request: httpx2.Request) -> httpx2.Response:
        auth = request.headers.get("authorization", "")
        if auth.startswith('MediaBrowser Token="'):
            return httpx2.Response(200, json={"Version": "12.4.0"})
        return httpx2.Response(401)

    client = JellyfinClient("http://host:8096", "jellykey", http_client=_mock_client(handler))
    result = await client.system_info()
    assert result["Version"] == "12.4.0"
    await client.aclose()


@pytest.mark.asyncio
async def test_jellyfin_system_info_raises_on_401() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401)

    client = JellyfinClient("http://host:8096", "wrongkey", http_client=_mock_client(handler))
    with pytest.raises(httpx2.HTTPStatusError):
        await client.system_info()
    await client.aclose()


@pytest.mark.asyncio
async def test_jellyfin_public_info_needs_no_auth() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert "authorization" not in request.headers
        return httpx2.Response(200, json={"Version": "12.4.0", "ServerName": "test"})

    client = JellyfinClient("http://host:8096", "anykey", http_client=_mock_client(handler))
    result = await client.system_info_public()
    assert result["Version"] == "12.4.0"
    await client.aclose()
