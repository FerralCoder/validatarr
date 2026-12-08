"""Tests for validatarr.engine.job_queue — a light but real smoke test
per the "thin slice" scope for this module (docs/design/testing-ci.md).
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from validatarr.engine import state
from validatarr.engine.job_queue import run_job
from validatarr.engine.models import (
    HeldFile,
    HeldFileStatus,
    Job,
    JobStatus,
    Mode,
    PlanEntry,
    PlanEntryStatus,
)


@pytest.fixture
def tiny_clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mkv"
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
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return path


def test_run_job_check_mode_completes_and_persists(tmp_path: Path, tiny_clip: Path) -> None:
    state_dir = tmp_path / "state"
    job = Job.new(folder=str(tiny_clip.parent))
    job.entries = [PlanEntry(path=str(tiny_clip), size=tiny_clip.stat().st_size, mode=Mode.CHECK)]

    result = run_job(job, base_dir=state_dir)

    assert result.status == JobStatus.COMPLETED
    assert result.entries[0].status == PlanEntryStatus.CHECKED
    assert result.current_entry is None
    assert result.finished_at is not None

    reloaded = state.load_job(job.id, state_dir)
    assert reloaded is not None
    assert reloaded.status == JobStatus.COMPLETED

    status_lines = state.read_status_lines(job.id, state_dir)
    assert len(status_lines) == 1
    assert status_lines[0].status == PlanEntryStatus.CHECKED


def test_run_job_respects_external_cancel_between_entries(
    tmp_path: Path, tiny_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A real external cancel happens *while run_job is already running*
    # (it overwrites on-disk status to RUNNING as its very first action,
    # so seeding CANCELLED beforehand would just get clobbered). Rather
    # than race real timing against a background thread, patch the
    # mid-loop disk-read itself to simulate the second check landing
    # after an external cancel — deterministic, exercises the exact
    # code path run_job uses to notice it.
    state_dir = tmp_path / "state"
    job = Job.new(folder=str(tiny_clip.parent))
    job.entries = [
        PlanEntry(path=str(tiny_clip), size=1, mode=Mode.CHECK),
        PlanEntry(path=str(tiny_clip), size=1, mode=Mode.CHECK),
    ]

    real_load_job = state.load_job
    call_count = {"n": 0}

    def load_job_then_cancel(job_id: str, base_dir: Path | None = None) -> Job | None:
        call_count["n"] += 1
        loaded = real_load_job(job_id, base_dir)
        if call_count["n"] == 2 and loaded is not None:
            loaded.status = JobStatus.CANCELLED  # simulates an external cancel call
        return loaded

    monkeypatch.setattr(state, "load_job", load_job_then_cancel)

    result = run_job(job, base_dir=state_dir)

    assert result.status == JobStatus.CANCELLED
    assert result.entries[0].status == PlanEntryStatus.CHECKED  # first one still ran
    assert result.entries[1].status == PlanEntryStatus.PENDING  # never reached


def test_run_job_holds_a_damaged_file(tmp_path: Path, tiny_clip: Path) -> None:
    state_dir = tmp_path / "state"
    clip_bytes = tiny_clip.read_bytes()
    path = tmp_path / "truncated.mkv"
    path.write_bytes(clip_bytes[: len(clip_bytes) // 2])
    job = Job.new(folder=str(tmp_path))
    job.entries = [PlanEntry(path=str(path), size=path.stat().st_size, mode=Mode.CHECK)]

    result = run_job(job, base_dir=state_dir)

    assert result.entries[0].status in (PlanEntryStatus.DAMAGED, PlanEntryStatus.SUSPECT)
    held = state.load_held_files(state_dir)
    assert len(held) == 1
    assert held[0].path == str(path)
    assert held[0].status.value == result.entries[0].status.value


def test_run_job_releases_a_held_file_once_it_comes_back_clean(
    tmp_path: Path, tiny_clip: Path
) -> None:
    state_dir = tmp_path / "state"
    file_stat = tiny_clip.stat()
    state.save_held_files(
        [
            HeldFile(
                path=str(tiny_clip),
                size=file_stat.st_size,
                mtime=file_stat.st_mtime,
                status=HeldFileStatus.SUSPECT,
                message="previously flagged",
                first_seen=datetime.now(UTC),
                last_checked=datetime.now(UTC),
            )
        ],
        state_dir,
    )
    job = Job.new(folder=str(tiny_clip.parent))
    job.entries = [PlanEntry(path=str(tiny_clip), size=file_stat.st_size, mode=Mode.CHECK)]

    result = run_job(job, base_dir=state_dir)

    assert result.entries[0].status == PlanEntryStatus.CHECKED
    assert state.load_held_files(state_dir) == []
