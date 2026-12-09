"""Path-allowlist enforcement: the real fix for the CodeQL
`py/path-injection` finding on the folder-scan PR (docs/design/
security.md §1a, PR #3) — a resolved-path containment check, not a
dismissed alert.

Known limitation, not addressed here: if Sonarr/Radarr run in a
container with a different filesystem view than the engine itself (see
`remote_path_mappings()` on `SonarrClient`/`RadarrClient`, which exists
precisely because this project already hit that mismatch for manual-
import), a root folder path they report may not be directly comparable
to a path the engine sees on its own host. This module does no such
translation — callers feeding it `get_root_folders()`'s output are
assuming engine and *arr agree on paths, same as the rest of this
codebase already does for manual-import today.
"""

from __future__ import annotations

import os
from pathlib import Path


def resolve_within(folder: str, allowed_roots: list[str]) -> Path:
    """Resolves `folder` and verifies it's one of `allowed_roots`, or a
    subdirectory of one — resolving *before* comparing closes the
    symlink-escape gap a raw string-prefix check would leave open.
    `os.path.normcase` makes the comparison case-insensitive on
    Windows, this project's primary target, without affecting Linux
    (where `normcase` is a no-op).

    Raises `ValueError` if `folder` isn't inside any allowed root —
    including when `allowed_roots` is empty, which is the correct
    fail-closed default rather than treating "nothing configured" as
    "anything goes." Also raises `ValueError` (never a bare `OSError`/
    `RuntimeError`) for a `folder` that can't be resolved at all, e.g.
    a symlink loop — `Path.resolve()` wraps that case in `RuntimeError`
    rather than `OSError`, an easy case for a caller's `except OSError`
    to miss, so it's normalized here instead of leaving every caller to
    know about that pathlib quirk.
    """
    try:
        resolved = Path(folder).resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"{folder!r} could not be resolved: {exc}") from exc
    resolved_cased = os.path.normcase(str(resolved))
    for root in allowed_roots:
        root_resolved_cased = os.path.normcase(str(Path(root).resolve()))
        if resolved_cased == root_resolved_cased or resolved_cased.startswith(
            root_resolved_cased + os.sep
        ):
            return resolved
    raise ValueError(f"{folder!r} is not within an allowed root")
