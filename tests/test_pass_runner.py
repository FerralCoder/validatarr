"""Tests for validatarr.engine.pass_runner.

Pure-logic tests need no subprocess at all. The integration tests use a
tiny synthetic multi-track clip built once per module (ffmpeg testsrc —
never real media), per docs/design/testing-ci.md's fixture policy.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from validatarr.engine.models import PlanEntryStatus
from validatarr.engine.pass_runner import (
    StreamInfo,
    build_encode_command,
    build_remux_command,
    encode_meets_savings_threshold,
    is_encode_eligible,
    probe_streams,
    process_check,
    process_encode,
    process_strip,
)

# --- pure logic: no subprocess ----------------------------------------------


def _stream_info(**overrides) -> StreamInfo:
    base = dict(
        duration=60.0,
        size=1_000_000,
        video_index=0,
        video_codec="h264",
        pix_fmt="yuv420p",
        is_hdr=False,
        has_cover_art=False,
    )
    base.update(overrides)
    return StreamInfo(**base)


def test_encode_eligible_h264_8bit_sdr() -> None:
    assert is_encode_eligible(_stream_info()) is True


def test_encode_ineligible_wrong_codec() -> None:
    assert is_encode_eligible(_stream_info(video_codec="hevc")) is False


def test_encode_ineligible_not_yuv420p() -> None:
    assert is_encode_eligible(_stream_info(pix_fmt="yuv420p10le")) is False


def test_encode_ineligible_hdr() -> None:
    assert is_encode_eligible(_stream_info(is_hdr=True)) is False


def test_encode_ineligible_cover_art() -> None:
    assert is_encode_eligible(_stream_info(has_cover_art=True)) is False


def test_encode_eligible_mpeg2_also_allowed() -> None:
    assert is_encode_eligible(_stream_info(video_codec="mpeg2video")) is True


def test_build_remux_command_maps_video_and_kept_tracks_only() -> None:
    cmd = build_remux_command(
        Path("in.mkv"), Path("out.mkv"), video_index=0, keep_audio=[1], keep_subs=[3]
    )
    assert cmd[0] == "ffmpeg"
    assert "-map" in cmd
    mapped = [cmd[i + 1] for i, v in enumerate(cmd) if v == "-map"]
    assert mapped == ["0:0", "0:1", "0:3"]
    assert "-c" in cmd and cmd[cmd.index("-c") + 1] == "copy"
    assert cmd[-1] == "out.mkv"


def test_build_encode_command_includes_crf_preset_and_metadata_clear() -> None:
    cmd = build_encode_command(
        Path("in.mkv"),
        Path("out.mkv"),
        video_index=0,
        keep_audio=[1],
        keep_subs=[],
        crf=25,
        preset="medium",
    )
    assert "-c:v" in cmd and cmd[cmd.index("-c:v") + 1] == "libx265"
    assert "-crf" in cmd and cmd[cmd.index("-crf") + 1] == "25"
    assert "-preset" in cmd and cmd[cmd.index("-preset") + 1] == "medium"
    assert "-map_metadata:s:v:0" in cmd  # stale stats tags don't carry over


def test_encode_meets_savings_threshold_exact_boundary() -> None:
    # Exactly 10% smaller passes; anything less does not.
    assert encode_meets_savings_threshold(original_size=1000, new_size=900) is True
    assert encode_meets_savings_threshold(original_size=1000, new_size=901) is False


# --- real integration: a tiny synthetic multi-track clip -------------------


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, capture_output=True, text=True, check=True)  # noqa: S603


@pytest.fixture(scope="module")
def synthetic_clip_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """Built once per test module: a 3-second 320x240 clip with English
    + French audio and an English subtitle — small and fast, but enough
    structure to exercise real track-dropping and integrity checks.
    """
    base = tmp_path_factory.mktemp("synthetic_source")
    step1 = base / "step1.mkv"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=24:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=3",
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
            str(step1),
        ]
    )
    srt_path = base / "sub.srt"
    srt_path.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n")
    final = base / "final.mkv"
    _run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(step1),
            "-i",
            str(srt_path),
            "-map",
            "0",
            "-map",
            "1",
            "-c",
            "copy",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=eng",
            str(final),
        ]
    )
    return final.read_bytes()


@pytest.fixture
def synthetic_clip(tmp_path: Path, synthetic_clip_bytes: bytes) -> Path:
    path = tmp_path / "clip.mkv"
    path.write_bytes(synthetic_clip_bytes)
    return path


def test_probe_streams_detects_video_and_both_audio_tracks(synthetic_clip: Path) -> None:
    info = probe_streams(synthetic_clip)
    assert info.video_codec == "h264"
    assert info.pix_fmt == "yuv420p"
    assert len(info.audio_tracks) == 2
    assert {t.language for t in info.audio_tracks} == {"eng", "fra"}
    assert len(info.subtitle_tracks) == 1
    assert info.subtitle_tracks[0].language == "eng"


def test_probe_streams_marks_clip_as_encode_eligible(synthetic_clip: Path) -> None:
    info = probe_streams(synthetic_clip)
    assert is_encode_eligible(info) is True


def test_process_check_clean_file_is_checked(synthetic_clip: Path) -> None:
    result = process_check(synthetic_clip)
    assert result.status == PlanEntryStatus.CHECKED


def test_process_check_truncated_file_is_flagged(
    tmp_path: Path, synthetic_clip_bytes: bytes
) -> None:
    path = tmp_path / "truncated.mkv"
    path.write_bytes(synthetic_clip_bytes[: len(synthetic_clip_bytes) // 2])
    result = process_check(path)
    assert result.status in (PlanEntryStatus.DAMAGED, PlanEntryStatus.SUSPECT)
    assert result.message


def test_process_strip_drops_french_audio_keeps_english(
    tmp_path: Path, synthetic_clip: Path
) -> None:
    info = probe_streams(synthetic_clip)
    eng_track = next(t for t in info.audio_tracks if t.language == "eng")
    sub_track = info.subtitle_tracks[0]
    original_size = synthetic_clip.stat().st_size

    result = process_strip(
        synthetic_clip,
        video_index=info.video_index,
        keep_audio=[eng_track.index],
        keep_subs=[sub_track.index],
        tmp_dir=tmp_path,
    )

    assert result.status == PlanEntryStatus.DONE
    assert result.new_size is not None
    assert result.new_size < original_size  # dropped the French track

    new_info = probe_streams(synthetic_clip)
    assert len(new_info.audio_tracks) == 1
    assert new_info.audio_tracks[0].language == "eng"
    assert len(new_info.subtitle_tracks) == 1


def test_process_strip_leaves_no_temp_file_behind(tmp_path: Path, synthetic_clip: Path) -> None:
    info = probe_streams(synthetic_clip)
    process_strip(
        synthetic_clip,
        video_index=info.video_index,
        keep_audio=[info.audio_tracks[0].index],
        keep_subs=[],
        tmp_dir=tmp_path,
    )
    leftovers = list(tmp_path.glob("*.strip_tmp*"))
    assert leftovers == []


def test_process_encode_with_clear_savings_replaces_original(
    tmp_path: Path,
) -> None:
    # A deliberately inefficient high-bitrate h264 source, so x265 at a
    # normal CRF comfortably beats it by well over the 10% threshold —
    # exercises the real success path end to end.
    source = tmp_path / "inefficient.mkv"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=24:duration=3",
            "-c:v",
            "libx264",
            "-b:v",
            "4000k",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ]
    )
    info = probe_streams(source)
    original_size = source.stat().st_size

    result = process_encode(
        source,
        video_index=info.video_index,
        keep_audio=[],
        keep_subs=[],
        crf=28,
        preset="ultrafast",
        tmp_dir=tmp_path,
    )

    assert result.status == PlanEntryStatus.DONE
    assert result.new_size is not None
    assert result.new_size < original_size

    new_info = probe_streams(source)
    assert new_info.video_codec == "hevc"
