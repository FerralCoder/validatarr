# Validatarr: architecture

## Why this exists

A hosted Claude chat session's own shell sandbox blocks outbound requests to LAN
addresses (local network services return a policy-blocked error). That makes it
impossible for a chat session to call Sonarr, Radarr, or Jellyfin directly.
Validatarr exists to work around that: software running on the same local
network as those services — which Claude can reach through other means, such
as an MCP server registered with a Claude client — can call their APIs and
drive maintenance work (like a media file "pass": a batch integrity-check /
re-encode pipeline) directly.

## Components

Two processes, not three. Originally this was sketched as engine + GUI +
MCP server as three separate pieces, but that doesn't match how Sonarr,
Radarr, and Jellyfin themselves are built — each is one process serving both
its own API and its own web UI. Validatarr follows the same pattern:

1. **Engine** — a persistent background process. Owns all job/task state
   (what's running, queued, logged, held) and all calls to Sonarr, Radarr,
   and Jellyfin — it is the single source of truth. It also serves the
   browser-based GUI directly (same local service, same pattern as the *arr
   apps), so there's no separate GUI backend. v1 GUI scope: control the
   media pass only — start/pause/cancel jobs, live log tail, job queue, the
   per-folder encode opt-in list, and (readable *and editable*, not just
   displayed) the held/damaged-files list, the foreign-original-audio-flag
   list, and the per-file track-strip plan — see
   `media-pass-features.md` section 10 for why this replaced a separate
   xlsx export feature. Includes a Settings page for configuring service
   URLs and API keys (see `docs/user/configuration.md`), reachable both on
   first run and on demand afterward. Full design: `engine-design.md`.
2. **MCP server** — a genuinely separate process (different lifecycle: the
   Claude desktop app starts and manages it, not the engine). Translates MCP
   tool calls from a Claude client into calls against the engine's local
   API. Lets Claude start, monitor, and cancel jobs, and query service
   status, conversationally. Holds no job state of its own.

Because the MCP server is a thin client of the engine's API, and the GUI is
just the engine's own served UI, there is exactly one place job state lives
— nothing can drift out of sync with it.

## Runtime target

See `runtime-decision.md` for the full native-Windows-vs-WSL evaluation. Short
version: the engine, including the actual ffmpeg encode work it drives, runs
as a native Windows process. The reason is not LAN reachability (WSL can reach
LAN services fine) — it is a measured double-digit-percent CPU throughput
penalty for the sustained, multi-threaded ffmpeg encode when run inside WSL2
versus native Windows, which compounds significantly across a library-wide
job that runs for a long time.

## Platform support

Primary development and testing target right now is Windows, since that's
where the media library and the *arr services already live and where the
encode workload performs best (see `runtime-decision.md`). Linux support is
a near-term goal, not a someday-maybe: code should avoid gratuitous
Windows-only assumptions (prefer `pathlib`/`shutil.which` over hardcoded
`C:\`-style paths or Windows-specific APIs) wherever that costs nothing today,
so that running and testing on Linux later is a validation and packaging
exercise rather than a rewrite. Where a Windows-specific mechanism is
genuinely needed (e.g. a Windows process-priority call), it should be
isolated behind a small platform-specific module rather than spread through
the codebase.

## Principles

Carried over from the project's standing rules:

- Own code, written from scratch. Existing MCP/*arr integration projects are
  reviewed as idea sources only, never reused without an explicit license
  check.
- No personal information in this repository: no usernames, hostnames/IPs,
  API keys, or deployment-specific file paths. Anything specific to a given
  machine's deployment lives in that machine's local config (see
  `docs/user/configuration.md`) and is never committed.
- No re-encode or other destructive media operation starts without explicit
  operator approval.
