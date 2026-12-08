"""Tests for validatarr.engine.priority.

Exercises real OS-level behavior against a throwaway subprocess we spawn
and kill ourselves within the test — synthetic/safe, not a real service
or media file, consistent with docs/design/testing-ci.md's fixture
policy.
"""

from __future__ import annotations

import subprocess
import sys
import time

import psutil
import pytest

from validatarr.engine import priority


@pytest.fixture
def sleeper() -> subprocess.Popen:
    """A short-lived child process we fully control, for real
    suspend/resume/priority testing without touching anything external.
    """
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell, test-only
        [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    time.sleep(0.2)  # let it actually start before we poke at it
    try:
        yield proc
    finally:
        proc.kill()
        proc.wait(timeout=5)


def _wait_until(predicate, timeout: float = 2.0, interval: float = 0.02) -> bool:
    """Poll `predicate` until it's true or `timeout` elapses.

    Process-status transitions aren't perfectly synchronous from the
    calling process's perspective — observed as genuine intermittent
    flakiness under full-suite CPU contention when asserting on the very
    next instant. Polling with a bounded timeout is the honest fix: it
    still fails if the transition genuinely never happens, it just
    doesn't race real OS scheduling.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def test_suspend_then_resume_changes_status(sleeper: subprocess.Popen) -> None:
    ps_proc = psutil.Process(sleeper.pid)
    assert ps_proc.status() != psutil.STATUS_STOPPED

    priority.suspend(sleeper.pid)
    # On POSIX this is STATUS_STOPPED; psutil normalizes suspend across
    # platforms, so checking "not running/sleeping" is the portable
    # assertion rather than hardcoding one status string.
    assert _wait_until(lambda: ps_proc.status() in (psutil.STATUS_STOPPED, "stopped"))

    priority.resume(sleeper.pid)
    assert _wait_until(lambda: ps_proc.status() != psutil.STATUS_STOPPED)


def test_lower_priority_does_not_raise(sleeper: subprocess.Popen) -> None:
    # The exact representation differs by platform (Windows priority
    # class vs. POSIX nice value) — what matters here is that lowering
    # priority on our own freshly-spawned child succeeds without special
    # privileges, on whichever platform the suite runs on.
    priority.lower_priority(sleeper.pid)


def test_suspend_resume_is_idempotent_enough_to_call_twice(
    sleeper: subprocess.Popen,
) -> None:
    priority.suspend(sleeper.pid)
    priority.suspend(sleeper.pid)  # already suspended; must not raise
    priority.resume(sleeper.pid)
    priority.resume(sleeper.pid)  # already running; must not raise
