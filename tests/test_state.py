"""Tests for validatarr.engine.state — always against tmp_path, never
the real ~/.validatarr/state/.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from validatarr.engine import state
from validatarr.engine.models import (
    HeldFile,
    HeldFileStatus,
    Job,
    Mode,
    OptInFolder,
    PlanEntry,
    PlanEntryStatus,
)


def test_opt_in_folders_round_trip(tmp_path: Path) -> None:
    folders = [
        OptInFolder(path="/media/TV/ShowA", crf=25, preset="medium"),
        OptInFolder(path="/media/TV/Other", crf=23, preset="slow"),
    ]
    state.save_opt_in_folders(folders, tmp_path)
    loaded = state.load_opt_in_folders(tmp_path)
    assert loaded == folders


def test_opt_in_folders_missing_file_returns_empty_list(tmp_path: Path) -> None:
    assert state.load_opt_in_folders(tmp_path) == []


def test_opt_in_folders_tolerates_a_leading_utf8_bom(tmp_path: Path) -> None:
    # These files are documented as human-inspectable (state.py's module
    # docstring); Notepad on Windows saves UTF-8 files with a BOM by
    # default.
    path = state.opt_in_folders_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = b'[{"path": "/media/TV/ShowA", "crf": 25, "preset": "medium"}]'
    path.write_bytes(b"\xef\xbb\xbf" + body)

    loaded = state.load_opt_in_folders(tmp_path)

    assert loaded == [OptInFolder(path="/media/TV/ShowA", crf=25, preset="medium")]


def test_held_files_round_trip(tmp_path: Path) -> None:
    held = [
        HeldFile(
            path="/media/a.mkv",
            size=100,
            mtime=1.0,
            status=HeldFileStatus.DAMAGED,
            first_seen=datetime.now(UTC),
            last_checked=datetime.now(UTC),
        )
    ]
    state.save_held_files(held, tmp_path)
    loaded = state.load_held_files(tmp_path)
    assert len(loaded) == 1
    assert loaded[0].path == "/media/a.mkv"
    assert loaded[0].status == HeldFileStatus.DAMAGED


def test_remove_stale_held_files_drops_missing_files(tmp_path: Path) -> None:
    real_file = tmp_path / "exists.mkv"
    real_file.write_bytes(b"x")
    held = [
        HeldFile(
            path=str(real_file),
            size=1,
            mtime=1.0,
            status=HeldFileStatus.DAMAGED,
            first_seen=datetime.now(UTC),
            last_checked=datetime.now(UTC),
        ),
        HeldFile(
            path=str(tmp_path / "gone.mkv"),  # never created
            size=1,
            mtime=1.0,
            status=HeldFileStatus.SUSPECT,
            first_seen=datetime.now(UTC),
            last_checked=datetime.now(UTC),
        ),
    ]
    state.save_held_files(held, tmp_path)

    kept = state.remove_stale_held_files(tmp_path)
    assert len(kept) == 1
    assert kept[0].path == str(real_file)

    # And the removal was actually persisted, not just returned.
    reloaded = state.load_held_files(tmp_path)
    assert len(reloaded) == 1


def test_remove_stale_held_files_is_noop_when_nothing_stale(tmp_path: Path) -> None:
    real_file = tmp_path / "exists.mkv"
    real_file.write_bytes(b"x")
    held = [
        HeldFile(
            path=str(real_file),
            size=1,
            mtime=1.0,
            status=HeldFileStatus.DAMAGED,
            first_seen=datetime.now(UTC),
            last_checked=datetime.now(UTC),
        )
    ]
    state.save_held_files(held, tmp_path)
    kept = state.remove_stale_held_files(tmp_path)
    assert len(kept) == 1


def test_job_round_trip(tmp_path: Path) -> None:
    job = Job.new(folder="/media/TV/ShowA")
    job.entries = [PlanEntry(path="a.mkv", size=100, mode=Mode.STRIP)]
    state.save_job(job, tmp_path)

    loaded = state.load_job(job.id, tmp_path)
    assert loaded is not None
    assert loaded.id == job.id
    assert loaded.folder == job.folder
    assert len(loaded.entries) == 1


def test_load_job_missing_returns_none(tmp_path: Path) -> None:
    assert state.load_job("does-not-exist", tmp_path) is None


def test_list_job_ids(tmp_path: Path) -> None:
    job1 = Job.new(folder="/a")
    job2 = Job.new(folder="/b")
    state.save_job(job1, tmp_path)
    state.save_job(job2, tmp_path)
    ids = state.list_job_ids(tmp_path)
    assert sorted(ids) == sorted([job1.id, job2.id])


def test_list_job_ids_empty_when_no_jobs_dir(tmp_path: Path) -> None:
    assert state.list_job_ids(tmp_path) == []


def test_append_and_read_status_lines(tmp_path: Path) -> None:
    job = Job.new(folder="/media/x")
    entry1 = PlanEntry(path="a.mkv", size=1, status=PlanEntryStatus.DONE)
    entry2 = PlanEntry(path="b.mkv", size=2, status=PlanEntryStatus.DAMAGED)

    state.append_status_line(job.id, entry1, tmp_path)
    state.append_status_line(job.id, entry2, tmp_path)

    lines = state.read_status_lines(job.id, tmp_path)
    assert len(lines) == 2
    assert lines[0].path == "a.mkv"
    assert lines[1].status == PlanEntryStatus.DAMAGED


def test_read_status_lines_missing_file_returns_empty(tmp_path: Path) -> None:
    assert state.read_status_lines("no-such-job", tmp_path) == []


def test_ensure_dirs_creates_jobs_directory(tmp_path: Path) -> None:
    assert not (tmp_path / "jobs").exists()
    state.ensure_dirs(tmp_path)
    assert (tmp_path / "jobs").is_dir()
