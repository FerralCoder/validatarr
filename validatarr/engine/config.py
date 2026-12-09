"""Local configuration: load/save ~/.validatarr/config.json.

See docs/user/configuration.md and docs/design/security.md for the
decisions this follows: an OS-agnostic path (Path.home(), not a
Windows-only %USERPROFILE% literal — see docs/design/architecture.md's
"Platform support" section), a local_token generated on first run, and
API keys/the token itself never logged or displayed in full.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from pydantic import BaseModel, Field

from validatarr.engine.track_rules import TrackRulesConfig

CONFIG_DIR_NAME = ".validatarr"
CONFIG_FILE_NAME = "config.json"
DEFAULT_ENGINE_PORT = 8787


class ServiceConfig(BaseModel):
    """One of sonarr/radarr/jellyfin's connection settings."""

    url: str = ""
    api_key: str = ""
    enabled: bool = False

    def is_configured(self) -> bool:
        return bool(self.url and self.api_key)

    def is_active(self) -> bool:
        """Configured *and* switched on — the setup page's "enabled"
        checkbox is independent of having a url+key saved, so a service
        can be fully configured but temporarily turned off.
        """
        return self.enabled and self.is_configured()


class EngineConfig(BaseModel):
    """The engine's own settings, not a remote service's."""

    port: int = DEFAULT_ENGINE_PORT
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    local_token: str | None = None
    staging_path: str | None = None
    auth_password_hash: str | None = None


class AppConfig(BaseModel):
    """The whole ~/.validatarr/config.json document."""

    sonarr: ServiceConfig = Field(default_factory=ServiceConfig)
    radarr: ServiceConfig = Field(default_factory=ServiceConfig)
    jellyfin: ServiceConfig = Field(default_factory=ServiceConfig)
    engine: EngineConfig = Field(default_factory=EngineConfig)
    track_rules: TrackRulesConfig = Field(default_factory=TrackRulesConfig)

    def is_fully_configured(self) -> bool:
        """Whether the setup wizard's minimum has been met.

        A media server (today, just Jellyfin — more may be supported
        later) is the one required piece; Sonarr/Radarr are optional
        additions a user may or may not run. A staging path is only
        required when Sonarr or Radarr is active — it exists purely as
        the manual-import allowlist root (`validatarr/engine/api/
        main.py`'s import-preview route), which isn't reachable at all
        in a Jellyfin-only setup, so there's nothing for it to validate
        against. Used by the GUI to decide whether to show the setup
        form instead of the normal dashboard (docs/user/configuration.md,
        "Setting it up").
        """
        any_arr_active = self.sonarr.is_active() or self.radarr.is_active()
        staging_ready = bool(self.engine.staging_path) if any_arr_active else True
        return self.jellyfin.is_active() and staging_ready

    def masked(self) -> dict:
        """A dict safe to return from GET /api/config or log.

        API keys and the local token are never displayed in full once
        saved (docs/user/configuration.md's "Notes" section).

        Finds *any* ServiceConfig field by type, rather than a hardcoded
        name list — a new service added later can't silently leak its
        key by being left out of a list someone forgot to update.
        """
        data = self.model_dump()
        for field_name, value in self:
            if isinstance(value, ServiceConfig):
                data[field_name]["api_key"] = _mask(data[field_name]["api_key"])
        data["engine"]["local_token"] = _mask(data["engine"]["local_token"])
        data["engine"]["auth_password_hash"] = _mask(data["engine"]["auth_password_hash"])
        return data


def _mask(value: str | None) -> str:
    if not value:
        return ""
    return "*" * min(len(value), 8)


def config_dir() -> Path:
    """~/.validatarr, resolved via the OS's own home directory.

    Works the same way on Windows (%USERPROFILE%) and Linux ($HOME) —
    deliberately not a hardcoded Windows path. See
    docs/design/architecture.md's "Platform support" section.
    """
    return Path.home() / CONFIG_DIR_NAME


def config_path() -> Path:
    return config_dir() / CONFIG_FILE_NAME


def load_config(path: Path | None = None) -> AppConfig:
    """Load the config file, or return all-defaults if it doesn't exist.

    A missing or incomplete file is not an error here — the GUI is
    responsible for noticing `is_fully_configured()` is False and
    showing the setup form. This function just reads what's there.
    """
    target = path or config_path()
    if not target.exists():
        return AppConfig()
    # utf-8-sig tolerates a leading UTF-8 BOM (e.g. from hand-editing
    # this file in Notepad on Windows) while reading a BOM-less file
    # identically to plain utf-8.
    with target.open("r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    return AppConfig.model_validate(raw)


def save_config(config: AppConfig, path: Path | None = None) -> None:
    """Write the config file atomically (temp file + os.replace).

    Atomic so a crash or concurrent read never sees a half-written file —
    the same pattern used throughout docs/design/engine-design.md's
    storage section.
    """
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(config.model_dump(), f, indent=2)
        f.write("\n")
    os.replace(tmp, target)


def ensure_local_token(config: AppConfig, path: Path | None = None) -> AppConfig:
    """Generate engine.local_token on first run if it's not already set.

    Every engine API route requires this token (docs/design/security.md)
    — binding to 127.0.0.1 alone doesn't stop another local process or a
    malicious webpage's request from reaching the engine.
    """
    if config.engine.local_token:
        return config
    config.engine.local_token = secrets.token_urlsafe(32)
    save_config(config, path)
    return config


def load_or_initialize_config(path: Path | None = None) -> AppConfig:
    """The real startup entry point: load, then ensure a token exists."""
    config = load_config(path)
    return ensure_local_token(config, path)
