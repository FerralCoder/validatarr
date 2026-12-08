# Validatarr

Own MCP server + media-pass tooling for Sonarr/Radarr/Jellyfin. See
[`docs/README.md`](docs/README.md) for the full design — this file is
just how to actually run what's here.

**Status**: first prototype. Real depth on the core engine (config,
job model, integrity checking, track-selection rules, the strip/check/
encode pass itself); a thin-but-functional slice on the GUI, MCP server,
and API. See [`docs/design/testing-ci.md`](docs/design/testing-ci.md)
for exactly what that split means and why.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
npm install
mkdir -p validatarr/engine/gui/static/vendor
cp node_modules/htmx.org/dist/htmx.min.js validatarr/engine/gui/static/vendor/htmx.min.js
```

ffmpeg/ffprobe (with `libx265`) need to be on `PATH`, or pointed at
explicitly via `engine.ffmpeg_path`/`engine.ffprobe_path` in
`~/.validatarr/config.json` — see
[`docs/user/configuration.md`](docs/user/configuration.md).

## Running the tests

```bash
.venv/bin/pytest -v      # real ffmpeg integration tests included —
                          # synthetic fixtures only, see testing-ci.md
.venv/bin/ruff check validatarr tests
```

## Running the engine

```bash
.venv/bin/validatarr
# or: .venv/bin/python -m validatarr.engine
```

Then open `http://127.0.0.1:<port>/` — on first run, it asks you to set
an admin password before anything else is usable; after that, log in
each session the same way. Once logged in, **Settings** (`/setup`) is
where Sonarr/Radarr/Jellyfin, the staging path, and the admin password
are actually configured — see
[`docs/user/configuration.md`](docs/user/configuration.md). The
dashboard itself still embeds the local token for the MCP server/
automation clients to use (see
[`docs/design/security.md`](docs/design/security.md) §1a) — that part
hasn't changed.

## Building the executable

A standalone single-file executable (PyInstaller) is also available —
no Python install needed to run it afterward. Works from a completely
fresh checkout (creates `.venv` itself if it doesn't already exist):

```bash
packaging/build.sh      # Linux/WSL/macOS
```

```powershell
packaging\build.ps1     # native Windows
```

Produces `dist/validatarr` (or `dist/validatarr.exe` on Windows) —
then just run it, and open `http://127.0.0.1:8787/`. This also builds
automatically on every push/PR in CI (`build-exe` job in
`.github/workflows/ci.yml`) so a packaging break is caught immediately,
and a maintainer can manually trigger
[`.github/workflows/release.yml`](.github/workflows/release.yml) from
the Actions tab to publish a tagged GitHub Release with both platforms'
binaries attached.

## What's a known stub, on purpose

- ~~`validatarr/mcp_server/main.py` — the actual MCP-protocol wiring~~ —
  resolved: wired against the real `mcp` 2.x package (`FastMCP` was
  renamed to `mcp.server.mcpserver.MCPServer`; see that file's
  docstring), not guessed at.
- ~~The preview/confirm-token pattern from
  [`docs/design/mcp-tools.md`](docs/design/mcp-tools.md) isn't wired
  into the engine API~~ — resolved for the Sonarr/Radarr manual-import
  write path (`validatarr/engine/manual_import.py`); `start_job` itself
  still isn't token-gated, since starting a job the GUI already built
  isn't a new write against external state the way an import is.
- ~~Folder-scan/plan-building (the "rescan procedure") isn't built~~ —
  resolved: `POST /api/jobs` takes just a folder and the engine builds
  the plan itself (`validatarr/engine/scan.py`).
- ~~A `StarletteDeprecationWarning` recommends `httpx2` over `httpx`~~ —
  resolved: the project now uses `httpx2` throughout (Pydantic's
  maintained fork, taken on after confirming its API and getting real
  direction on it, not guessed at overnight). See
  `docs/design/code-structure.md`.
