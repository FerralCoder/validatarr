# Runtime target: native Windows vs. WSL

## Question

The engine needs to (a) call Sonarr, Radarr, and Jellyfin over the LAN, and
(b) drive a long-running ffmpeg encode pass. Where should it run: natively on
Windows, or inside WSL2 on the same machine?

## Finding 1: LAN reachability is not the deciding factor

Both native Windows and WSL2 can reach LAN services directly with ordinary
outbound HTTP — neither has a proxy/allowlist restriction like a hosted chat
sandbox does. API orchestration (small HTTP GET/POST calls, polling, log
tailing) showed no meaningful latency difference between the two
environments; that part of the system could run in either one.

## Finding 2: the ffmpeg encode pass is measurably slower under WSL2

**Method**: two independently generated synthetic 720p/h264 clips (~2.4 Mbps,
10 minutes — matching the target real-world encode profile) were each encoded
with identical settings (x265, CRF 25, preset medium, audio copied) once via
native Windows ffmpeg and once via WSL2 ffmpeg, both reading/writing the same
NTFS drive (WSL2 via its Windows-filesystem mount). Which clip went to which
environment was swapped between runs to rule out content complexity as a
confound.

| | clip 1 | clip 2 | average |
| --- | --- | --- | --- |
| Native Windows | 103.57s | 102.35s | 102.96s |
| WSL2 | 120.02s | 120.58s | 120.30s |

WSL2 was consistently **~17% slower**, reproduced regardless of which clip
went to which environment. In both environments, the x265 encoder's own
reported encode fps accounted for essentially all of the wall-clock time —
meaning this is not a disk-I/O, filesystem-boundary-crossing effect (the data
volumes involved are trivial next to the decode/encode compute). It is a
CPU-side cost, most likely Hyper-V virtualization overhead affecting a
heavily multi-threaded, synchronization-heavy encoder.

## Decision

The engine — and therefore the ffmpeg encode pass it drives — runs as a
native Windows process. A ~17% penalty compounds into meaningful lost time
across a library-wide encode job that runs for a long time. The MCP server
and GUI backend run alongside it natively too, primarily to avoid
WSL-to-Windows path-translation and process-interop friction when the engine
needs to manage native Windows subprocesses and paths — not for a performance
reason.

## Caveat, and what this means for Linux support

The ~17% figure is specific to this measurement: WSL2's Hyper-V virtualization
layer versus bare native Windows, on one machine's hardware. It says nothing
about ffmpeg performance on bare-metal Linux, which does not carry this
virtualization overhead — this result is not evidence against a Linux build
performing well.

Windows is the primary target for now, since that's where the real
deployment and testing happen, but running and testing this on bare-metal
Linux later is an explicit near-term goal, not a hypothetical. See
`architecture.md`'s "Platform support" section for what that means for how
the code is written in the meantime.
