# Security

What needs protection in this system, and what's decided for each.

## 1. Shared local token (superseded — see §1a)

**Update**: this section's threat model assumed the engine is only ever
reached from the same machine. In practice it's run reachable over
Tailscale and the LAN too, which breaks two of the assumptions below —
`GET /`'s same-origin-policy argument only stops a cross-origin
*webpage's JS* from reading the response, not a different device on the
network making a direct request, and "every data route behind the
token" stops meaning much once anyone who can reach the port can also
reach `GET /` and read the token straight out of the page source, no
JavaScript involved. §1a is the fix, landing as three stacked PRs. This
section is kept as-written below for history; don't treat its "safe
because" reasoning as current once §1a lands.

Binding the engine to `127.0.0.1` only protects against *remote* access —
it does nothing against another local process on the same machine, or
against a malicious webpage open in an unrelated browser tab. A page's
JavaScript can't read a cross-origin response, but it can still *send* a
state-changing request and have it acted on — the classic CSRF pattern,
which applies to a local API exactly as it would to a remote one. "It's
just localhost" is not, by itself, a security boundary.

**Decided**: every engine API call must include a shared local token.

- **Generation**: a random token (`secrets.token_urlsafe(32)` or
  equivalent — stdlib, no new dependency), created once on first run if
  not already present, stored in `~/.validatarr/config.json` alongside
  the other engine settings (`engine.local_token`, next to `engine.port`
  — see `user/configuration.md`).
- **Enforcement scope: every *data* route, with two narrow, deliberate
  exceptions** (refined during actual implementation — the original
  "no exceptions at all" statement didn't account for how a browser
  bootstraps the token in the first place):
  - `GET /` — serves the page shell with the token embedded in it, and
    has to be reachable before the browser has ever seen that token, or
    nothing could load at all. Safe because the browser's same-origin
    policy stops a cross-origin page's JavaScript from *reading* this
    response, even though the request itself can be sent — the token
    can't actually be exfiltrated this way, as long as this app never
    adds a permissive `Access-Control-Allow-Origin` header (it doesn't,
    and that absence is itself tested for, not just assumed).
  - `GET /static/*` — the vendored htmx.min.js has to load via a plain
    `<script src=...>` tag before htmx exists to attach the token
    header to anything. A public, non-sensitive asset file.

  Every other route — the whole `/api/*` surface and any GUI route that
  returns real data (e.g. the job list fragment) — stays behind the
  token with no exception. A read endpoint can still leak information
  about the library to an unauthenticated cross-origin request (simple
  `GET`s don't even need a CORS preflight), so the token still applies
  there.
- **How the GUI gets it**: the engine serves its own HTML, so it can
  embed the token directly into the page it renders (e.g. an
  `hx-headers` attribute on `<body>`, so htmx attaches it to every
  request automatically without per-call JS).
- **How the MCP server gets it**: it already needs to read
  `~/.validatarr/config.json` for one bootstrap fact (`engine.port`, to
  know where to connect at all) — reading `engine.local_token` from the
  same file at the same time is a minimal, already-justified extension,
  not a new category of access. The MCP server still never sees the real
  Sonarr/Radarr/Jellyfin API keys — those stay engine-side only, per the
  passthrough design in `engine-design.md`.
- **Defense in depth**: also check the request's `Origin`/`Referer`
  header server-side and reject anything that doesn't match the engine's
  own origin, independent of the token check.
- **Rotation**: natural follow-on from the already-decided Settings page
  pattern (reachable anytime, not just first-run) — regenerating the
  token can be another action available there, the same way rotating a
  Sonarr/Radarr/Jellyfin API key is. Not designed in detail yet, just
  noted as the obvious place it belongs.

## 1a. Real login + path allowlist (replacing part of §1)

Validatarr's write access to the media stack is more destructive than
Sonarr/Radarr/Jellyfin's own UIs, so it's held to at least their bar.
Of the three, Jellyfin's auth is the one with confirmed specifics —
PBKDF2-SHA512, a per-user salt, and the algorithm/iteration count
serialized alongside the hash so it can self-upgrade (rehash on login
when the stored parameters are weaker than current), confirmed via its
`CryptographyProvider.cs`. That's the scheme being matched.

**Decided**: three stacked PRs, each independently useful and
reviewable:

- **PR #1 — the setup/settings page** (`feature/setup-settings-page`,
  landed). Added `ServiceConfig.enabled`, `EngineConfig.staging_path`,
  and `EngineConfig.auth_password_hash` (`validatarr/engine/auth.py`:
  `hash_password`/`verify_password`/`needs_rehash`), plus a real `/setup`
  page to edit all of it instead of hand-editing `config.json`. No new
  access control in this PR by itself — superseded immediately by PR #2
  below, landing in the same stack.
- **PR #2 — login and sessions** (`security/login-and-sessions`, based
  on PR #1, landed). Turns the stored password into a mandatory gate:
  `validatarr/engine/sessions.py` (`SessionStore`, in-memory, 30-day flat
  expiry, one instance per `create_app()` call — not module-global, so
  tests creating multiple apps can't leak sessions between them;
  `LoginLockout`, same per-instance reasoning, 5 failures/60s per client
  IP), `POST /auth/login`/`/auth/logout`/`/auth/set-password`, and `GET /`
  branching for real: no password set → forced `setup_password.html`;
  password set, no session → `login.html`; authenticated but setup
  incomplete → redirect to `/setup`; else → dashboard.
  `_authenticated_dependency` (was `_verify_token_dependency`) now
  accepts "token header **or** valid session cookie," so the MCP server
  (header-only) is unaffected — and `/setup` moved onto that same
  protected router, since a cookie (unlike a header) survives plain
  `<a href>`/`<form>` navigation, which is what made PR #1 need the
  unprotected carve-out in the first place.

  Also implements the Origin/Referer check promised, but never actually
  built, earlier in this section: any state-changing request carrying a
  mismatched `Origin`/`Referer` is rejected (middleware, applies
  app-wide, not just to `protected`), independent of the token/session
  check. Compares *parsed* scheme+host+port, not a raw string prefix —
  an early draft used `origin.startswith(expected)`, which a request
  with `Origin: http://testserver.evil.example` would have passed
  against `http://testserver`, since the former string literally starts
  with the latter.
- **PR #3 — the path allowlist** (`security/path-allowlist`, based on
  PR #2, landed). Builds the actual fix for the CodeQL
  `py/path-injection` finding on the folder-scan PR:
  `validatarr/engine/paths.py`'s `resolve_within()`, plus the new
  `SonarrClient.get_root_folders()`/`RadarrClient.get_root_folders()`
  (`GET /api/v3/rootfolder`) and `JellyfinClient.get_library_paths()`
  (`GET /Library/VirtualFolders` — load-bearing for Jellyfin-only
  setups, not a stretch goal) these allowlists are unioned from. Not a
  hand-maintained list — derived from whichever services are actually
  active, per the "operate through the *arrs when they exist, otherwise
  use the media server's API directly" model.

  **Not wired into `scan.build_plan` or manual-import in this PR** —
  neither existed yet on this branch; they were on the separate
  `feature/folder-scan-plan-building`/`feature/manual-import-write-path`
  stack (PRs #7/#8). The actual call-site enforcement landed as part of
  rebasing #7 onto this security stack: `scan.build_plan` takes an
  `allowed_roots` parameter and calls `resolve_within(folder,
  allowed_roots)` before the walk, raising `ValueError` (mapped to a 400
  by `POST /api/jobs`) on a folder outside every active service's
  reported roots; the route computes `allowed_roots` live, once per
  call, from whichever of Sonarr/Radarr/Jellyfin are active. This
  replaced — not supplemented — the two-commit "suppress the false
  positive" attempt #7 had originally shipped with (an `lgtm[...]` tag
  that didn't work, then just the comment with no real check); per the
  standing rule in `AGENTS.md` against suppressing a scanning alert
  instead of fixing it, that history was dropped rather than kept
  alongside the real fix. Manual-import's folder is constrained the
  same way on its own rebase (#8): `POST /api/{sonarr,radarr}/import/
  preview` calls `resolve_within(payload.folder, [staging_path])` (just
  the one configured staging area, not the *arr root-folder union —
  a manual-import folder is always a staging drop point, never a
  library path) before calling `manual_import.preview_import`, 400 on a
  `ValueError`. An unset `staging_path` means an empty allowed-roots
  list, not a wildcard — never substitute `""` in for it, since
  `Path("").resolve()` is the engine process's cwd, not "nothing."

Scoped to Sonarr/Radarr/Jellyfin, as already in `AppConfig` — kept in
mind for extensibility (Whisparr/Lidarr/etc.), but no Whisparr-named
code goes into this public repo, full stop.

## 2. Subprocess argument handling for ffmpeg/ffprobe

Not hypothetical — we hit a version of this exact bug class ourselves
earlier in this project, when PowerShell interpreted `[tvdbid-72108]` in
a real filename as a wildcard pattern. The same risk applies to any
shell-interpreted subprocess invocation: a filename with brackets,
spaces, or shell metacharacters can behave unexpectedly, or worse.

**Decided (standing rule)**: `ffmpeg`/`ffprobe` are always invoked via
`subprocess` with an explicit argument list. Never `shell=True`, never a
string-concatenated command line.

## 3. Config file permissions

`~/.validatarr/config.json` holds real API keys. **Decided**: rely on the
default NTFS permissions of the user's own profile directory (readable
only by that user and admins) rather than having the engine set an
explicit restrictive ACL itself — the default is already good enough for
a single-user config file in a user's own home directory, and adding
custom ACL-setting code is complexity without a real gap to close.

## 4. Supply chain

Already handled — see `.github/dependabot.yml` and `code-structure.md`'s
"Dependency pinning and update tracking" section.

## 5. Code-signing the packaged `.exe`

Not urgent for personal use — an unsigned exe just means a Windows
SmartScreen "unrecognized publisher" prompt once. Worth revisiting if
this repo ever becomes something other people download and run, since an
unsigned binary is a much bigger trust question for a stranger than for
the person who built it. Noted for later, not decided now.
