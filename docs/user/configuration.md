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
  page afterward. Only required when Sonarr or Radarr is enabled, since
  manual-import is the only feature that uses it; leave it `null` in a
  Jellyfin-only setup.
- `engine.local_token` is generated automatically on first run — a random
  value every local caller (the GUI page, the MCP server) must present on
  every API call, since binding to `127.0.0.1` alone doesn't stop another
  local process or a malicious webpage from reaching the engine. See
  `docs/design/security.md`. Not something to set by hand; regenerate it
  from the Settings page's "Regenerate API key" button instead, the same
  way rotating a service API key is — takes effect immediately, no
  restart needed.
- `engine.auth_password_hash` is a salted hash of the admin password, never
  the plaintext — required on first run before anything else is usable,
  and the one credential that gates the browser (the GUI now requires
  logging in; the MCP server keeps using `engine.local_token` as before).
  See `docs/design/security.md` §1a.

## Setting it up

On first run, with no admin password set yet, the only page reachable at
all is a form to set one (`/auth/set-password`) — nothing else works
until that's done. From there, log in (`/auth/login`) whenever the
session expires or after a restart. Once logged in, the Settings page
(`/setup`) is where `sonarr`/`radarr`/`jellyfin`/`engine` are actually
edited — hand-editing `config.json` is no longer the only way. Jellyfin's
URL, API key, and "enabled" checkbox are required to leave the dashboard's
"setup isn't complete" state; Sonarr and Radarr are optional, and a
staging area path is only required once either of them is enabled.
Saving writes the file and immediately pushes the new values to the
running engine, so nothing needs to be restarted. Changing the admin
password from the Settings page requires entering the current
one first.

## Notes

- This file lives outside the repository on purpose — see the project's hard
  rule against committing personal or deployment-specific information. It is
  not tracked by git and should never be copied into the repo.
- Keys are never logged, and `GET /api/config` never returns them in full
  (`AppConfig.masked()`). The Settings page is the one exception — it
  shows real values back to whoever is logged in, since you need to be
  able to read back what you just saved.
