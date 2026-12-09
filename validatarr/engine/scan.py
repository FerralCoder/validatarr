"""Folder scan / plan building: the "rescan procedure" behind
`POST /api/jobs` — see docs/design/engine-design.md's API surface
("the engine (re)builds the plan: probes new files, classifies tracks
to drop, picks a mode per file") and docs/design/media-pass-features.md
section 5 (tiny-savings policy, stale-record removal).

Every media file currently in the folder gets a plan entry — at minimum
mode=check, per the tiny-savings policy's "every file gets read once" —
except one already on the held-file list that hasn't changed since
(models.HeldFile.is_stale).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from validatarr.engine import paths, state
from validatarr.engine.config import AppConfig
from validatarr.engine.integrity import MEDIA_EXTENSIONS
from validatarr.engine.models import Mode, OptInFolder, PlanEntry, PlanEntryStatus
from validatarr.engine.pass_runner import StreamInfo, is_encode_eligible, probe_streams
from validatarr.engine.track_rules import decide_audio_tracks, decide_subtitle_tracks


def _opt_in_for(folder: str, opt_in_folders: list[OptInFolder]) -> OptInFolder | None:
    return next((f for f in opt_in_folders if f.path == folder), None)


def _decide_mode(
    info: StreamInfo, needs_drop: bool, opt_in: OptInFolder | None
) -> tuple[Mode, int | None, str | None]:
    """Encode wins over strip when both apply — the encode command maps
    only the kept tracks itself, so a dropped track is still dropped.
    """
    if opt_in is not None and is_encode_eligible(info):
        return Mode.ENCODE, opt_in.crf, opt_in.preset
    if needs_drop:
        return Mode.STRIP, None, None
    return Mode.CHECK, None, None


def build_plan(
    folder: str,
    config: AppConfig | None = None,
    base_dir: Path | None = None,
    ffprobe_path: str = "ffprobe",
    allowed_roots: list[str] | None = None,
) -> list[PlanEntry]:
    """(Re)builds a folder's plan from what's actually on disk right now.

    A file that fails to probe at all (not a media file, or genuinely
    unreadable) still gets a `failed` entry rather than aborting the
    whole scan — one bad file shouldn't hide every other file's plan.

    Raises `ValueError` (mapped to a 400 by the API route) if `folder`
    isn't within one of `allowed_roots` — the real fix for the CodeQL
    `py/path-injection` finding here, not a dismissed alert (docs/
    design/security.md §1a, `validatarr/engine/paths.py`). An empty/
    unset `allowed_roots` rejects every folder rather than allowing
    anything, matching `resolve_within`'s own fail-closed contract.

    Walks `resolved_folder` (resolve_within's own return value) rather
    than re-deriving a path from the raw `folder` string — CodeQL's
    taint tracking doesn't treat a validator called only for its
    exception as a sanitizing barrier on a variable used again
    afterwards; walking its actual return value gives it (and any
    reader) a real, explicit data-flow edge from validated to used.
    """
    resolved_folder = paths.resolve_within(folder, allowed_roots or [])
    config = config or AppConfig()
    opt_in = _opt_in_for(folder, state.load_opt_in_folders(base_dir))
    held_by_path = {h.path: h for h in state.remove_stale_held_files(base_dir)}

    entries: list[PlanEntry] = []
    for path in sorted(resolved_folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
            continue

        file_stat = path.stat()
        held = held_by_path.get(str(path))
        if held is not None and not held.is_stale(file_stat.st_size, file_stat.st_mtime):
            continue  # held and unchanged since — skip until it's replaced

        try:
            info = probe_streams(path, ffprobe_path=ffprobe_path)
        except (ValueError, subprocess.CalledProcessError) as exc:
            entries.append(
                PlanEntry(
                    path=str(path),
                    size=file_stat.st_size,
                    title=path.name,
                    status=PlanEntryStatus.FAILED,
                    message=str(exc),
                )
            )
            continue

        audio_decision = decide_audio_tracks(info.audio_tracks, config.track_rules)
        sub_decision = decide_subtitle_tracks(info.subtitle_tracks, config.track_rules)
        needs_drop = bool(audio_decision.drop or sub_decision.drop)
        mode, crf, preset = _decide_mode(info, needs_drop, opt_in)

        entries.append(
            PlanEntry(
                path=str(path),
                size=file_stat.st_size,
                title=path.name,
                keep_audio=audio_decision.keep,
                drop_audio=audio_decision.drop,
                keep_subs=sub_decision.keep,
                drop_subs=sub_decision.drop,
                mode=mode,
                crf=crf,
                preset=preset,
            )
        )

    return entries
