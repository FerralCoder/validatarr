"""Integrity checking: benign/finding classification of a full-read's
stderr, byte-level confirmation of genuine damage, and an optional cheap
header/size pre-check tier.

See docs/design/media-pass-features.md section 1 for every decision this
follows. The full-read check itself (actually invoking ffmpeg) lives in
pass_runner.py — this module is the classification logic, independent of
how the stderr text was produced, so it can be unit-tested directly
against known-shape text without spawning ffmpeg at all.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

# --- benign/finding classification of a full-read's stderr ----------------

# Messages that are never a real finding, however alarming they look —
# each one confirmed benign during the original project's testing (see
# docs/design/media-pass-features.md section 1 for the provenance of
# each entry; this is not a guess at what "should" be benign).
DEFAULT_BENIGN_PATTERNS: tuple[str, ...] = (
    r"Last message repeated",
    r"non monotonically increasing dts",
    r"Non-monotonous DTS",
    r"Timestamps are unset",
    r"mmco",
    r"co located POCs",
    r"sps_id \d+ out of range",  # 3D MVC remuxes
    r"Truncating packet of size",
    r"Past duration",
    r"major sync info header checksum error",  # TrueHD, at a seek boundary
    r"keyframes not correctly marked",  # off-keyframe seek, not damage
    r"< dts",
    r"\[null @",
    r"ignoring pic cod ext after 0",  # MPEG-2 parser notice
    r"illegal memory management control operation",  # H.264 parser notice
)

# A finding that also matches one of these is genuine corruption, not
# just a suspect oddity — ffmpeg exits 0 either way, so this is judged
# from stderr content, never the exit code.
DEFAULT_DAMAGED_PATTERNS: tuple[str, ...] = (
    r"invalid as first byte of an EBML number",
    r"Invalid data found",
    r"error while decoding",
    r"corrupt",
    r"truncated",
    r"moov atom not found",
    r"Invalid NAL",
    r"Reserved bit set",
    r"concealing",
    r"Header missing",
)


class ReadVerdict(StrEnum):
    CLEAN = "clean"
    DAMAGED = "damaged"
    SUSPECT = "suspect"


@dataclass
class ClassificationResult:
    verdict: ReadVerdict
    findings: list[str] = field(default_factory=list)


def _matches_any(line: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(p, line) for p in patterns)


def classify_read(
    stderr: str,
    benign_patterns: tuple[str, ...] = DEFAULT_BENIGN_PATTERNS,
    damaged_patterns: tuple[str, ...] = DEFAULT_DAMAGED_PATTERNS,
) -> ClassificationResult:
    """Classify a full-read's stderr output as clean/damaged/suspect.

    A damaged/suspect file is held, not replaced — see pass_runner.py.
    `benign_patterns`/`damaged_patterns` are overridable per
    docs/design/media-pass-features.md section 1 ("built-in defaults
    plus a user-editable override").
    """
    lines = [line for line in stderr.splitlines() if line.strip()]
    findings = [line for line in lines if not _matches_any(line, benign_patterns)]
    if not findings:
        return ClassificationResult(verdict=ReadVerdict.CLEAN)
    if any(_matches_any(line, damaged_patterns) for line in findings):
        return ClassificationResult(verdict=ReadVerdict.DAMAGED, findings=findings)
    return ClassificationResult(verdict=ReadVerdict.SUSPECT, findings=findings)


# --- byte-level confirmation of genuine damage -----------------------------


_ZERO_RUN_RE = re.compile(rb"\x00+")


def find_zero_runs(
    path: Path, min_run_length: int = 65536, chunk_size: int = 8 * 1024 * 1024
) -> list[tuple[int, int]]:
    """Scan a file for runs of zero bytes at least `min_run_length` long.

    This is the actual proof a flagged file is genuinely damaged, not
    just a message that looked alarming — docs/design/
    media-pass-features.md section 1: "confirmed by checking the actual
    bytes at the reported offset."

    Byte-precise regardless of `chunk_size` (a zero run is tracked at
    exact byte offsets, merged across chunk-read boundaries when it
    touches the end of one chunk and the start of the next) — not
    approximated by a fixed internal block size. Returns a list of
    (start_offset, length) for each run found.
    """
    runs: list[tuple[int, int]] = []
    pending_start: int | None = None
    pending_len = 0
    pos = 0

    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            chunk_end_pos = pos + len(chunk)
            touches_chunk_end = False
            for match in _ZERO_RUN_RE.finditer(chunk):
                abs_start = pos + match.start()
                abs_end = pos + match.end()
                if pending_start is not None and abs_start == pending_start + pending_len:
                    pending_len = abs_end - pending_start  # contiguous: extend it
                else:
                    if pending_start is not None and pending_len >= min_run_length:
                        runs.append((pending_start, pending_len))
                    pending_start = abs_start
                    pending_len = abs_end - abs_start
                touches_chunk_end = abs_end == chunk_end_pos
            if not touches_chunk_end and pending_start is not None:
                # The run (if any) ended inside this chunk, not at its
                # boundary, so it cannot possibly continue — finalize now.
                if pending_len >= min_run_length:
                    runs.append((pending_start, pending_len))
                pending_start = None
                pending_len = 0
            pos = chunk_end_pos

    if pending_start is not None and pending_len >= min_run_length:
        runs.append((pending_start, pending_len))
    return runs


# --- cheap header/size-only pre-check tier (optional, not authoritative) --


MKV_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
MKV_SEGMENT_ID = b"\x18\x53\x80\x67"
AVI_RIFF_MAGIC = b"RIFF"
AVI_TYPE_MAGIC = b"AVI "
_MP4_TRAILING_BENIGN_ATOMS = {"free", "skip", "wide", "junk"}


def _read_vint(data: bytes, pos: int) -> tuple[int, int, bool]:
    """Read one EBML variable-length integer starting at `pos`.

    Returns (value, length_in_bytes, is_unknown_size_marker).
    """
    first = data[pos]
    length = 1
    mask = 0x80
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8:
        raise ValueError("invalid EBML vint")
    value = first & (mask - 1)
    for i in range(1, length):
        value = (value << 8) | data[pos + i]
    is_unknown = value == (1 << (7 * length)) - 1
    return value, length, is_unknown


def check_mkv_header(path: Path, size: int) -> str | None:
    """MKV/WebM: EBML header present, Segment declared size vs. real
    size. Returns a finding string, or None if nothing looks wrong.
    """
    with path.open("rb") as f:
        head = f.read(65536)
    if head[:4] != MKV_EBML_MAGIC:
        return "MKV: bad EBML header"
    try:
        _, header_len, _ = _read_vint(head, 4)
        pos = 4 + header_len
        # The header size vint's own value tells us how far to skip, but
        # for this cheap check we only need to locate the Segment ID,
        # which directly follows the EBML header element's content.
        header_size, _, _ = _read_vint(head, 4)
        pos = 4 + header_len + header_size
        if head[pos : pos + 4] != MKV_SEGMENT_ID:
            return "MKV: no Segment after EBML header"
        seg_size, seg_len, unknown = _read_vint(head, pos + 4)
        if unknown:
            return None  # unknown-size segment: size check not possible
        start = pos + 4 + seg_len
        end = start + seg_size
        if size < end:
            return f"TRUNCATED: file is {end - size} bytes shorter than the MKV header declares"
        return None
    except (ValueError, IndexError):
        return f"MKV parse error at offset {len(head)}"


def check_avi_header(path: Path, size: int) -> str | None:
    with path.open("rb") as f:
        head = f.read(16)
    if head[:4] != AVI_RIFF_MAGIC or head[8:12] != AVI_TYPE_MAGIC:
        return "AVI: bad RIFF header"

    riff_size = struct.unpack("<I", head[4:8])[0] + 8
    if size < riff_size:
        return f"TRUNCATED: file is {riff_size - size} bytes shorter than RIFF size"
    return None


@dataclass
class Mp4AtomResult:
    finding: str | None
    ends_in_benign_trailer: bool


def check_mp4_atoms(path: Path, size: int) -> Mp4AtomResult:

    pos = 0
    seen: list[str] = []
    with path.open("rb") as f:
        while pos < size:
            f.seek(pos)
            header = f.read(16)
            if len(header) < 8:
                return Mp4AtomResult(f"MP4: truncated atom header at {pos}", False)
            atom_size, atom_type_bytes = struct.unpack(">I4s", header[:8])
            if atom_size == 1:
                atom_size = struct.unpack(">Q", header[8:16])[0]
            elif atom_size == 0:
                atom_size = size - pos
            try:
                atom_type = atom_type_bytes.decode("ascii")
            except UnicodeDecodeError:
                return Mp4AtomResult(f"MP4: bad atom at offset {pos}", False)
            if atom_size < 8 or not atom_type.isprintable():
                return Mp4AtomResult(
                    f"MP4: bad atom at offset {pos} ({atom_type_bytes!r})", False
                )
            seen.append(atom_type)
            if pos + atom_size > size:
                return Mp4AtomResult(
                    f"TRUNCATED: atom {atom_type} at {pos} needs "
                    f"{pos + atom_size - size} bytes more than present",
                    False,
                )
            pos += atom_size

    # iPhone/QuickTime files normally end with a zero-filled `free` atom
    # — healthy, not damage. quick_check() uses this flag to suppress a
    # tail-zero finding for exactly this case, rather than this function
    # trying to know about quick_check's generic tail-zero heuristic.
    ends_in_benign_trailer = bool(seen) and seen[-1] in _MP4_TRAILING_BENIGN_ATOMS
    if "moov" not in seen:
        return Mp4AtomResult(
            "MP4: no moov atom (index missing; unplayable)", ends_in_benign_trailer
        )
    if "mdat" not in seen:
        return Mp4AtomResult("MP4: no mdat atom", ends_in_benign_trailer)
    return Mp4AtomResult(None, ends_in_benign_trailer)


_CONTAINER_CHECKERS = {
    ".mkv": check_mkv_header,
    ".webm": check_mkv_header,
    ".avi": check_avi_header,
}
_MP4_FAMILY_EXTENSIONS = {".mp4", ".m4v", ".mov"}

# The set of container extensions this project knows how to check and
# process at all — scan.py's folder walk uses this directly, so "can we
# say anything about this file's header" and "will the scan ever look at
# it" never drift apart.
MEDIA_EXTENSIONS = frozenset(_CONTAINER_CHECKERS) | _MP4_FAMILY_EXTENSIONS

_TAIL_CHECK_SIZE = 65536


def quick_check(path: Path) -> list[str]:
    """The optional cheap header/size-only pre-check tier — a fast first
    pass, not the authoritative read (that happens inside the real pass
    in pass_runner.py). docs/design/media-pass-features.md section 1.
    """
    size = path.stat().st_size
    if size == 0:
        return ["EMPTY"]

    findings: list[str] = []
    with path.open("rb") as f:
        head = f.read(_TAIL_CHECK_SIZE)
    if not any(head):
        findings.append(f"HEAD ZEROED (first {len(head) // 1024} KB all zeros)")

    tail_zeroed = False
    if size > _TAIL_CHECK_SIZE * 2:
        with path.open("rb") as f:
            f.seek(size - _TAIL_CHECK_SIZE)
            tail = f.read(_TAIL_CHECK_SIZE)
        tail_zeroed = not any(tail)

    suffix = path.suffix.lower()
    mp4_ends_in_benign_trailer = False
    if suffix in _MP4_FAMILY_EXTENSIONS:
        result = check_mp4_atoms(path, size)
        mp4_ends_in_benign_trailer = result.ends_in_benign_trailer
        if result.finding:
            findings.append(result.finding)
    else:
        checker = _CONTAINER_CHECKERS.get(suffix)
        if checker is not None:
            result = checker(path, size)
            if result:
                findings.append(result)

    if tail_zeroed and not mp4_ends_in_benign_trailer:
        # iPhone/QuickTime files legitimately end with a zero-filled
        # `free` atom — not damage. Suppressed above for exactly that
        # case; everywhere else, a zeroed tail is still worth flagging.
        findings.append(f"TAIL ZEROED (last {_TAIL_CHECK_SIZE // 1024} KB all zeros)")

    return findings
