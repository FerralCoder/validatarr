"""Tests for validatarr.engine.scan — the folder-scan / plan-building
"rescan procedure" behind POST /api/jobs. Real synthetic ffmpeg clips
per docs/design/testing-ci.md's fixture policy, never real media.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from validatarr.engine import state
from validatarr.engine.config import AppConfig
from validatarr.engine.models import HeldFile, HeldFileStatus, Mode, OptInFolder, PlanEntryStatus
from validatarr.engine.scan import build_plan


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, capture_output=True, text=True, check=True)  # noqa: S603


@pytest.fixture(scope="module")
def clean_clip_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A plain clip with no audio/subtitle tracks at all — nothing for
    track_rules to drop, so it should always land on mode=check.
    """
    base = tmp_path_factory.mktemp("clean_source")
    path = base / "source.mkv"
    _run(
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
        ]
    )
    return path.read_bytes()


@pytest.fixture(scope="module")
def multi_audio_clip_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """English + French audio — track_rules drops the French track, so
    this should land on mode=strip (not opted into encode).
    """
    base = tmp_path_factory.mktemp("multi_audio_source")
    path = base / "source.mkv"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:rate=24:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=1",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:1",
            "language=fra",
            str(path),
        ]
    )
    return path.read_bytes()


def test_build_plan_scans_recursively_and_checks_clean_file(
    tmp_path: Path, clean_clip_bytes: bytes
) -> None:
    nested = tmp_path / "Show" / "Season 01"
    nested.mkdir(parents=True)
    clip = nested / "ep1.mkv"
    clip.write_bytes(clean_clip_bytes)

    entries = build_plan(str(tmp_path), base_dir=tmp_path / "state", allowed_roots=[str(tmp_path)])

    assert len(entries) == 1
    assert entries[0].path == str(clip)
    assert entries[0].mode == Mode.CHECK
    assert entries[0].keep_audio == []
    assert entries[0].drop_audio == []


def test_build_plan_ignores_non_media_files(tmp_path: Path, clean_clip_bytes: bytes) -> None:
    (tmp_path / "clip.mkv").write_bytes(clean_clip_bytes)
    (tmp_path / "poster.jpg").write_bytes(b"not a real image, doesn't matter")
    (tmp_path / "notes.txt").write_text("hello")

    entries = build_plan(str(tmp_path), base_dir=tmp_path / "state", allowed_roots=[str(tmp_path)])

    assert [e.path for e in entries] == [str(tmp_path / "clip.mkv")]


def test_build_plan_strips_foreign_audio_when_not_opted_in(
    tmp_path: Path, multi_audio_clip_bytes: bytes
) -> None:
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(multi_audio_clip_bytes)

    entries = build_plan(str(tmp_path), base_dir=tmp_path / "state", allowed_roots=[str(tmp_path)])

    assert len(entries) == 1
    assert entries[0].mode == Mode.STRIP
    assert entries[0].keep_audio == [1]  # eng
    assert entries[0].drop_audio == [2]  # fra


def test_build_plan_encodes_when_folder_is_opted_in_and_eligible(
    tmp_path: Path, clean_clip_bytes: bytes
) -> None:
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(clean_clip_bytes)
    state.save_opt_in_folders(
        [OptInFolder(path=str(tmp_path), crf=22, preset="slow")], tmp_path / "state"
    )

    entries = build_plan(str(tmp_path), base_dir=tmp_path / "state", allowed_roots=[str(tmp_path)])

    assert len(entries) == 1
    assert entries[0].mode == Mode.ENCODE
    assert entries[0].crf == 22
    assert entries[0].preset == "slow"


def test_build_plan_skips_held_file_until_it_changes(
    tmp_path: Path, clean_clip_bytes: bytes
) -> None:
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(clean_clip_bytes)
    file_stat = clip.stat()
    base_dir = tmp_path / "state"
    state.save_held_files(
        [
            HeldFile(
                path=str(clip),
                size=file_stat.st_size,
                mtime=file_stat.st_mtime,
                status=HeldFileStatus.DAMAGED,
                message="truncated",
                first_seen=datetime.now(UTC),
                last_checked=datetime.now(UTC),
            )
        ],
        base_dir,
    )

    assert build_plan(str(tmp_path), base_dir=base_dir, allowed_roots=[str(tmp_path)]) == []

    # The file gets replaced in place (different size) — scan.py should
    # stop skipping it, per models.HeldFile.is_stale.
    clip.write_bytes(clean_clip_bytes + b"\x00" * 1024)
    entries = build_plan(str(tmp_path), base_dir=base_dir, allowed_roots=[str(tmp_path)])
    assert len(entries) == 1
    assert entries[0].path == str(clip)


def test_build_plan_drops_held_record_for_a_deleted_file(tmp_path: Path) -> None:
    base_dir = tmp_path / "state"
    state.save_held_files(
        [
            HeldFile(
                path=str(tmp_path / "gone.mkv"),
                size=100,
                mtime=0.0,
                status=HeldFileStatus.SUSPECT,
                first_seen=datetime.now(UTC),
                last_checked=datetime.now(UTC),
            )
        ],
        base_dir,
    )

    assert build_plan(str(tmp_path), base_dir=base_dir, allowed_roots=[str(tmp_path)]) == []
    assert state.load_held_files(base_dir) == []


def test_build_plan_marks_unprobeable_file_as_failed_entry(tmp_path: Path) -> None:
    bogus = tmp_path / "clip.mkv"
    bogus.write_bytes(b"not actually a video file")

    entries = build_plan(str(tmp_path), base_dir=tmp_path / "state", allowed_roots=[str(tmp_path)])

    assert len(entries) == 1
    assert entries[0].status == PlanEntryStatus.FAILED
    assert entries[0].message


def test_build_plan_over_nonexistent_folder_is_empty(tmp_path: Path) -> None:
    assert (
        build_plan(
            str(tmp_path / "does-not-exist"),
            base_dir=tmp_path / "state",
            allowed_roots=[str(tmp_path)],
        )
        == []
    )


def test_build_plan_uses_configured_track_rules(
    tmp_path: Path, multi_audio_clip_bytes: bytes
) -> None:
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(multi_audio_clip_bytes)
    config = AppConfig()
    config.track_rules.keep_languages = ["fra"]  # flip the default keep-list

    entries = build_plan(
        str(tmp_path), config=config, base_dir=tmp_path / "state", allowed_roots=[str(tmp_path)]
    )

    assert entries[0].mode == Mode.STRIP
    assert entries[0].keep_audio == [2]  # fra
    assert entries[0].drop_audio == [1]  # eng
