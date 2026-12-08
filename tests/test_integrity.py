"""Tests for validatarr.engine.integrity.

All fixtures are hand-constructed synthetic byte sequences, never real
media files — consistent with docs/design/testing-ci.md's fixture policy.
"""

from __future__ import annotations

import struct
from pathlib import Path

from validatarr.engine.integrity import (
    MKV_EBML_MAGIC,
    MKV_SEGMENT_ID,
    ReadVerdict,
    classify_read,
    find_zero_runs,
    quick_check,
)

# --- classify_read ----------------------------------------------------------


def test_classify_read_clean_on_empty_stderr() -> None:
    assert classify_read("").verdict == ReadVerdict.CLEAN


def test_classify_read_clean_when_only_benign_lines() -> None:
    stderr = (
        "Last message repeated 4 times\n"
        "[mpeg2video @ 0x1234] ignoring pic cod ext after 0\n"
    )
    result = classify_read(stderr)
    assert result.verdict == ReadVerdict.CLEAN
    assert result.findings == []


def test_classify_read_damaged_on_ebml_signature() -> None:
    stderr = "0x00 at pos 123456 invalid as first byte of an EBML number"
    result = classify_read(stderr)
    assert result.verdict == ReadVerdict.DAMAGED
    assert len(result.findings) == 1


def test_classify_read_suspect_on_unrecognized_message() -> None:
    stderr = "[matroska @ 0x1234] some totally novel warning never seen before"
    result = classify_read(stderr)
    assert result.verdict == ReadVerdict.SUSPECT


def test_classify_read_mixed_benign_and_damaged_is_damaged() -> None:
    stderr = "Last message repeated 2 times\ncorrupt input packet in stream 0\n"
    result = classify_read(stderr)
    assert result.verdict == ReadVerdict.DAMAGED


def test_classify_read_custom_patterns_override_defaults() -> None:
    # A line that would normally be SUSPECT becomes CLEAN if the caller
    # supplies their own benign override — docs/design/
    # media-pass-features.md section 1: "built-in defaults plus a
    # user-editable override."
    stderr = "a brand new false-positive message nobody has seen yet"
    assert classify_read(stderr).verdict == ReadVerdict.SUSPECT
    result = classify_read(stderr, benign_patterns=("brand new false-positive",))
    assert result.verdict == ReadVerdict.CLEAN


# --- find_zero_runs ----------------------------------------------------------


def test_find_zero_runs_empty_on_clean_file(tmp_path: Path) -> None:
    path = tmp_path / "clean.bin"
    path.write_bytes(bytes(range(256)) * 100)
    assert find_zero_runs(path) == []


def test_find_zero_runs_detects_a_run_above_threshold(tmp_path: Path) -> None:
    path = tmp_path / "damaged.bin"
    data = b"\xff" * 1000 + b"\x00" * 70000 + b"\xff" * 1000
    path.write_bytes(data)
    runs = find_zero_runs(path, min_run_length=65536)
    assert len(runs) == 1
    start, length = runs[0]
    assert start == 1000
    assert length == 70000


def test_find_zero_runs_ignores_runs_below_threshold(tmp_path: Path) -> None:
    path = tmp_path / "small_gap.bin"
    data = b"\xff" * 1000 + b"\x00" * 100 + b"\xff" * 1000  # well under 64KB
    path.write_bytes(data)
    assert find_zero_runs(path, min_run_length=65536) == []


def test_find_zero_runs_detects_run_spanning_chunk_boundary(tmp_path: Path) -> None:
    path = tmp_path / "boundary.bin"
    data = b"\xff" * 100 + b"\x00" * 200000 + b"\xff" * 100
    path.write_bytes(data)
    # Force a tiny chunk_size so the zero run definitely spans multiple
    # internal reads, proving the scan reassembles it as one run.
    runs = find_zero_runs(path, min_run_length=65536, chunk_size=4096)
    assert len(runs) == 1
    assert runs[0] == (100, 200000)


def test_find_zero_runs_detects_multiple_separate_runs(tmp_path: Path) -> None:
    path = tmp_path / "two_runs.bin"
    data = b"\x00" * 70000 + b"\xff" * 5000 + b"\x00" * 80000
    path.write_bytes(data)
    runs = find_zero_runs(path, min_run_length=65536)
    assert len(runs) == 2
    assert runs[0] == (0, 70000)
    assert runs[1] == (75000, 80000)


def test_find_zero_runs_trailing_run_at_eof_is_counted(tmp_path: Path) -> None:
    path = tmp_path / "trailing.bin"
    data = b"\xff" * 1000 + b"\x00" * 70000  # file ends mid-zero-run
    path.write_bytes(data)
    runs = find_zero_runs(path, min_run_length=65536)
    assert runs == [(1000, 70000)]


# --- quick_check: generic checks -------------------------------------------


def test_quick_check_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "empty.mkv"
    path.write_bytes(b"")
    assert quick_check(path) == ["EMPTY"]


def test_quick_check_head_zeroed(tmp_path: Path) -> None:
    path = tmp_path / "bad.unknownext"
    path.write_bytes(b"\x00" * 100000)
    findings = quick_check(path)
    assert any("HEAD ZEROED" in f for f in findings)


def test_quick_check_unknown_extension_only_does_generic_checks(
    tmp_path: Path,
) -> None:
    path = tmp_path / "video.wmv"
    path.write_bytes(b"\xff" * 100000)  # not zeroed, no container checker exists
    assert quick_check(path) == []


# --- quick_check: MKV ---------------------------------------------------


def _vint1(value: int) -> bytes:
    """Encode `value` (0-126) as a 1-byte EBML vint."""
    assert 0 <= value <= 126
    return bytes([0x80 | value])


def _make_mkv_bytes(
    header_content_len: int = 4, segment_size: int = 50, actual_segment_len: int | None = None
) -> bytes:
    header = MKV_EBML_MAGIC + _vint1(header_content_len) + b"\x00" * header_content_len
    segment_header = MKV_SEGMENT_ID + _vint1(segment_size)
    body_len = segment_size if actual_segment_len is None else actual_segment_len
    body = b"\x11" * body_len
    return header + segment_header + body


def test_quick_check_valid_mkv_has_no_findings(tmp_path: Path) -> None:
    path = tmp_path / "ok.mkv"
    path.write_bytes(_make_mkv_bytes())
    assert quick_check(path) == []


def test_quick_check_truncated_mkv_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "truncated.mkv"
    # Header declares a 50-byte segment but only 20 bytes are present.
    path.write_bytes(_make_mkv_bytes(segment_size=50, actual_segment_len=20))
    findings = quick_check(path)
    assert any("TRUNCATED" in f for f in findings)


def test_quick_check_bad_mkv_magic_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "notmkv.mkv"
    path.write_bytes(b"not an mkv file at all" + b"\x11" * 100)
    findings = quick_check(path)
    assert any("bad EBML header" in f for f in findings)


# --- quick_check: MP4 ---------------------------------------------------


def _mp4_atom(atom_type: bytes, content: bytes) -> bytes:
    size = 8 + len(content)
    return struct.pack(">I4s", size, atom_type) + content


def test_quick_check_valid_mp4_has_no_findings(tmp_path: Path) -> None:
    data = (
        _mp4_atom(b"ftyp", b"\x00" * 4)
        + _mp4_atom(b"moov", b"\x00" * 8)
        + _mp4_atom(b"mdat", b"\x00" * 20)
    )
    path = tmp_path / "ok.mp4"
    path.write_bytes(data)
    assert quick_check(path) == []


def test_quick_check_mp4_missing_moov_is_flagged(tmp_path: Path) -> None:
    data = _mp4_atom(b"ftyp", b"\x00" * 4) + _mp4_atom(b"mdat", b"\x00" * 20)
    path = tmp_path / "nomoov.mp4"
    path.write_bytes(data)
    findings = quick_check(path)
    assert any("no moov atom" in f for f in findings)


def test_quick_check_mp4_truncated_atom_is_flagged(tmp_path: Path) -> None:
    # Declare an mdat atom of 1000 bytes but only provide a few.
    header = struct.pack(">I4s", 1000, b"mdat")
    data = _mp4_atom(b"ftyp", b"\x00" * 4) + _mp4_atom(b"moov", b"\x00" * 8) + header + b"\x00" * 10
    path = tmp_path / "truncated.mp4"
    path.write_bytes(data)
    findings = quick_check(path)
    assert any("TRUNCATED" in f for f in findings)


def test_quick_check_mp4_trailing_free_atom_with_zeroed_tail_is_not_flagged(
    tmp_path: Path,
) -> None:
    # The iPhone/QuickTime pattern: a real, valid file (moov+mdat present)
    # that happens to end in a large zero-filled `free` atom. This must
    # NOT produce a spurious TAIL ZEROED finding.
    trailer_size = 200000
    data = (
        _mp4_atom(b"ftyp", b"\x00" * 4)
        + _mp4_atom(b"moov", b"\x00" * 8)
        + _mp4_atom(b"mdat", b"\xff" * 20)  # real content, not zeroed
        + _mp4_atom(b"free", b"\x00" * (trailer_size - 8))
    )
    path = tmp_path / "iphone.mov"
    path.write_bytes(data)
    assert quick_check(path) == []


def test_quick_check_non_mp4_zeroed_tail_is_flagged(tmp_path: Path) -> None:
    # The same large zeroed tail on a container with no benign-trailer
    # exception (not MP4-family) should still be flagged.
    data = b"\xff" * 2000 + b"\x00" * 200000
    path = tmp_path / "suspect.unknownext"
    path.write_bytes(data)
    findings = quick_check(path)
    assert any("TAIL ZEROED" in f for f in findings)


# --- quick_check: AVI ---------------------------------------------------


def _make_avi_bytes(content_size: int = 100, declared_size: int | None = None) -> bytes:
    size_field = declared_size if declared_size is not None else content_size + 4
    header = b"RIFF" + struct.pack("<I", size_field) + b"AVI " + b"LIST"
    return header + b"\x00" * content_size


def test_quick_check_valid_avi_has_no_findings(tmp_path: Path) -> None:
    path = tmp_path / "ok.avi"
    path.write_bytes(_make_avi_bytes())
    assert quick_check(path) == []


def test_quick_check_truncated_avi_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "truncated.avi"
    # Declare far more content than is actually present.
    path.write_bytes(_make_avi_bytes(content_size=10, declared_size=100000))
    findings = quick_check(path)
    assert any("TRUNCATED" in f for f in findings)


def test_quick_check_bad_avi_header_is_flagged(tmp_path: Path) -> None:
    path = tmp_path / "notavi.avi"
    path.write_bytes(b"NOTR" + b"\x00" * 100)
    findings = quick_check(path)
    assert any("bad RIFF header" in f for f in findings)
