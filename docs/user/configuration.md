# Configuration

Validatarr stores per-machine settings (service URLs and API keys) in a local
config file, never in this repository:

```text
~/.validatarr/config.json
```

Resolved via the OS's own notion of the user's home directory, so the same
relative layout applies on both platforms this project targets:

- Windows: `%USERPROFILE%\.validatarr\config.json`
- Linux: `$HOME/.validatarr/config.json`

Structure:

```json
{
  "sonarr":   { "url": "http://<host>:8989", "api_key": "..." },
  "radarr":   { "url": "http://<host>:7878", "api_key": "..." },
  "jellyfin": { "url": "http://<host>:8096", "api_key": "..." },
  "engine":   {
    "port": 8787,
    "ffmpeg_path": null,
    "ffprobe_path": null,
    "local_token": "..."
  }
}
```

- `url` is the base URL of the service (no trailing slash required). The
  ports shown are each service's own standard default; only `<host>` needs
  to be filled in unless a deployment has moved a service to a non-default
  port.
- `api_key` is that service's API key:
  - Sonarr / Radarr: Settings → General → Security
  - Jellyfin: Dashboard → API Keys
- `engine.port` is the local port the engine's own API/GUI listens on
  (`127.0.0.1` only, never exposed off the machine). Change it if 8787
  collides with something else already running. See
  `docs/design/engine-design.md` for the engine itself.
- `engine.ffmpeg_path`/`engine.ffprobe_path` are optional. Leave them `null`
  to resolve both executables from `PATH`; set either one to pin an exact
  path when the build `PATH` would find isn't the right one (e.g. it's
  missing `libx265`).
- `engine.local_token` is generated automatically on first run — a random
  value every local caller (the GUI page, the MCP server) must present on
  every API call, since binding to `127.0.0.1` alone doesn't stop another
  local process or a malicious webpage from reaching the engine. See
  `docs/design/security.md`. Not something to set by hand; regenerating it
  (if ever needed) is a Settings-page action, the same way rotating a
  service API key is.

## Setting it up

On first run, if this file is missing or incomplete for sonarr/radarr/
jellyfin, the GUI shows a setup form instead of the normal dashboard. The
port field for each service is pre-filled with its standard default
(Sonarr 8989, Radarr 7878, Jellyfin 8096) so only the host and API key
normally need to be entered. You can also
reopen the same form at any time from the GUI's **Settings** page to update a
URL or rotate a key — saving there writes the file and immediately pushes the
new values to the running engine, so nothing needs to be restarted.

## Notes

- This file lives outside the repository on purpose — see the project's hard
  rule against committing personal or deployment-specific information. It is
  not tracked by git and should never be copied into the repo.
- Keys are never logged or displayed in full by the engine, MCP server, or
  GUI once saved.
