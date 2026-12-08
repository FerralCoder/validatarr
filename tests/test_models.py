"""Tests for validatarr.engine.models."""

from __future__ import annotations

from validatarr.engine.models import (
    HeldFile,
    HeldFileStatus,
    Job,
    JobStatus,
    Mode,
    PlanEntry,
    PlanEntryStatus,
    Progress,
)


def test_job_new_generates_id_and_timestamp() -> None:
    job = Job.new(folder="/media/TV Shows/Example")
    assert job.id
    assert job.folder == "/media/TV Shows/Example"
    assert job.status == JobStatus.QUEUED
    assert job.created_at is not None
    assert job.started_at is None


def test_progress_empty_entries_is_zero_not_divide_by_zero() -> None:
    progress = Progress.from_entries([])
    assert progress.files.total == 0
    assert progress.files.pct == 0.0
    assert progress.bytes.pct == 0.0


def test_progress_counts_pending_as_incomplete() -> None:
    entries = [
        PlanEntry(path="a.mkv", size=100, status=PlanEntryStatus.PENDING),
        PlanEntry(path="b.mkv", size=200, status=PlanEntryStatus.PENDING),
    ]
    progress = Progress.from_entries(entries)
    assert progress.files.total == 2
    assert progress.files.complete == 0
    assert progress.files.remaining == 2
    assert progress.bytes.total == 300
    assert progress.bytes.complete == 0


def test_progress_counts_damaged_and_suspect_as_complete() -> None:
    # A damaged/suspect file was read and judged — it's "done" for this
    # job's own progress, even though it then goes onto the held list.
    entries = [
        PlanEntry(path="a.mkv", size=100, status=PlanEntryStatus.DAMAGED),
        PlanEntry(path="b.mkv", size=200, status=PlanEntryStatus.SUSPECT),
        PlanEntry(path="c.mkv", size=300, status=PlanEntryStatus.PENDING),
    ]
    progress = Progress.from_entries(entries)
    assert progress.files.complete == 2
    assert progress.files.remaining == 1
    assert progress.bytes.complete == 300  # 100 + 200
    assert progress.bytes.remaining == 300  # the pending 300-byte file


def test_progress_pct_rounds_to_one_decimal() -> None:
    entries = [
        PlanEntry(path="a.mkv", size=1, status=PlanEntryStatus.DONE),
        PlanEntry(path="b.mkv", size=1, status=PlanEntryStatus.PENDING),
        PlanEntry(path="c.mkv", size=1, status=PlanEntryStatus.PENDING),
    ]
    progress = Progress.from_entries(entries)
    assert progress.files.pct == 33.3


def test_job_progress_is_computed_from_current_entries() -> None:
    job = Job.new(folder="/media/x")
    job.entries = [PlanEntry(path="a.mkv", size=100, status=PlanEntryStatus.DONE)]
    assert job.progress.files.total == 1
    assert job.progress.files.complete == 1

    # Mutating entries changes the computed progress — it's never stale.
    job.entries.append(PlanEntry(path="b.mkv", size=100, status=PlanEntryStatus.PENDING))
    assert job.progress.files.total == 2
    assert job.progress.files.complete == 1


def test_job_serializes_progress_in_model_dump() -> None:
    job = Job.new(folder="/media/x")
    job.entries = [PlanEntry(path="a.mkv", size=100, status=PlanEntryStatus.DONE)]
    dumped = job.model_dump(mode="json")
    assert dumped["progress"]["files"]["total"] == 1
    assert dumped["progress"]["files"]["pct"] == 100.0


def test_plan_entry_mode_defaults_to_check() -> None:
    entry = PlanEntry(path="a.mkv", size=1)
    assert entry.mode == Mode.CHECK
    assert entry.status == PlanEntryStatus.PENDING
    assert entry.is_terminal is False


def test_held_file_is_stale_when_size_or_mtime_differs() -> None:
    from datetime import UTC, datetime

    held = HeldFile(
        path="a.mkv",
        size=1000,
        mtime=12345.0,
        status=HeldFileStatus.DAMAGED,
        first_seen=datetime.now(UTC),
        last_checked=datetime.now(UTC),
    )
    assert held.is_stale(current_size=1000, current_mtime=12345.0) is False
    assert held.is_stale(current_size=999, current_mtime=12345.0) is True
    assert held.is_stale(current_size=1000, current_mtime=99999.0) is True
