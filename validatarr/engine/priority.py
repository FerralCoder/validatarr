"""Cross-platform process priority and suspend/resume.

The one platform-conditional module in the codebase, isolated here on
purpose — see docs/design/architecture.md's "Platform support" section.
suspend()/resume() are already identical cross-platform via psutil
(Windows: NtSuspendProcess under the hood; Linux: SIGSTOP/SIGCONT); the
only real platform branch is *lowering* priority, since Windows uses
priority-class constants while POSIX uses a niceness integer.
"""

from __future__ import annotations

import sys

import psutil

# A moderate below-normal niceness on POSIX (range -20 highest to 19
# lowest priority); chosen to match the spirit of the original tooling's
# "-EncodePriority BelowNormal", not to be maximally deprioritized.
_POSIX_BELOW_NORMAL_NICE = 10


def lower_priority(pid: int) -> None:
    """Lower a process's scheduling priority so an encode doesn't starve
    the rest of the machine — docs/design/media-pass-features.md
    section 4.
    """
    proc = psutil.Process(pid)
    if sys.platform == "win32":
        proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        proc.nice(_POSIX_BELOW_NORMAL_NICE)


def suspend(pid: int) -> None:
    """True OS-level pause — freezes the process immediately, resumable
    exactly where it left off. docs/design/engine-design.md's
    "Pause/resume" section.
    """
    psutil.Process(pid).suspend()


def resume(pid: int) -> None:
    psutil.Process(pid).resume()
