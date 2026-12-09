"""Tests for the engine's FastAPI app — the local-token enforcement and
the thin job CRUD/start/cancel path. Uses FastAPI's TestClient (in
memory, no real network), with a tmp_path state dir and a tiny real
synthetic clip for the one end-to-end test.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from validatarr.engine.api.main import create_app
from validatarr.engine.auth import hash_password, verify_password
from validatarr.engine.config import AppConfig, EngineConfig, load_config


@pytest.fixture
def app_and_client(tmp_path: Path):
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    app = create_app(config, base_dir=tmp_path)
    client = TestClient(app)
    return client


def _auth_headers() -> dict:
    return {"X-Validatarr-Token": "test-token-123"}


# --- local-token enforcement -------------------------------------------


def test_status_without_token_is_rejected(app_and_client: TestClient) -> None:
    response = app_and_client.get("/api/status")
    assert response.status_code == 401


def test_status_with_wrong_token_is_rejected(app_and_client: TestClient) -> None:
    response = app_and_client.get("/api/status", headers={"X-Validatarr-Token": "wrong"})
    assert response.status_code == 401


def test_status_with_correct_token_succeeds(app_and_client: TestClient) -> None:
    response = app_and_client.get("/api/status", headers=_auth_headers())
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_config_route_also_requires_token(app_and_client: TestClient) -> None:
    # Security.md: every route, including read-only ones, no exceptions.
    assert app_and_client.get("/api/config").status_code == 401
    assert app_and_client.get("/api/config", headers=_auth_headers()).status_code == 200


def test_config_response_never_includes_real_secrets(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="supersecrettoken"))
    config.sonarr.api_key = "realsonarrkey"
    app = create_app(config, base_dir=tmp_path)
    client = TestClient(app)
    response = client.get("/api/config", headers={"X-Validatarr-Token": "supersecrettoken"})
    body = response.text
    assert "realsonarrkey" not in body
    assert "supersecrettoken" not in body


# --- job CRUD ----------------------------------------------------------


def test_create_and_get_job(app_and_client: TestClient) -> None:
    payload = {
        "folder": "/media/TV/ShowA",
        "entries": [{"path": "/media/TV/ShowA/ep1.mkv", "size": 1000, "mode": "check"}],
    }
    created = app_and_client.post("/api/jobs", json=payload, headers=_auth_headers())
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert created.json()["status"] == "queued"

    fetched = app_and_client.get(f"/api/jobs/{job_id}", headers=_auth_headers())
    assert fetched.status_code == 200
    assert fetched.json()["folder"] == "/media/TV/ShowA"
    assert fetched.json()["progress"]["files"]["total"] == 1


def test_get_unknown_job_is_404(app_and_client: TestClient) -> None:
    response = app_and_client.get("/api/jobs/does-not-exist", headers=_auth_headers())
    assert response.status_code == 404


def test_list_jobs_includes_created_jobs(app_and_client: TestClient) -> None:
    payload = {"folder": "/media/x", "entries": []}
    app_and_client.post("/api/jobs", json=payload, headers=_auth_headers())
    app_and_client.post("/api/jobs", json=payload, headers=_auth_headers())
    response = app_and_client.get("/api/jobs", headers=_auth_headers())
    assert len(response.json()) == 2


def test_cancel_unknown_job_is_404(app_and_client: TestClient) -> None:
    response = app_and_client.post("/api/jobs/does-not-exist/cancel", headers=_auth_headers())
    assert response.status_code == 404


# --- GUI routes and the token-exemption boundary ------------------------


def test_index_page_is_reachable_without_the_token(app_and_client: TestClient) -> None:
    # The one deliberate exception (security.md) — has to be reachable
    # before the browser has ever seen the token.
    response = app_and_client.get("/")
    assert response.status_code == 200
    assert "test-token-123" in response.text  # the page embeds it for htmx


def test_index_page_shows_setup_banner_when_not_fully_configured(
    app_and_client: TestClient,
) -> None:
    response = app_and_client.get("/")
    assert "/setup" in response.text
    assert "Setup isn't complete" in response.text


def test_index_page_hides_setup_banner_once_fully_configured(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="test-token-123", staging_path="/media/staging"),
    )
    config.jellyfin.enabled = True
    config.jellyfin.url = "http://jelly:8096"
    config.jellyfin.api_key = "jk"
    app = create_app(config, base_dir=tmp_path)
    client = TestClient(app)
    response = client.get("/")
    assert "Setup isn't complete" not in response.text


def test_index_page_has_no_permissive_cors_header(app_and_client: TestClient) -> None:
    # The safety argument for exempting "/" from the token depends on
    # this never being true — a cross-origin page's JS must not be able
    # to read the response and extract the token.
    response = app_and_client.get("/")
    assert "access-control-allow-origin" not in response.headers


def test_static_htmx_asset_is_reachable_without_the_token(app_and_client: TestClient) -> None:
    # Has to load via a plain <script> tag before htmx exists to attach
    # the token header to anything.
    response = app_and_client.get("/static/vendor/htmx.min.js")
    assert response.status_code == 200
    assert b"htmx" in response.content[:2000].lower()


def test_gui_jobs_fragment_requires_the_token() -> None:
    # Unlike "/", this returns real job data and must stay protected —
    # only the bare shell is exempt, not every GUI route.
    config = AppConfig(engine=EngineConfig(local_token="tok"))
    app = create_app(config)
    client = TestClient(app)
    assert client.get("/gui/jobs").status_code == 401
    assert client.get("/gui/jobs", headers={"X-Validatarr-Token": "tok"}).status_code == 200


def test_setup_page_is_reachable_without_the_token(app_and_client: TestClient) -> None:
    # No new access control in this PR — same trust level as "/".
    response = app_and_client.get("/setup")
    assert response.status_code == 200
    assert "test-token-123" in response.text


def test_setup_save_requires_jellyfin_and_staging_path(app_and_client: TestClient) -> None:
    response = app_and_client.post("/setup", data={})
    assert response.status_code == 400
    assert "Jellyfin" in response.text
    assert "staging" in response.text.lower()


def test_setup_save_persists_and_takes_effect_without_restart(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    config_path = tmp_path / "config.json"
    app = create_app(config, base_dir=tmp_path, config_path=config_path)
    client = TestClient(app)

    response = client.post(
        "/setup",
        data={
            "jellyfin_enabled": "on",
            "jellyfin_url": "http://jelly:8096",
            "jellyfin_api_key": "jk",
            "staging_path": "/media/staging",
        },
    )
    assert response.status_code == 200
    assert config.jellyfin.enabled is True
    assert config.jellyfin.url == "http://jelly:8096"
    assert config.engine.staging_path == "/media/staging"
    assert config_path.exists()

    reloaded = load_config(config_path)
    assert reloaded.jellyfin.url == "http://jelly:8096"
    assert reloaded.engine.staging_path == "/media/staging"


def test_setup_save_sets_a_password_hash_not_the_plaintext(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    app = create_app(config, base_dir=tmp_path, config_path=tmp_path / "config.json")
    client = TestClient(app)

    client.post(
        "/setup",
        data={
            "jellyfin_enabled": "on",
            "jellyfin_url": "http://jelly:8096",
            "jellyfin_api_key": "jk",
            "staging_path": "/media/staging",
            "new_password": "hunter2",
        },
    )
    assert config.engine.auth_password_hash is not None
    assert "hunter2" not in config.engine.auth_password_hash
    assert verify_password("hunter2", config.engine.auth_password_hash) is True


def test_setup_save_without_new_password_keeps_existing_hash(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    config.engine.auth_password_hash = hash_password("original")
    app = create_app(config, base_dir=tmp_path, config_path=tmp_path / "config.json")
    client = TestClient(app)

    client.post(
        "/setup",
        data={
            "jellyfin_enabled": "on",
            "jellyfin_url": "http://jelly:8096",
            "jellyfin_api_key": "jk",
            "staging_path": "/media/staging",
        },
    )
    assert verify_password("original", config.engine.auth_password_hash) is True


def test_regenerate_token_changes_the_live_token_without_restart(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    config_path = tmp_path / "config.json"
    app = create_app(config, base_dir=tmp_path, config_path=config_path)
    client = TestClient(app)

    # The old token works until regeneration.
    assert client.get("/api/status", headers=_auth_headers()).status_code == 200

    response = client.post("/setup/regenerate-token")
    assert response.status_code == 200
    new_token = config.engine.local_token
    assert new_token != "test-token-123"
    assert new_token in response.text

    # The old token stops working immediately — no restart needed.
    assert client.get("/api/status", headers=_auth_headers()).status_code == 401
    assert client.get("/api/status", headers={"X-Validatarr-Token": new_token}).status_code == 200
    assert load_config(config_path).engine.local_token == new_token


def test_gui_jobs_fragment_renders_created_job(app_and_client: TestClient) -> None:
    app_and_client.post(
        "/api/jobs", json={"folder": "/media/x", "entries": []}, headers=_auth_headers()
    )
    response = app_and_client.get("/gui/jobs", headers=_auth_headers())
    assert response.status_code == 200
    assert "/media/x" in response.text
    assert "queued" in response.text


# --- real end-to-end: create, start, poll to completion --------------


def test_start_job_runs_to_completion_end_to_end(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mkv"
    subprocess.run(  # noqa: S603
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:rate=24:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    config = AppConfig(engine=EngineConfig(local_token="tok"))
    state_dir = tmp_path / "state"
    app = create_app(config, base_dir=state_dir)
    client = TestClient(app)
    headers = {"X-Validatarr-Token": "tok"}

    created = client.post(
        "/api/jobs",
        json={
            "folder": str(tmp_path),
            "entries": [{"path": str(clip), "size": clip.stat().st_size, "mode": "check"}],
        },
        headers=headers,
    )
    job_id = created.json()["id"]

    client.post(f"/api/jobs/{job_id}/start", headers=headers)

    deadline = time.monotonic() + 15
    final_status = None
    while time.monotonic() < deadline:
        fetched = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if fetched["status"] in ("completed", "failed", "cancelled"):
            final_status = fetched
            break
        time.sleep(0.1)

    assert final_status is not None, "job did not finish in time"
    assert final_status["status"] == "completed"
    assert final_status["entries"][0]["status"] == "checked"
    assert final_status["progress"]["files"]["pct"] == 100.0
