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
  "sonarr":   {
    "url": "http://<host>:8989", "api_key": "...", "enabled": false
  },
  "radarr":   {
    "url": "http://<host>:7878", "api_key": "...", "enabled": false
  },
  "jellyfin": {
    "url": "http://<host>:8096", "api_key": "...", "enabled": true
  },
  "engine":   {
    "port": 8787,
    "ffmpeg_path": null,
    "ffprobe_path": null,
    "local_token": "...",
    "staging_path": "/path/to/staging",
    "auth_password_hash": "..."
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
- `enabled` turns a configured service on or off without clearing its URL/
  key. Jellyfin (today, the only supported media server) is the one
  service that must be enabled and configured; Sonarr/Radarr are optional
  additions — leave them disabled if you don't run them.
- `engine.port` is the local port the engine's own API/GUI listens on
  (`127.0.0.1` only, never exposed off the machine). Change it if 8787
  collides with something else already running. See
  `docs/design/engine-design.md` for the engine itself.
- `engine.ffmpeg_path`/`engine.ffprobe_path` are optional. Leave them `null`
  to resolve both executables from `PATH`; set either one to pin an exact
  path when the build `PATH` would find isn't the right one (e.g. it's
  missing `libx265`).
- `engine.staging_path` is the one folder manual-import operations are
  allowed to point at — set once during setup, editable from the Settings
  page afterward.
- `engine.local_token` is generated automatically on first run — a random
  value every local caller (the GUI page, the MCP server) must present on
  every API call, since binding to `127.0.0.1` alone doesn't stop another
  local process or a malicious webpage from reaching the engine. See
  `docs/design/security.md`. Not something to set by hand; regenerate it
  from the Settings page's "Regenerate API key" button instead, the same
  way rotating a service API key is — takes effect immediately, no
  restart needed.
- `engine.auth_password_hash` is a salted hash of the admin password set on
  the Settings page, never the plaintext. **Not yet enforced as a login
  requirement** — see `docs/design/security.md`; that's a separate,
  in-progress change. Right now it's just stored.

## Setting it up

The Settings page (linked from the dashboard, and reachable directly at
`/setup`) is where `sonarr`/`radarr`/`jellyfin`/`engine` are actually
edited — hand-editing `config.json` is no longer the only way. Jellyfin's
URL, API key, and "enabled" checkbox, plus a staging area path, are
required to leave the dashboard's "setup isn't complete" state; Sonarr and
Radarr are optional. Saving writes the file and immediately pushes the new
values to the running engine, so nothing needs to be restarted.

## Notes

- This file lives outside the repository on purpose — see the project's hard
  rule against committing personal or deployment-specific information. It is
  not tracked by git and should never be copied into the repo.
- Keys are never logged, and `GET /api/config` never returns them in full
  (`AppConfig.masked()`). The Settings page is the one exception — it
  shows real values back to whoever can already reach it, since you need
  to be able to read back what you just saved. Who can reach it at all is
  exactly the gap `docs/design/security.md` tracks closing.
