# Engine design

The engine is the one persistent process described in `architecture.md`: it
owns all job state, serves the browser GUI, and is the only thing that ever
calls Sonarr, Radarr, or Jellyfin. The MCP server and the GUI's own frontend
code are both just HTTP clients of it.

## No PowerShell dependency

The engine calls `ffmpeg`/`ffprobe` directly via subprocess — it does not
shell out to the existing `.ps1` script. The script was a useful reference
for the procedure (see the open items in `service-integration.md` and the
project's local design notes), but porting its logic fully into Python means
there's one codebase, one dependency story, and no second porting effort
required to run on Linux later (see `architecture.md`'s "Platform support").

Process priority (the original script's `BelowNormal` encode priority) and
pause/resume (below) both go through `psutil`, which is already
cross-platform — the only platform-conditional part is which priority value
to pass (Windows priority-class constants vs. POSIX niceness), which stays
isolated in one small module rather than spreading through the codebase.

## Process model

A single long-running process, started by the GUI launcher (or run as a
service later). It binds to `127.0.0.1` only — never exposed off the
machine — on a configurable default port, recorded in the local config
alongside the service settings (see `docs/user/configuration.md`). Binding
to localhost only stops *remote* access; every request still needs the
shared local token described in `docs/design/security.md`, since another
local process (or a malicious webpage in an unrelated browser tab) could
otherwise reach it just as easily as a legitimate caller:

```json
{
  "engine": {
    "port": 8787,
    "ffmpeg_path": null,
    "ffprobe_path": null,
    "local_token": "..."
  }
}
```

`ffmpeg_path`/`ffprobe_path` are optional. When unset, the engine resolves
each executable from `PATH` (`shutil.which`, which works the same way on
Windows and Linux); when set, that exact path is used instead, for setups
where the right build (e.g. one with `libx265`) isn't the one `PATH` would
find first. `local_token` is generated automatically on first run.

Only one instance should run at a time; on startup the engine checks whether
its port is already bound and refuses to start a second copy rather than
silently taking over (or colliding with) an existing one.

## Job model

A **job** is one pass over a specific folder's current plan.

- `OptInFolder` — `{ path, crf, preset }`. The persisted list of folders
  that get mode `encode`; everything else defaults to `strip`/`check`
  depending on whether anything needs dropping. Editable via the GUI and the
  engine API, not just a static file, per the earlier conversation about the
  Settings page being reachable on demand.
- `PlanEntry` — one file within a job's plan: `path`, `size`, `title`,
  `keep_audio`/`drop_audio`, `keep_subs`/`drop_subs`, `mode`
  (`strip` | `check` | `encode`), `crf`/`preset` (when `encode`), and a
  `status` that mirrors the original convention: `pending`, `done`,
  `checked`, `nochange`, `skipped`, `failed`, `damaged`, `suspect`.
- `Job` — `{ id, folder, status, created_at, started_at, finished_at,
  entries: [PlanEntry], progress, current_entry }`. `status` is one of
  `queued`, `running`, `paused`, `cancelled`, `completed`, `failed`.
  `progress` reports both dimensions side by side, each with its own
  total/complete/remaining and percentage, since file count and byte count
  can tell different stories (a handful of huge files vs. many small ones):
  `{ files: { total, complete, remaining, pct }, bytes: { total, complete,
  remaining, pct } }`.
- `HeldFile` — `{ path, size, mtime, status (damaged|suspect), message,
  first_seen, last_checked }`. A file stays held (skipped on later runs)
  until its size or modified time changes, matching the existing held-file
  rule; it's then re-queued automatically rather than needing to be manually
  cleared.

Only one job runs at a time — encodes are CPU-heavy and the runtime-decision
benchmark showed real contention when two encodes compete for the same
cores, so queuing jobs and running them one at a time is a correctness
requirement, not just a simplification. Requesting a new job while one is
active enqueues it rather than starting it immediately.

Progress is tracked by both files and bytes side by side, in keeping with
the user's standing preference for byte-based progress and ETAs (see the
project's working-style notes) while still surfacing file-count progress,
since the two can diverge a lot (one huge file left can mean "almost done"
by file count but "barely started" by bytes). Both the GUI and whatever
Claude reports conversationally read from the same `progress` structure.

## Pause/resume

Pausing a job suspends the actual running `ffmpeg` process via
`psutil.Process.suspend()`, and resuming calls `.resume()` — both calls work
identically on Windows and Linux. This takes effect immediately (no waiting
for the current file to finish) and resumes exactly where it left off, since
the process itself is frozen rather than killed. Cancelling, by contrast,
terminates the process and leaves the current file's original untouched
(the pass never replaces an original until every integrity check on the new
output passes).

## Storage

Plain JSON/JSONL files under `~/.validatarr/state/`, not a database:

- `opt_in_folders.json` — the `OptInFolder` list.
- `held_files.json` — the current `HeldFile` table.
- `jobs/<job_id>.json` — a job's plan and summary, rewritten as it
  progresses.
- `jobs/<job_id>.status.jsonl` — append-only per-file status lines, the same
  shape as the original tooling's `strip_win_status.jsonl`, so existing
  intuition about reading that file carries over directly.
- `jobs/<job_id>.log` — raw `ffmpeg` output for the job, for the GUI's live
  log tail and for after-the-fact debugging.

This is a deliberate choice over something like SQLite: state at this scale
(thousands of files, not millions; one job at a time) doesn't need a real
database, and plain JSON/JSONL stays trivially human-inspectable — matching
how the original tooling already worked, and easy to hand-edit if something
needs correcting outside the GUI.

## API surface (sketch — not final)

All under `/api/`, JSON in and out. Every route here — including
read-only ones — requires the shared local token from `docs/design/
security.md`. (The GUI the engine also serves has its own two narrow,
deliberate exceptions to that rule — see security.md for exactly which
and why — but nothing under `/api/` is ever one of them.)

- `GET /api/status` — engine health and version.
- `GET /api/config` — current settings, API keys masked.
  `PUT /api/config` — update settings; writes the local config file and
  re-initializes the Sonarr/Radarr/Jellyfin clients immediately, no restart
  needed (per the earlier Settings-page design).
- `GET /api/folders`, `POST /api/folders`, `DELETE /api/folders/{path}` —
  manage the opt-in folder list.
- `POST /api/jobs` — enqueue a job for a folder (the engine (re)builds the
  plan: probes new files, classifies tracks to drop, picks a mode per file).
  `GET /api/jobs` — queue and history. `GET /api/jobs/{id}` — full detail
  including live progress. `POST /api/jobs/{id}/cancel`,
  `POST /api/jobs/{id}/pause`, `POST /api/jobs/{id}/resume`.
- `GET /api/jobs/{id}/log/stream` — Server-Sent Events, for the GUI's live
  log tail. The MCP server doesn't need streaming — polling
  `GET /api/jobs/{id}` for a snapshot is enough for conversational status
  checks.
- `GET /api/held` — the current held-file list.
- `GET /api/sonarr/...`, `GET /api/radarr/...`, `GET /api/jellyfin/...` — a
  thin, read-only passthrough to each service for whatever the MCP server
  needs to answer questions conversationally, so the engine doesn't need a
  bespoke wrapper endpoint per *arr feature. The real API key never leaves
  the engine; callers never see it. Write operations (e.g. the manual-import
  step from the still-unresolved rename/notify problem in
  `service-integration.md`) are deliberately not part of this passthrough —
  those need their own explicit, confirmable endpoints once that design
  question is actually settled, not a generic proxy that could issue
  arbitrary writes.

This is a sketch to review, not a committed contract — exact routes/shapes
will likely shift once there's real code behind them.
