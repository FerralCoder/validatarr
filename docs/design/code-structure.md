# Code structure (sketch — not final)

A proposed module layout for the engine and MCP server, mapping each piece
to the features already decided in `engine-design.md` and
`media-pass-features.md`. This is a sketch to review before any of it is
written, same spirit as the API surface in `engine-design.md`.

## Dependencies (proposed)

- **FastAPI** + **uvicorn** — the engine's API/GUI server. Chosen over Flask
  for native async support (useful for the SSE log stream) and because its
  request/response models (pydantic) double as the data model layer —
  `Job`/`PlanEntry`/etc. from `engine-design.md` become pydantic models
  directly, not a separate hand-rolled schema.
- **psutil** — cross-platform process priority and suspend/resume (already
  decided in `engine-design.md`).
- **httpx2** (not `httpx`) — calling Sonarr/Radarr/Jellyfin's
  APIs. Chosen over `requests` for native async support, matching
  FastAPI's async model. Switched from `httpx` to the `httpx2` fork
  once built (Pydantic-maintained, taken on for ongoing security/
  maintenance — `httpx` had stalled); same core public API, but
  `httpx2.Client`/`httpx.Client` are distinct classes, so the whole
  codebase uses `httpx2` consistently rather than mixing the two.
- Everything else (subprocess calls to `ffmpeg`/`ffprobe`, JSON/JSONL
  storage) is stdlib — deliberately not reaching for extra dependencies
  where stdlib already does the job, consistent with the storage decision
  in `engine-design.md`.

Exact version pins aren't decided here — that's a when-we-actually-build
detail, not a design one.

## Dependency pinning and update tracking

Python dependencies (FastAPI, uvicorn, psutil, httpx) are tracked natively
by GitHub Dependabot once there's a `requirements.txt`/`pyproject.toml` —
no extra setup, works the same way as any pip-based project.

**htmx** (the one frontend JS dependency, see the GUI design discussion)
is a vendored static file, not a Python package, so Dependabot has
nothing to read unless it's declared through an ecosystem manifest.
**Decided: a minimal `package.json`** declaring `htmx.org` as an npm
dependency (currently `2.0.11`, verified against the project's own
`package.json` on its `master` branch — a release-notes/search summary
claiming a `v4.0.2` "stable" release was checked and found unreliable;
GitHub's release pages are heavily JS-rendered and don't extract cleanly,
and search also surfaced an unrelated same-named project). Dependabot's
npm support then tracks it and opens PRs for version bumps/security
advisories, exactly like any other JS dependency.

This does **not** mean adopting a bundler or JS build step for the actual
app — nothing about the GUI's runtime code depends on npm. The only
build-time step is copying `node_modules/htmx.org/dist/htmx.min.js` into
the engine's actual static-assets path (`engine/gui/static/vendor/`)
before packaging the `.exe`; Node is needed only at that packaging step,
never at runtime. The alternative considered — vendoring htmx as a git
submodule pinned to a tag, which Dependabot's `gitsubmodule` ecosystem
also supports — was not chosen, since it pulls in the whole htmx source
repo as a reference rather than just the one built file, and submodules
have a reputation for day-to-day friction (explicit init/update steps,
detached-HEAD behavior) that a one-line `package.json` entry avoids.

## Proposed layout

```text
validatarr/
  engine/
    main.py             # FastAPI entrypoint; starts the server,
                         # binds 127.0.0.1:<port>
    config.py            # load/save ~/.validatarr/config.json;
                         # config pydantic models
    state.py             # paths under ~/.validatarr/state/;
                         # atomic JSON/JSONL read-write helpers
    models.py            # Job, PlanEntry, OptInFolder, HeldFile,
                         # Progress (pydantic)
    job_queue.py         # queue manager; one job at a time
    pass_runner.py       # per-file strip/check/encode logic;
                         # ffmpeg/ffprobe subprocess calls
    track_rules.py       # track-selection rules (media-pass-
                         # features.md section 2: language
                         # keep-list, audio-priority ranking,
                         # subtitle policy, commentary inherits
                         # keep-list, accessibility-track toggle,
                         # protected foreign-original list,
                         # foreign-original auto-flagging)
    integrity.py         # benign/finding classification
                         # (section 1); full-read + optional
                         # cheap pre-check tier
    sidecar_cleanup.py    # stray detection: artwork whitelist as
                         # named server groups (section 6),
                         # .nfo/thumb (TV-only, per the Radarr/
                         # Sonarr test), .trickplay folders;
                         # always preview/confirm, never automatic
    mkv_title.py          # MKV title clear/leave/set-expected
                         # (section 3), MKV-only
    default_audio_fix.py  # standalone metadata-only
                         # default-audio-track fix (section 2)
    priority.py           # the one platform-conditional module
                         # (Windows priority-class constants vs.
                         # POSIX niceness) — isolated here per
                         # architecture.md's "Platform support"
                         # principle, not spread around
    clients/
      sonarr.py            # auth, manual-import scan/execute,
                         # remote-path-mapping cache,
                         # notification-config lookup
      radarr.py            # same shape as sonarr.py, kept
                         # SEPARATE on purpose — see below
      jellyfin.py           # auth header, item lookup,
                         # post-import settle-polling, ghost-row
                         # DB-health calls (API-only, section 8)
    api/
      routes_config.py     # GET/PUT /api/config
      routes_folders.py     # /api/folders CRUD
      routes_jobs.py        # /api/jobs CRUD, cancel/pause/resume,
                         # GET .../log/stream (SSE)
      routes_held.py        # /api/held
      routes_proxy.py       # read-only passthrough to
                         # sonarr/radarr/jellyfin, for the MCP
                         # server's conversational queries
    gui/
      static/              # CSS/JS for the browser UI
      templates/            # server-rendered HTML shell
  mcp_server/
    main.py               # separate process entrypoint; the
                         # Claude desktop app manages its
                         # lifecycle, not the engine
    tools.py              # MCP tool definitions — thin wrappers
                         # calling the engine's own HTTP API,
                         # holding no state of their own
```

## Why Sonarr and Radarr stay separate clients, not one shared abstraction

Tempting to write one generic "`*arr` client" and parametrize it, but the
live testing in `media-pass-features.md` section 9 found real, concrete
behavioral differences between Sonarr and Radarr — Radarr's notification
event model (`onDownload`/`onUpgrade`/`onRename`/`updateLibrary`) isn't
just a renamed version of Sonarr's (`onUpgrade`/`onImportComplete`); this
deployment's Radarr has no recycle bin configured while Sonarr's does;
manual-import's `seriesId` vs `movieId` shapes differ. Forcing a shared
abstraction over genuinely different behavior would hide exactly the kind
of divergence that testing caught. The two clients can share a tiny
common HTTP-auth helper (both use `X-Api-Key`) — nothing beyond that.

## GUI frontend: decided

**htmx-assisted**, over plain hand-written JS or a full SPA framework.
The engine's own routes return server-rendered HTML fragments (Jinja2)
for the GUI's dynamic pieces — job progress, live log tail (via htmx's
SSE extension), the editable held-files/foreign-flag/track-plan
lists — and htmx's HTML attributes (`hx-get`, `hx-trigger`,
`hx-swap`, etc.) handle swapping them into the page, declaratively,
without hand-written DOM-manipulation JS for each interaction. No bundler,
no npm build step for the app itself — htmx is a single vendored file
(see "Dependency pinning" above). The real cost accepted by this choice:
a handful of routes need to serve both JSON (for the MCP server/API
consumers) and an HTML-fragment variant (for the GUI) of the same
underlying data — a small, deliberate duplication, not a design flaw to
fix later.
