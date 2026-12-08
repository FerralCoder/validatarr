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

```python
from validatarr.engine.api.main import create_app
from validatarr.engine.config import load_or_initialize_config
import uvicorn

config = load_or_initialize_config()  # generates engine.local_token on first run
app = create_app(config)
uvicorn.run(app, host="127.0.0.1", port=config.engine.port)
```

Then open `http://127.0.0.1:<port>/` — the page embeds the local token
itself (see [`docs/design/security.md`](docs/design/security.md) for
why that's safe), so no manual setup is needed to use the GUI.

## What's a known stub, on purpose

- `validatarr/mcp_server/main.py` — the actual MCP-protocol wiring. The
  `mcp` package jumped to a 2.x major version since this was last
  confidently known; rather than guess at a changed API, the tool
  *logic* (`validatarr/mcp_server/tools.py`) is real and tested, and
  only the protocol-framing glue is deferred.
- The preview/confirm-token pattern from
  [`docs/design/mcp-tools.md`](docs/design/mcp-tools.md) isn't wired
  into the engine API yet — `start_job` today is a direct call.
- Folder-scan/plan-building (the "rescan procedure") isn't built —
  `Job.entries` are expected to already exist when a job is created.
- ~~A `StarletteDeprecationWarning` recommends `httpx2` over `httpx`~~ —
  resolved: the project now uses `httpx2` throughout (Pydantic's
  maintained fork, taken on after confirming its API and getting real
  direction on it, not guessed at overnight). See
  `docs/design/code-structure.md`.
