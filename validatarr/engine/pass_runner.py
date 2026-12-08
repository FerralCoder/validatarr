"""The per-file strip/check/encode pass — the actual media work.

See docs/design/media-pass-features.md sections 1 and 4 for every
decision this follows. Safety-mechanic thresholds here are FIXED, not
configurable (section 4) — a misconfigured value could weaken a real
data-loss protection, unlike the track-selection preferences in
track_rules.py.

Simplification worth being explicit about: the "expected duration"
check approximates the original tooling's exact tail-packet-probe
algorithm by taking the max of ffprobe's reported per-stream duration
across the kept streams, rather than re-implementing the precise
windowed-read. The safety-gate *structure* (reject on mismatch, with a
same-duration fallback) is what matters most here; the probe's exact
fidelity can be refined later without redesigning anything around it.

ffmpeg/ffprobe are always invoked via an explicit argument list, never
`shell=True` — docs/design/security.md, and a real lesson from hitting
PowerShell's own bracket-wildcard bug on a real filename earlier in this
project.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from validatarr.engine.integrity import ReadVerdict, classify_read
from validatarr.engine.models import PlanEntryStatus
from validatarr.engine.priority import lower_priority
from validatarr.engine.track_rules import AudioTrack, SubtitleTrack

# --- fixed safety thresholds (not configurable — section 4) ---------------

MIN_ENCODE_SAVINGS_RATIO = 0.10
SIZE_FLOOR_RATIO = 0.50
EXPECTED_DURATION_TOLERANCE_SECONDS = 0.5
SAME_DURATION_FALLBACK_TOLERANCE_SECONDS = 1.0
MIN_ENCODE_OUTPUT_RATIO = 0.03  # output must be at least 3% of the original

ENCODE_ELIGIBLE_VIDEO_CODECS = frozenset({"h264", "mpeg4", "mpeg2video"})
ENCODE_ELIGIBLE_PIX_FMT = "yuv420p"


# --- probing ----------------------------------------------------------------


@dataclass
class StreamInfo:
    duration: float
    size: int
    video_index: int
    video_codec: str
    pix_fmt: str
    is_hdr: bool
    has_cover_art: bool
    audio_tracks: list[AudioTrack] = field(default_factory=list)
    subtitle_tracks: list[SubtitleTrack] = field(default_factory=list)


def _ffprobe_json(path: Path, ffprobe_path: str) -> dict:
    cmd = [
        ffprobe_path,
        "-v",
        "error",
        "-show_entries",
        "stream=index,codec_type,codec_name,profile,channels,pix_fmt,color_transfer,"
        "duration:stream_tags=language,title,NUMBER_OF_BYTES:"
        "stream_disposition=default,comment,forced,hearing_impaired,visual_impaired:"
        "format=duration,size",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)  # noqa: S603
    return json.loads(result.stdout)


def probe_streams(path: Path, ffprobe_path: str = "ffprobe") -> StreamInfo:
    """Probe headers only — never reads the whole file. The authoritative
    integrity read happens inside the actual pass (check/strip/encode
    below), not here.
    """
    data = _ffprobe_json(path, ffprobe_path)
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_tracks = []
    subtitle_tracks = []
    has_cover_art = False

    for s in streams:
        codec_type = s.get("codec_type")
        tags = s.get("tags", {})
        disposition = s.get("disposition", {})
        language = (tags.get("language") or "und").lower()
        title = tags.get("title") or ""

        if codec_type == "audio":
            audio_tracks.append(
                AudioTrack(
                    index=s["index"],
                    codec_name=s.get("codec_name", "unknown"),
                    language=language,
                    channels=int(s.get("channels") or 2),
                    title=title,
                    is_comment=bool(disposition.get("comment")),
                    is_visual_impaired=bool(disposition.get("visual_impaired")),
                )
            )
        elif codec_type == "subtitle":
            subtitle_tracks.append(
                SubtitleTrack(
                    index=s["index"],
                    codec_name=s.get("codec_name", "unknown"),
                    language=language,
                    title=title,
                    is_hearing_impaired=bool(disposition.get("hearing_impaired")),
                )
            )
        elif codec_type == "video" and s is not video:
            # A second "video" stream that's really embedded cover art
            # (common in MP3/MKV with an attached picture) — not a real
            # video track to encode or map for integrity purposes.
            has_cover_art = True

    if video is None:
        raise ValueError(f"no video stream found in {path}")

    return StreamInfo(
        duration=float(fmt.get("duration") or 0.0),
        size=int(fmt.get("size") or path.stat().st_size),
        video_index=video["index"],
        video_codec=video.get("codec_name", "unknown"),
        pix_fmt=video.get("pix_fmt", "unknown"),
        is_hdr=video.get("color_transfer") not in (None, "bt709", "unknown", "smpte170m"),
        has_cover_art=has_cover_art,
        audio_tracks=audio_tracks,
        subtitle_tracks=subtitle_tracks,
    )


def is_encode_eligible(info: StreamInfo) -> bool:
    """The fixed eligibility gate (section 4) — ineligible files fall
    back to strip/check rather than being re-encoded.
    """
    return (
        info.video_codec in ENCODE_ELIGIBLE_VIDEO_CODECS
        and info.pix_fmt == ENCODE_ELIGIBLE_PIX_FMT
        and not info.is_hdr
        and not info.has_cover_art
    )


def expected_duration_from_kept_streams(
    path: Path, kept_stream_indices: list[int], ffprobe_path: str = "ffprobe"
) -> float:
    """Approximates the original tail-probe: the expected duration of a
    remux is governed by whichever *kept* stream actually runs longest,
    not the container's overall duration (which can be set by a subtitle
    track that's about to be dropped).
    """
    data = _ffprobe_json(path, ffprobe_path)
    durations = [
        float(s["duration"])
        for s in data.get("streams", [])
        if s["index"] in kept_stream_indices and s.get("duration")
    ]
    return max(durations, default=0.0)


def probe_duration(path: Path, ffprobe_path: str = "ffprobe") -> float:
    data = _ffprobe_json(path, ffprobe_path)
    return float(data.get("format", {}).get("duration") or 0.0)


# --- the full-read (also used for mode=check and for warning-comparison) --


@dataclass
class ReadResult:
    returncode: int
    stderr: str


def run_full_read(
    path: Path, map_indices: list[int] | None = None, ffmpeg_path: str = "ffmpeg"
) -> ReadResult:
    """`ffmpeg -c copy -f null` — the actual integrity read. Judged by
    stderr content, never the exit code (ffmpeg exits 0 on damaged
    input) — see integrity.classify_read.
    """
    cmd = [ffmpeg_path, "-v", "error", "-i", str(path)]
    if map_indices:
        for idx in map_indices:
            cmd += ["-map", f"0:{idx}"]
    else:
        cmd += ["-map", "0"]
    cmd += ["-c", "copy", "-f", "null", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    return ReadResult(returncode=result.returncode, stderr=result.stderr)


def _normalized_findings(findings: list[str]) -> list[str]:
    """Digits replaced with # so e.g. differing byte offsets in two
    otherwise-identical messages still compare equal — matches the
    original warning-comparison method.
    """
    return [re.sub(r"\d+", "#", f) for f in findings]


# --- results -----------------------------------------------------------------


@dataclass
class ProcessResult:
    status: PlanEntryStatus
    message: str = ""
    new_size: int | None = None


def process_check(path: Path, ffmpeg_path: str = "ffmpeg") -> ProcessResult:
    """mode=check: read-only, no rewrite — the file is read once."""
    read = run_full_read(path, ffmpeg_path=ffmpeg_path)
    classification = classify_read(read.stderr)
    if classification.verdict == ReadVerdict.CLEAN:
        return ProcessResult(status=PlanEntryStatus.CHECKED)
    status = (
        PlanEntryStatus.DAMAGED
        if classification.verdict == ReadVerdict.DAMAGED
        else PlanEntryStatus.SUSPECT
    )
    return ProcessResult(status=status, message="\n".join(classification.findings))


def build_remux_command(
    path: Path,
    output: Path,
    video_index: int,
    keep_audio: list[int],
    keep_subs: list[int],
    ffmpeg_path: str = "ffmpeg",
) -> list[str]:
    """Pure command-builder for a lossless strip (stream copy) — kept
    separate from process_strip so it's testable without spawning
    ffmpeg at all.
    """
    cmd = [ffmpeg_path, "-y", "-i", str(path), "-map", f"0:{video_index}"]
    for idx in keep_audio:
        cmd += ["-map", f"0:{idx}"]
    for idx in keep_subs:
        cmd += ["-map", f"0:{idx}"]
    cmd += ["-c", "copy", str(output)]
    return cmd


def build_encode_command(
    path: Path,
    output: Path,
    video_index: int,
    keep_audio: list[int],
    keep_subs: list[int],
    crf: int,
    preset: str,
    ffmpeg_path: str = "ffmpeg",
) -> list[str]:
    """Pure command-builder for strip+encode in one pass. Clears the
    output video stream's inherited per-stream metadata (`-map_metadata
    -1` on it) so stale tags like BPS/NUMBER_OF_BYTES from the old
    codec don't carry over onto the re-encoded stream, where they'd be
    wrong — section 4.
    """
    cmd = [ffmpeg_path, "-y", "-i", str(path), "-map", f"0:{video_index}"]
    for idx in keep_audio:
        cmd += ["-map", f"0:{idx}"]
    for idx in keep_subs:
        cmd += ["-map", f"0:{idx}"]
    cmd += [
        "-map_metadata:s:v:0",
        "-1",
        "-c:v",
        "libx265",
        "-crf",
        str(crf),
        "-preset",
        preset,
        "-c:a",
        "copy",
        "-c:s",
        "copy",
        str(output),
    ]
    return cmd


def _run_subprocess_and_lower_priority(cmd: list[str]) -> subprocess.CompletedProcess:
    """Spawn ffmpeg and immediately lower its priority — used for the
    encode path only; strip/check are fast remuxes/reads, not worth the
    scheduling concession an encode needs (section 4).
    """
    proc = subprocess.Popen(  # noqa: S603
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    with contextlib.suppress(Exception):  # lowering priority is best-effort
        lower_priority(proc.pid)
    stdout, stderr = proc.communicate()
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _safety_checks_pass(
    *,
    path: Path,
    output: Path,
    original_size: int,
    kept_stream_indices: list[int],
    video_index: int,
    keep_audio: list[int],
    keep_subs: list[int],
    size_floor_ratio: float,
    ffmpeg_path: str,
    ffprobe_path: str,
) -> ProcessResult | None:
    """Shared safety gates for strip and encode. Returns a ProcessResult
    describing the failure if any gate rejects the output, or None if
    every check passed (safe to replace the original).
    """
    if not output.exists() or output.stat().st_size == 0:
        return ProcessResult(status=PlanEntryStatus.FAILED, message="no output produced")

    expected_duration = expected_duration_from_kept_streams(
        path, kept_stream_indices, ffprobe_path
    )
    new_duration = probe_duration(output, ffprobe_path)
    if abs(new_duration - expected_duration) > EXPECTED_DURATION_TOLERANCE_SECONDS:
        original_duration = probe_duration(path, ffprobe_path)
        if abs(new_duration - original_duration) > SAME_DURATION_FALLBACK_TOLERANCE_SECONDS:
            return ProcessResult(
                status=PlanEntryStatus.FAILED,
                message=(
                    f"duration mismatch: new={new_duration:.2f}s "
                    f"expected={expected_duration:.2f}s"
                ),
            )

    new_size = output.stat().st_size
    if new_size < original_size * size_floor_ratio:
        return ProcessResult(
            status=PlanEntryStatus.FAILED,
            message=f"size floor triggered: {new_size} < {original_size * size_floor_ratio:.0f}",
        )

    new_read = run_full_read(output, ffmpeg_path=ffmpeg_path)
    new_classification = classify_read(new_read.stderr)
    if new_classification.verdict != ReadVerdict.CLEAN:
        original_read = run_full_read(
            path, map_indices=[video_index, *keep_audio, *keep_subs], ffmpeg_path=ffmpeg_path
        )
        original_classification = classify_read(original_read.stderr)
        if _normalized_findings(new_classification.findings) != _normalized_findings(
            original_classification.findings
        ):
            status = (
                PlanEntryStatus.DAMAGED
                if new_classification.verdict == ReadVerdict.DAMAGED
                else PlanEntryStatus.SUSPECT
            )
            return ProcessResult(
                status=status, message="\n".join(new_classification.findings)
            )

    return None


def encode_meets_savings_threshold(original_size: int, new_size: int) -> bool:
    """The fixed minimum-savings gate (section 4): an encode has to beat
    the original by at least `MIN_ENCODE_SAVINGS_RATIO`, or it's not
    worth keeping. Pure and separately testable from the real subprocess
    path in process_encode.
    """
    return new_size <= original_size * (1 - MIN_ENCODE_SAVINGS_RATIO)


def process_strip(
    path: Path,
    video_index: int,
    keep_audio: list[int],
    keep_subs: list[int],
    tmp_dir: Path,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
) -> ProcessResult:
    """mode=strip: lossless remux with unwanted tracks dropped. Never
    replaces the original until every safety check passes.
    """
    original_size = path.stat().st_size
    original_mtime = path.stat().st_mtime
    output = tmp_dir / f"{path.stem}.strip_tmp{path.suffix}"

    cmd = build_remux_command(path, output, video_index, keep_audio, keep_subs, ffmpeg_path)
    subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603

    failure = _safety_checks_pass(
        path=path,
        output=output,
        original_size=original_size,
        kept_stream_indices=[video_index, *keep_audio, *keep_subs],
        video_index=video_index,
        keep_audio=keep_audio,
        keep_subs=keep_subs,
        size_floor_ratio=SIZE_FLOOR_RATIO,
        ffmpeg_path=ffmpeg_path,
        ffprobe_path=ffprobe_path,
    )
    if failure is not None:
        output.unlink(missing_ok=True)
        return failure

    if path.stat().st_size != original_size or path.stat().st_mtime != original_mtime:
        output.unlink(missing_ok=True)
        return ProcessResult(
            status=PlanEntryStatus.SKIPPED, message="original changed during processing"
        )

    new_size = output.stat().st_size
    os.replace(output, path)
    os.utime(path, (original_mtime, original_mtime))  # keeps the original's modified date
    return ProcessResult(status=PlanEntryStatus.DONE, new_size=new_size)


def process_encode(
    path: Path,
    video_index: int,
    keep_audio: list[int],
    keep_subs: list[int],
    crf: int,
    preset: str,
    tmp_dir: Path,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
) -> ProcessResult:
    """mode=encode: x265 re-encode with the same track drops in one
    pass. Falls back to `checked` (keeping the original) if the encode
    doesn't save enough to be worth it — section 4's fixed
    minimum-savings gate.
    """
    original_size = path.stat().st_size
    original_mtime = path.stat().st_mtime
    output = tmp_dir / f"{path.stem}.encode_tmp{path.suffix}"

    cmd = build_encode_command(
        path, output, video_index, keep_audio, keep_subs, crf, preset, ffmpeg_path
    )
    _run_subprocess_and_lower_priority(cmd)

    failure = _safety_checks_pass(
        path=path,
        output=output,
        original_size=original_size,
        kept_stream_indices=[video_index, *keep_audio, *keep_subs],
        video_index=video_index,
        keep_audio=keep_audio,
        keep_subs=keep_subs,
        size_floor_ratio=MIN_ENCODE_OUTPUT_RATIO,
        ffmpeg_path=ffmpeg_path,
        ffprobe_path=ffprobe_path,
    )
    if failure is not None:
        output.unlink(missing_ok=True)
        return failure

    new_size = output.stat().st_size
    if not encode_meets_savings_threshold(original_size, new_size):
        # Not enough savings to be worth it — the read-through we just
        # did still served as a full-frame integrity check, so this is
        # `checked`, not `failed`.
        output.unlink(missing_ok=True)
        return ProcessResult(
            status=PlanEntryStatus.CHECKED, message="encode did not save enough; kept original"
        )

    if path.stat().st_size != original_size or path.stat().st_mtime != original_mtime:
        output.unlink(missing_ok=True)
        return ProcessResult(
            status=PlanEntryStatus.SKIPPED, message="original changed during processing"
        )

    os.replace(output, path)
    os.utime(path, (original_mtime, original_mtime))
    return ProcessResult(status=PlanEntryStatus.DONE, new_size=new_size)
