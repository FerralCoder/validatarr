"""Tests for validatarr.engine.config.

Every test uses a temp path, never the real ~/.validatarr/config.json —
see docs/design/testing-ci.md's fixture policy.
"""

from __future__ import annotations

from pathlib import Path

from validatarr.engine.config import (
    AppConfig,
    EngineConfig,
    ServiceConfig,
    ensure_local_token,
    load_config,
    load_or_initialize_config,
    save_config,
)


def test_load_missing_file_returns_defaults(tmp_path: Path) -> None:
    config = load_config(tmp_path / "config.json")
    assert config == AppConfig()
    assert config.is_fully_configured() is False


def test_save_then_load_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    original = AppConfig(
        sonarr=ServiceConfig(url="http://host:8989", api_key="sk"),
        radarr=ServiceConfig(url="http://host:7878", api_key="rk"),
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=True),
        engine=EngineConfig(port=9000, staging_path="/media/staging"),
    )
    save_config(original, path)
    loaded = load_config(path)
    assert loaded == original
    assert loaded.is_fully_configured() is True


def test_load_tolerates_a_leading_utf8_bom(tmp_path: Path) -> None:
    # Notepad on Windows saves UTF-8 files with a BOM by default, and
    # config.json is documented as hand-editable (docs/user/configuration.md).
    path = tmp_path / "config.json"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"engine": {"port": 9000}}')

    config = load_config(path)

    assert config.engine.port == 9000


def test_save_is_atomic_no_leftover_tmp_file(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    save_config(AppConfig(), path)
    assert path.exists()
    assert not path.with_suffix(".json.tmp").exists()


def test_ensure_local_token_generates_once(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    config = AppConfig()
    assert config.engine.local_token is None

    config = ensure_local_token(config, path)
    token = config.engine.local_token
    assert token is not None
    assert len(token) > 20  # secrets.token_urlsafe(32) produces a long string

    # Persisted, not just in memory.
    reloaded = load_config(path)
    assert reloaded.engine.local_token == token


def test_ensure_local_token_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    config = ensure_local_token(AppConfig(), path)
    first_token = config.engine.local_token

    config_again = ensure_local_token(config, path)
    assert config_again.engine.local_token == first_token


def test_load_or_initialize_config_creates_token_on_first_run(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.json"
    assert not path.exists()

    config = load_or_initialize_config(path)
    assert config.engine.local_token is not None
    assert path.exists()


def test_masked_never_shows_real_secrets(tmp_path: Path) -> None:
    config = AppConfig(
        sonarr=ServiceConfig(url="http://host:8989", api_key="supersecretkey"),
        engine=EngineConfig(auth_password_hash="pbkdf2_sha512$1$salt$hash"),
    )
    config = ensure_local_token(config, tmp_path / "config.json")

    masked = config.masked()
    assert "supersecretkey" not in str(masked)
    assert config.engine.local_token not in str(masked["engine"]["local_token"])
    assert "pbkdf2_sha512$1$salt$hash" not in str(masked)
    # The url itself is not a secret and should still be visible.
    assert masked["sonarr"]["url"] == "http://host:8989"


def test_service_config_is_configured_requires_both_fields() -> None:
    assert ServiceConfig().is_configured() is False
    assert ServiceConfig(url="http://x").is_configured() is False
    assert ServiceConfig(api_key="k").is_configured() is False
    assert ServiceConfig(url="http://x", api_key="k").is_configured() is True


def test_is_fully_configured_true_when_jellyfin_active_and_staging_path_set() -> None:
    config = AppConfig(
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=True),
        engine=EngineConfig(staging_path="/media/staging"),
    )
    assert config.is_fully_configured() is True


def test_is_fully_configured_false_when_jellyfin_configured_but_not_enabled() -> None:
    config = AppConfig(
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=False),
        engine=EngineConfig(staging_path="/media/staging"),
    )
    assert config.is_fully_configured() is False


def test_is_fully_configured_true_without_staging_path_when_no_arr_active() -> None:
    # staging_path only exists for manual-import's allowlist, which isn't
    # reachable at all without Sonarr/Radarr — nothing for it to guard
    # in a Jellyfin-only setup, so it shouldn't block the wizard.
    config = AppConfig(
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=True),
    )
    assert config.sonarr.is_configured() is False
    assert config.radarr.is_configured() is False
    assert config.is_fully_configured() is True


def test_is_fully_configured_false_when_sonarr_active_without_staging_path() -> None:
    config = AppConfig(
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=True),
        sonarr=ServiceConfig(url="http://host:8989", api_key="sk", enabled=True),
    )
    assert config.is_fully_configured() is False


def test_is_fully_configured_false_when_radarr_active_without_staging_path() -> None:
    config = AppConfig(
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=True),
        radarr=ServiceConfig(url="http://host:7878", api_key="rk", enabled=True),
    )
    assert config.is_fully_configured() is False


def test_is_fully_configured_does_not_require_sonarr_or_radarr() -> None:
    config = AppConfig(
        jellyfin=ServiceConfig(url="http://host:8096", api_key="jk", enabled=True),
        engine=EngineConfig(staging_path="/media/staging"),
    )
    assert config.sonarr.is_configured() is False
    assert config.radarr.is_configured() is False
    assert config.is_fully_configured() is True


def test_service_config_is_active_requires_enabled_and_configured() -> None:
    assert ServiceConfig(url="http://x", api_key="k").is_active() is False
    assert ServiceConfig(url="http://x", api_key="k", enabled=True).is_active() is True
    assert ServiceConfig(enabled=True).is_active() is False
