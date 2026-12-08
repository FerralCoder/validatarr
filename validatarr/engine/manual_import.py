"""The Sonarr/Radarr manual-import write path.

See docs/design/service-integration.md's "Manual import (Sonarr) —
verified write path" section for the exact mechanics this follows
(scan, then execute, then poll), and docs/design/mcp-tools.md's
cross-cutting "preview, then confirm with a token" principle for why
this is two calls, not one: `preview_import` freezes a scan result
behind a token; `confirm_import` executes precisely that frozen
result, never a re-scan, and only within the token's window.

Out of scope here (a separate preview/confirm feature of its own, per
media-pass-features.md section 9's conclusion): the stray-sidecar
cleanup that must run after every import, since Sonarr/Radarr don't
reliably do it themselves.
"""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from validatarr.engine.clients.radarr import RadarrClient
from validatarr.engine.clients.sonarr import SonarrClient

TOKEN_EXPIRY = timedelta(minutes=10)
DEFAULT_POLL_INTERVAL_SECONDS = 1.0
DEFAULT_POLL_TIMEOUT_SECONDS = 120.0

# Any other status (completed, failed, aborted, ...) ends the poll —
# listing the two known non-terminal ones is more robust than trying to
# enumerate every terminal one Sonarr/Radarr might report.
_NON_TERMINAL_COMMAND_STATUSES = {"queued", "started"}


class ImportTokenError(Exception):
    """Raised by confirm_import for an unknown or expired token."""


class ImportPreview(BaseModel):
    token: str
    folder: str
    files: list[dict]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def is_expired(self) -> bool:
        return datetime.now(UTC) - self.created_at > TOKEN_EXPIRY


# In-memory only — a preview is a short-lived snapshot of one scan, not
# state worth persisting across an engine restart (the 10-minute token
# window already assumes it won't outlive one run).
_previews: dict[str, ImportPreview] = {}


async def preview_import(client: SonarrClient | RadarrClient, folder: str) -> ImportPreview:
    """Scans `folder` and freezes the result behind a confirmation
    token. Nothing is imported yet.
    """
    files = await client.manual_import_scan(folder)
    preview = ImportPreview(token=secrets.token_urlsafe(24), folder=folder, files=files)
    _previews[preview.token] = preview
    return preview


async def confirm_import(
    client: SonarrClient | RadarrClient,
    token: str,
    import_mode: str = "move",
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
    poll_timeout: float = DEFAULT_POLL_TIMEOUT_SECONDS,
) -> dict:
    """Executes exactly the previously-previewed scan result.

    One-time use: the token is consumed whether the import succeeds or
    not, since re-running against a now-stale scan result isn't safe
    either way — a fresh problem needs a fresh preview.
    """
    preview = _previews.pop(token, None)
    if preview is None or preview.is_expired():
        raise ImportTokenError("unknown or expired import token")

    command = await client.execute_manual_import(preview.files, import_mode=import_mode)
    return await _wait_for_command(client, command["id"], poll_interval, poll_timeout)


async def _wait_for_command(
    client: SonarrClient | RadarrClient,
    command_id: int,
    poll_interval: float,
    poll_timeout: float,
) -> dict:
    loop = asyncio.get_event_loop()
    deadline = loop.time() + poll_timeout
    while True:
        command = await client.get_command(command_id)
        if command.get("status") not in _NON_TERMINAL_COMMAND_STATUSES:
            return command
        if loop.time() >= deadline:
            return command  # gives up and returns the last-seen state, not an error
        await asyncio.sleep(poll_interval)
