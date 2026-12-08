"""Job execution: runs a job's plan entries one at a time through
pass_runner.

Thin slice for the first prototype, per docs/design/testing-ci.md's
"First prototype's scope" — the real depth lives in pass_runner.py and
track_rules.py; this module's job is sequencing and status updates, not
deciding what to do to each file. Building a plan from a folder scan
(the "rescan procedure") lives in scan.py, and runs before a Job ever
reaches run_job() — a Job's entries are expected to already exist here.

Known thin-slice limitation: pause is only honored at entry boundaries
here, not via psutil.suspend() mid-file yet (engine-design.md's
pause/resume design) — fine for a prototype; wiring that up is a
follow-up once this runs as a real background job in the API layer
rather than a synchronous call.
"""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path

from validatarr.engine import state
from validatarr.engine.models import (
    HeldFile,
    HeldFileStatus,
    Job,
    JobStatus,
    Mode,
    PlanEntry,
    PlanEntryStatus,
)
from validatarr.engine.pass_runner import (
    probe_streams,
    process_check,
    process_encode,
    process_strip,
)

_HELD_STATUS_BY_ENTRY_STATUS = {
    PlanEntryStatus.DAMAGED: HeldFileStatus.DAMAGED,
    PlanEntryStatus.SUSPECT: HeldFileStatus.SUSPECT,
}


def _update_held_files(entry: PlanEntry, base_dir: Path | None) -> None:
    """Keeps held_files.json in sync with one entry's outcome: a
    damaged/suspect file is (re)held, and a previously-held file that
    came back clean (it had changed since, so scan.py let it through
    again) is released. A no-op for the common case — an ordinary file
    that was never held and isn't now.
    """
    held = state.load_held_files(base_dir)
    existing = next((h for h in held if h.path == entry.path), None)
    held_status = _HELD_STATUS_BY_ENTRY_STATUS.get(entry.status)
    if existing is None and held_status is None:
        return

    held = [h for h in held if h.path != entry.path]
    if held_status is not None:
        file_stat = Path(entry.path).stat()
        now = datetime.now(UTC)
        held.append(
            HeldFile(
                path=entry.path,
                size=file_stat.st_size,
                mtime=file_stat.st_mtime,
                status=held_status,
                message=entry.message,
                first_seen=existing.first_seen if existing else now,
                last_checked=now,
            )
        )
    state.save_held_files(held, base_dir)


def run_entry(
    entry: PlanEntry,
    tmp_dir: Path,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
) -> PlanEntry:
    """Run one plan entry through the right pass_runner function for
    its mode, and record the result on the entry itself.
    """
    path = Path(entry.path)
    if entry.mode == Mode.CHECK:
        result = process_check(path, ffmpeg_path=ffmpeg_path)
    else:
        info = probe_streams(path, ffprobe_path=ffprobe_path)
        if entry.mode == Mode.STRIP:
            result = process_strip(
                path,
                info.video_index,
                entry.keep_audio,
                entry.keep_subs,
                tmp_dir,
                ffmpeg_path,
                ffprobe_path,
            )
        else:  # Mode.ENCODE
            result = process_encode(
                path,
                info.video_index,
                entry.keep_audio,
                entry.keep_subs,
                entry.crf or 25,
                entry.preset or "medium",
                tmp_dir,
                ffmpeg_path,
                ffprobe_path,
            )
    entry.status = result.status
    entry.message = result.message
    return entry


def run_job(
    job: Job,
    base_dir: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
) -> Job:
    """Runs every PENDING entry in order, persisting progress after
    each one. Checking job.status before each entry is how an external
    cancel (set via the API, then persisted) takes effect between files.
    """
    job.status = JobStatus.RUNNING
    job.started_at = datetime.now(UTC)
    state.save_job(job, base_dir)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for entry in job.entries:
            if entry.status != PlanEntryStatus.PENDING:
                continue

            current_on_disk = state.load_job(job.id, base_dir)
            if current_on_disk is not None and current_on_disk.status == JobStatus.CANCELLED:
                job.status = JobStatus.CANCELLED
                break

            job.current_entry = entry.path
            state.save_job(job, base_dir)

            run_entry(entry, tmp_dir, ffmpeg_path, ffprobe_path)
            state.append_status_line(job.id, entry, base_dir)
            _update_held_files(entry, base_dir)
            state.save_job(job, base_dir)

    job.current_entry = None
    job.finished_at = datetime.now(UTC)
    if job.status != JobStatus.CANCELLED:
        job.status = JobStatus.COMPLETED
    state.save_job(job, base_dir)
    return job
