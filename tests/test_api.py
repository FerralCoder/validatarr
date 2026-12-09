"""Tests for the engine's FastAPI app — the local-token enforcement and
the thin job CRUD/start/cancel path. Uses FastAPI's TestClient (in
memory, no real network), with a tmp_path state dir and a tiny real
synthetic clip for the one end-to-end test.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from validatarr.engine.api.main import create_app
from validatarr.engine.auth import hash_password, needs_rehash, verify_password
from validatarr.engine.config import AppConfig, EngineConfig, ServiceConfig, load_config


def _jellyfin_library_transport(*roots: str) -> httpx2.MockTransport:
    """A mocked Jellyfin reporting `roots` as its library locations —
    the path-allowlist's source of truth for /api/jobs (docs/design/
    security.md §1a). Covers the fixed test folders ("/media/x" etc.)
    used throughout this file that aren't testing the allowlist itself.
    """
    libraries = [{"Name": "lib", "Locations": list(roots)}]
    return httpx2.MockTransport(lambda request: httpx2.Response(200, json=libraries))


@pytest.fixture
def app_and_client(tmp_path: Path):
    config = AppConfig(
        engine=EngineConfig(local_token="test-token-123"),
        jellyfin=ServiceConfig(url="http://jf", api_key="jfkey", enabled=True),
    )
    app = create_app(
        config, base_dir=tmp_path, jellyfin_transport=_jellyfin_library_transport("/media")
    )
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
    # A folder that doesn't exist on disk scans as empty — the engine
    # builds the plan itself now, rather than taking caller-supplied
    # entries (see test_create_job_scans_real_folder below for the case
    # where the folder actually has files in it).
    payload = {"folder": "/media/TV/ShowA"}
    created = app_and_client.post("/api/jobs", json=payload, headers=_auth_headers())
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert created.json()["status"] == "queued"

    fetched = app_and_client.get(f"/api/jobs/{job_id}", headers=_auth_headers())
    assert fetched.status_code == 200
    assert fetched.json()["folder"] == "/media/TV/ShowA"
    assert fetched.json()["progress"]["files"]["total"] == 0


def test_create_job_scans_real_folder(tmp_path: Path) -> None:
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
    config = AppConfig(
        engine=EngineConfig(local_token="tok"),
        jellyfin=ServiceConfig(url="http://jf", api_key="jfkey", enabled=True),
    )
    app = create_app(
        config,
        base_dir=tmp_path / "state",
        jellyfin_transport=_jellyfin_library_transport(str(tmp_path)),
    )
    client = TestClient(app)
    headers = {"X-Validatarr-Token": "tok"}

    created = client.post("/api/jobs", json={"folder": str(tmp_path)}, headers=headers)
    assert created.status_code == 201
    body = created.json()
    assert body["progress"]["files"]["total"] == 1
    assert body["entries"][0]["path"] == str(clip)
    assert body["entries"][0]["mode"] == "check"  # no tracks need dropping


def test_get_unknown_job_is_404(app_and_client: TestClient) -> None:
    response = app_and_client.get("/api/jobs/does-not-exist", headers=_auth_headers())
    assert response.status_code == 404


def test_list_jobs_includes_created_jobs(app_and_client: TestClient) -> None:
    payload = {"folder": "/media/x"}
    app_and_client.post("/api/jobs", json=payload, headers=_auth_headers())
    app_and_client.post("/api/jobs", json=payload, headers=_auth_headers())
    response = app_and_client.get("/api/jobs", headers=_auth_headers())
    assert len(response.json()) == 2


def test_cancel_unknown_job_is_404(app_and_client: TestClient) -> None:
    response = app_and_client.post("/api/jobs/does-not-exist/cancel", headers=_auth_headers())
    assert response.status_code == 404


# --- GUI routes and the token-exemption boundary ------------------------


def test_index_page_shows_the_first_run_password_form_when_no_password_is_set(
    app_and_client: TestClient,
) -> None:
    response = app_and_client.get("/")
    assert response.status_code == 200
    assert "/auth/set-password" in response.text


def test_index_page_shows_login_when_a_password_is_set_but_no_session(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    response = client.get("/")
    assert response.status_code == 200
    assert "/auth/login" in response.text


def test_index_page_redirects_to_setup_when_wizard_incomplete(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    client.post("/auth/login", data={"password": "x"})
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/setup"


def test_index_page_shows_dashboard_once_authenticated_and_fully_configured(
    tmp_path: Path,
) -> None:
    config = AppConfig(
        engine=EngineConfig(
            local_token="test-token-123",
            auth_password_hash=hash_password("x"),
            staging_path="/media/staging",
        ),
    )
    config.jellyfin.enabled = True
    config.jellyfin.url = "http://jelly:8096"
    config.jellyfin.api_key = "jk"
    client = TestClient(create_app(config, base_dir=tmp_path))
    client.post("/auth/login", data={"password": "x"})
    response = client.get("/")
    assert response.status_code == 200
    assert "test-token-123" in response.text  # the page embeds it for htmx


def test_index_page_has_no_permissive_cors_header(app_and_client: TestClient) -> None:
    # The CSRF reasoning for exempting "/" from auth (security.md) depends
    # on this never being true — a cross-origin page's JS must not be
    # able to read the response.
    response = app_and_client.get("/")
    assert "access-control-allow-origin" not in response.headers


def test_static_htmx_asset_is_reachable_without_authentication(app_and_client: TestClient) -> None:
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


def test_setup_page_requires_authentication(app_and_client: TestClient) -> None:
    # Unlike PR #1, a session cookie survives plain navigation, so there
    # is no reason left to exempt this page.
    response = app_and_client.get("/setup")
    assert response.status_code == 401


def test_setup_page_reachable_with_the_token(app_and_client: TestClient) -> None:
    response = app_and_client.get("/setup", headers=_auth_headers())
    assert response.status_code == 200
    assert "test-token-123" in response.text


def test_setup_page_reachable_with_a_session(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    client.post("/auth/login", data={"password": "x"})
    assert client.get("/setup").status_code == 200


def test_setup_save_requires_jellyfin_and_staging_path(app_and_client: TestClient) -> None:
    response = app_and_client.post("/setup", data={}, headers=_auth_headers())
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
        headers=_auth_headers(),
    )
    assert response.status_code == 200
    assert config.jellyfin.enabled is True
    assert config.jellyfin.url == "http://jelly:8096"
    assert config.engine.staging_path == "/media/staging"
    assert config_path.exists()

    reloaded = load_config(config_path)
    assert reloaded.jellyfin.url == "http://jelly:8096"
    assert reloaded.engine.staging_path == "/media/staging"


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
        headers=_auth_headers(),
    )
    assert verify_password("original", config.engine.auth_password_hash) is True


def test_setup_save_changing_password_requires_the_current_one(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    config.engine.auth_password_hash = hash_password("original")
    app = create_app(config, base_dir=tmp_path, config_path=tmp_path / "config.json")
    client = TestClient(app)

    response = client.post(
        "/setup",
        data={
            "jellyfin_enabled": "on",
            "jellyfin_url": "http://jelly:8096",
            "jellyfin_api_key": "jk",
            "staging_path": "/media/staging",
            "current_password": "wrong",
            "new_password": "newpass",
        },
        headers=_auth_headers(),
    )
    assert response.status_code == 400
    assert "Current password is incorrect" in response.text
    assert verify_password("original", config.engine.auth_password_hash) is True


def test_setup_save_changing_password_with_the_correct_current_one(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    config.engine.auth_password_hash = hash_password("original")
    app = create_app(config, base_dir=tmp_path, config_path=tmp_path / "config.json")
    client = TestClient(app)

    response = client.post(
        "/setup",
        data={
            "jellyfin_enabled": "on",
            "jellyfin_url": "http://jelly:8096",
            "jellyfin_api_key": "jk",
            "staging_path": "/media/staging",
            "current_password": "original",
            "new_password": "newpass",
        },
        headers=_auth_headers(),
    )
    assert response.status_code == 200
    assert verify_password("newpass", config.engine.auth_password_hash) is True


def test_regenerate_token_changes_the_live_token_without_restart(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="test-token-123"))
    config_path = tmp_path / "config.json"
    app = create_app(config, base_dir=tmp_path, config_path=config_path)
    client = TestClient(app)

    # The old token works until regeneration.
    assert client.get("/api/status", headers=_auth_headers()).status_code == 200

    response = client.post("/setup/regenerate-token", headers=_auth_headers())
    assert response.status_code == 200
    new_token = config.engine.local_token
    assert new_token != "test-token-123"
    assert new_token in response.text

    # The old token stops working immediately — no restart needed.
    assert client.get("/api/status", headers=_auth_headers()).status_code == 401
    assert client.get("/api/status", headers={"X-Validatarr-Token": new_token}).status_code == 200
    assert load_config(config_path).engine.local_token == new_token


# --- /auth/*: first-run password setup, login, logout, lockout ---------


def test_set_password_creates_a_session_and_hashes_the_password(tmp_path: Path) -> None:
    config = AppConfig(engine=EngineConfig(local_token="tok"))
    client = TestClient(create_app(config, base_dir=tmp_path, config_path=tmp_path / "c.json"))

    response = client.post(
        "/auth/set-password", data={"password": "hunter2"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert "hunter2" not in (config.engine.auth_password_hash or "")
    assert verify_password("hunter2", config.engine.auth_password_hash or "") is True
    # The new session is immediately usable — no second login needed.
    assert client.get("/setup").status_code == 200


def test_set_password_is_self_closing_once_already_set(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    response = client.post("/auth/set-password", data={"password": "new"})
    assert response.status_code == 403
    assert verify_password("x", config.engine.auth_password_hash or "") is True


def test_login_with_correct_password_grants_a_session(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    response = client.post("/auth/login", data={"password": "x"}, follow_redirects=False)
    assert response.status_code == 303
    assert client.get("/setup").status_code == 200


def test_login_with_wrong_password_is_rejected(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    response = client.post("/auth/login", data={"password": "wrong"})
    assert response.status_code == 401
    assert client.get("/setup").status_code == 401


def test_login_is_locked_out_after_five_failures(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    for _ in range(5):
        client.post("/auth/login", data={"password": "wrong"})
    response = client.post("/auth/login", data={"password": "x"})  # even the real one
    assert response.status_code == 429


def test_login_rehashes_a_stale_hash_on_success(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(
            local_token="tok", auth_password_hash=hash_password("x", iterations=1000)
        )
    )
    client = TestClient(create_app(config, base_dir=tmp_path, config_path=tmp_path / "c.json"))
    assert needs_rehash(config.engine.auth_password_hash or "") is True
    client.post("/auth/login", data={"password": "x"})
    assert needs_rehash(config.engine.auth_password_hash or "") is False
    assert verify_password("x", config.engine.auth_password_hash or "") is True


def test_logout_drops_the_session(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok", auth_password_hash=hash_password("x"))
    )
    client = TestClient(create_app(config, base_dir=tmp_path))
    client.post("/auth/login", data={"password": "x"})
    assert client.get("/setup").status_code == 200
    client.post("/auth/logout")
    assert client.get("/setup").status_code == 401


# --- Origin/Referer defense-in-depth ------------------------------------


def test_mismatched_origin_is_rejected_even_with_a_valid_token(app_and_client: TestClient) -> None:
    response = app_and_client.post(
        "/api/jobs",
        json={"folder": "/media/x", "entries": []},
        headers={**_auth_headers(), "Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_matching_origin_is_accepted(app_and_client: TestClient) -> None:
    response = app_and_client.post(
        "/api/jobs",
        json={"folder": "/media/x", "entries": []},
        headers={**_auth_headers(), "Origin": "http://testserver"},
    )
    assert response.status_code == 201


def test_lookalike_origin_is_rejected_not_just_prefix_matched(app_and_client: TestClient) -> None:
    # A naive `origin.startswith(expected)` check would wrongly accept
    # this, since "http://testserver.evil.example" starts with
    # "http://testserver".
    response = app_and_client.post(
        "/api/jobs",
        json={"folder": "/media/x", "entries": []},
        headers={**_auth_headers(), "Origin": "http://testserver.evil.example"},
    )
    assert response.status_code == 403


def test_missing_origin_is_accepted(app_and_client: TestClient) -> None:
    # Non-browser clients (the MCP server, curl, this TestClient by
    # default) don't send Origin/Referer at all — CSRF is a browser
    # mechanism, so there's nothing to defend against here.
    response = app_and_client.post(
        "/api/jobs", json={"folder": "/media/x", "entries": []}, headers=_auth_headers()
    )
    assert response.status_code == 201


def test_gui_jobs_fragment_renders_created_job(app_and_client: TestClient) -> None:
    app_and_client.post("/api/jobs", json={"folder": "/media/x"}, headers=_auth_headers())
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

    config = AppConfig(
        engine=EngineConfig(local_token="tok"),
        jellyfin=ServiceConfig(url="http://jf", api_key="jfkey", enabled=True),
    )
    state_dir = tmp_path / "state"
    app = create_app(
        config, base_dir=state_dir, jellyfin_transport=_jellyfin_library_transport(str(tmp_path))
    )
    client = TestClient(app)
    headers = {"X-Validatarr-Token": "tok"}

    created = client.post("/api/jobs", json={"folder": str(tmp_path)}, headers=headers)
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


# --- Sonarr/Radarr manual import: preview/confirm --------------------


def test_import_preview_without_sonarr_configured_is_400(app_and_client: TestClient) -> None:
    response = app_and_client.post(
        "/api/sonarr/import/preview", json={"folder": "/staging"}, headers=_auth_headers()
    )
    assert response.status_code == 400


def test_import_preview_outside_staging_path_is_400(tmp_path: Path) -> None:
    # The import-preview allowlist is just the configured staging area,
    # not the *arr root-folder union build_plan uses — a folder outside
    # it must be rejected even with a fully-configured Sonarr.
    config = AppConfig(
        engine=EngineConfig(local_token="tok", staging_path=str(tmp_path / "staging")),
        sonarr=ServiceConfig(url="http://host:8989", api_key="sonarrkey"),
    )
    app = create_app(config, base_dir=tmp_path)
    client = TestClient(app)

    response = client.post(
        "/api/sonarr/import/preview",
        json={"folder": str(tmp_path / "elsewhere")},
        headers={"X-Validatarr-Token": "tok"},
    )
    assert response.status_code == 400


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "Confirmed on windows-latest CI (PR #8, run 48238230877): this "
        "two-node symlink loop doesn't make Path.resolve() raise at all "
        "on Windows, so the request proceeds past the allowlist check "
        "instead of 400ing — see the matching skip in tests/test_paths.py."
    ),
)
def test_import_preview_with_unresolvable_folder_is_400_not_500(tmp_path: Path) -> None:
    # A symlink loop makes Path.resolve() raise RuntimeError, not
    # ValueError — resolve_within normalizes that to ValueError so the
    # route's existing `except ValueError` catches it too, instead of a
    # pathological folder string surfacing as an unhandled 500.
    staging = tmp_path / "staging"
    staging.mkdir()
    loop_a = staging / "loop_a"
    loop_b = staging / "loop_b"
    loop_a.symlink_to(loop_b, target_is_directory=True)
    loop_b.symlink_to(loop_a, target_is_directory=True)

    config = AppConfig(
        engine=EngineConfig(local_token="tok", staging_path=str(staging)),
        sonarr=ServiceConfig(url="http://host:8989", api_key="sonarrkey"),
    )
    app = create_app(config, base_dir=tmp_path)
    client = TestClient(app)

    response = client.post(
        "/api/sonarr/import/preview",
        json={"folder": str(loop_a / "x")},
        headers={"X-Validatarr-Token": "tok"},
    )
    assert response.status_code == 400


def test_import_preview_and_confirm_round_trip(tmp_path: Path) -> None:
    call_log = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        call_log.append(request.url.path)
        if request.url.path == "/api/v3/manualimport":
            assert request.headers.get("x-api-key") == "sonarrkey"
            return httpx2.Response(200, json=[{"path": "/staging/ep1.mkv"}])
        if request.url.path == "/api/v3/command":
            return httpx2.Response(200, json={"id": 1, "status": "completed"})
        return httpx2.Response(200, json={"id": 1, "status": "completed"})

    config = AppConfig(
        engine=EngineConfig(local_token="tok", staging_path="/staging"),
        sonarr=ServiceConfig(url="http://host:8989", api_key="sonarrkey"),
    )
    app = create_app(
        config,
        base_dir=tmp_path,
        sonarr_transport=httpx2.MockTransport(handler),
    )
    client = TestClient(app)
    headers = {"X-Validatarr-Token": "tok"}

    preview = client.post(
        "/api/sonarr/import/preview", json={"folder": "/staging"}, headers=headers
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["files"] == [{"path": "/staging/ep1.mkv"}]
    token = body["token"]

    confirmed = client.post("/api/sonarr/import/confirm", json={"token": token}, headers=headers)
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "completed"


def test_import_confirm_unknown_token_is_404(tmp_path: Path) -> None:
    config = AppConfig(
        engine=EngineConfig(local_token="tok"),
        radarr=ServiceConfig(url="http://host:7878", api_key="radarrkey"),
    )
    app = create_app(
        config,
        base_dir=tmp_path,
        radarr_transport=httpx2.MockTransport(lambda r: httpx2.Response(500)),
    )
    client = TestClient(app)
    headers = {"X-Validatarr-Token": "tok"}

    response = client.post("/api/radarr/import/confirm", json={"token": "bogus"}, headers=headers)
    assert response.status_code == 404
