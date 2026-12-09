"""Tests for validatarr.engine.paths — the path-allowlist check that
actually closes the CodeQL py/path-injection finding (docs/design/
security.md 1a, PR #3).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from validatarr.engine.paths import resolve_within


def test_the_root_itself_is_allowed(tmp_path: Path) -> None:
    assert resolve_within(str(tmp_path), [str(tmp_path)]) == tmp_path.resolve()


def test_a_subdirectory_of_an_allowed_root_is_allowed(tmp_path: Path) -> None:
    sub = tmp_path / "TV" / "ShowA"
    sub.mkdir(parents=True)
    assert resolve_within(str(sub), [str(tmp_path)]) == sub.resolve()


def test_a_sibling_directory_is_rejected(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    sibling = tmp_path / "allowed-but-not-really"
    allowed.mkdir()
    sibling.mkdir()
    with pytest.raises(ValueError, match="not within an allowed root"):
        resolve_within(str(sibling), [str(allowed)])


def test_an_unrelated_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        resolve_within("/etc", [str(tmp_path)])


def test_empty_allowed_roots_rejects_everything(tmp_path: Path) -> None:
    # Fail closed: "nothing configured yet" must never mean "anything
    # goes" — this is the actual CodeQL-finding fix, not a convenience.
    with pytest.raises(ValueError):
        resolve_within(str(tmp_path), [])


def test_a_symlink_escaping_the_allowed_root_is_rejected(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    escape = allowed / "escape"
    escape.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        resolve_within(str(escape), [str(allowed)])


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "Confirmed on windows-latest CI (PR #8, run 48238230877): this "
        "two-node symlink loop doesn't make Path.resolve() raise at all "
        "on Windows, unlike POSIX's ELOOP. Whether that's because "
        "Windows' reparse-point resolution caps depth without erroring, "
        "or something else, is unconfirmed — the RuntimeError-wrapping "
        "behavior this test guards against is a POSIX-pathlib quirk "
        "either way, so there's nothing platform-specific to assert here."
    ),
)
def test_a_symlink_loop_raises_valueerror_not_runtimeerror(tmp_path: Path) -> None:
    # resolve() itself does a real filesystem walk before the allowlist
    # loop ever runs, and wraps ELOOP in RuntimeError (not OSError) —
    # normalized to ValueError here so callers (validatarr/engine/api/
    # main.py's create_job/import_preview routes) only ever need to
    # catch one exception type for any problem with `folder`, instead
    # of also knowing about that pathlib quirk.
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    loop_a = allowed / "loop_a"
    loop_b = allowed / "loop_b"
    loop_a.symlink_to(loop_b, target_is_directory=True)
    loop_b.symlink_to(loop_a, target_is_directory=True)
    with pytest.raises(ValueError):
        resolve_within(str(loop_a / "x"), [str(allowed)])


def test_comparison_is_case_insensitive_on_windows(tmp_path: Path, monkeypatch) -> None:
    # The real `os.path.normcase` is a no-op on POSIX, which is where
    # this test suite runs — simulate Windows' case folding instead of
    # relying on filesystem behavior. This only asserts that the
    # containment check itself ignores case, not that the returned path
    # gets re-cased to match the real directory (`resolve()` doesn't do
    # that for a cased variant that doesn't exist on a case-sensitive
    # filesystem, and this function doesn't try to either).
    sub = tmp_path / "TV"
    sub.mkdir()
    monkeypatch.setattr(os.path, "normcase", str.lower)
    resolve_within(str(sub).upper(), [str(tmp_path).lower()])  # must not raise


def test_multiple_allowed_roots_any_match_is_enough(tmp_path: Path) -> None:
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    assert resolve_within(str(root_b), [str(root_a), str(root_b)]) == root_b.resolve()
