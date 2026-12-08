# MCP tool surface (sketch — not final)

What Claude actually gets through the MCP server, and how state-changing
tools stay safe. The MCP server itself holds no state (see
`architecture.md`) — every tool here is a thin wrapper calling the
engine's own HTTP API (`engine-design.md`).

## Cross-cutting principle: preview, then confirm with a token

For anything destructive or hard to reverse — starting a job, deleting
stray sidecars, running a Sonarr/Radarr import, Jellyfin ghost-row
cleanup — the tool is split into two:

1. A **preview** tool that computes exactly what would happen (which
   files, what settings, what would be deleted) and returns a short-lived
   **confirmation token** bound to that exact, frozen snapshot.
2. A **confirm** tool that takes only that token and executes precisely
   the previewed action — nothing else, and nothing that's drifted since
   the preview (the token expires after a short window, e.g. 10 minutes,
   so a stale preview can't be confirmed much later against a
   since-changed state).

This isn't just a calling convention Claude is expected to follow — the
engine itself refuses a confirm call without a valid, unexpired token from
a matching preview. That makes "no destructive action without explicit
approval" a structural property of the system, not a behavioral one that
depends on Claude (or any other MCP client) getting it right every time.
It's the direct extension of the preview/confirm decision already made
for stray-sidecar deletion in `media-pass-features.md` section 6, applied
consistently everywhere else a similar risk exists.

Not everything needs this ceremony. Cancelling, pausing, or resuming an
*already-approved, already-running* job isn't a new risk — cancel just
stops early, pause/resume don't touch data — so those are direct, no
token. Editing settings (the opt-in folder list, track-selection config)
is direct too, since editing a setting doesn't *do* anything until a job
that uses it is actually started — and starting a job is exactly the
preview/confirm case.

## Read-only tools (no confirmation, ever)

- `get_engine_status` — engine health/version.
- `list_jobs` — current queue and recent history.
- `get_job(job_id)` — full detail including live progress.
- `list_held_files` — the held/damaged-file table.
- `list_opt_in_folders` — the per-folder encode opt-in list.
- `get_config` — current settings, API keys masked.
- A small set of named, specific query tools for the conversational
  questions that come up often — e.g. `get_show_status(title)`,
  `get_movie_status(title)` — rather than forcing Claude through a raw
  API path for everyday questions.
- `query_service(service, path)` — a generic read-only GET passthrough
  (to Sonarr, Radarr, or Jellyfin) as an escape valve for anything the
  named tools above don't cover. Still strictly read-only at the engine
  level regardless of what path is requested — the underlying API route
  (`engine-design.md`'s passthrough) never exposes a write.

## Direct state-changing tools (no token — low-risk/reversible)

- `cancel_job(job_id)`
- `pause_job(job_id)`
- `resume_job(job_id)`
- `set_opt_in_folder(folder, crf, preset)` / `remove_opt_in_folder(folder)`
- `update_config(...)`

## Preview/confirm tool pairs (token required)

- `preview_job(folder)` → `{token, files[], estimated_size,
  estimated_time}` / `start_job(token)`
- `preview_sidecar_cleanup(folder)` → `{token, stray_files[]}` /
  `confirm_sidecar_cleanup(token)`
- `preview_import(job_id_or_file)` → `{token, proposed_match,
  source_path, dest_path}` / `confirm_import(token)` — one conceptual
  tool pair regardless of whether the underlying service is Sonarr or
  Radarr; the engine dispatches to the right client internally. The MCP
  surface is about the *conceptual* action ("import this replacement
  file"), not which `*arr` app happens to own it — that split lives in
  the engine's own `clients/` modules (`code-structure.md`), a different
  layer with a different reason to stay separate.
- `preview_jellyfin_ghost_cleanup()` → `{token, ghost_items[]}` /
  `confirm_jellyfin_ghost_cleanup(token)`

## Decided

- **Token expiry: 10 minutes.** Long enough to review a preview (file
  list, estimated size/time) without feeling rushed, short enough that a
  stale preview can't be confirmed much later against a since-changed
  library state.
- **`query_service(service, path)` is included** as a read-only escape
  valve alongside the named tools, so Claude isn't stuck when a
  conversational question falls outside what's been explicitly built.
  Still strictly GET-only at the engine level regardless of path.
