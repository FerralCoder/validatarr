# Sonarr / Radarr / Jellyfin: integration notes

## Authentication

- **Sonarr / Radarr**: send the API key as an `X-Api-Key` request header.
  Confirmed against `GET /api/v3/system/status`.
- **Jellyfin**: send the API key via the `Authorization` header, in the
  form:

  ```text
  Authorization: MediaBrowser Token="<api_key>"
  ```

  Confirmed against `GET /System/Info`. Two older/alternate methods — the
  `X-Emby-Token` header and the `?api_key=` query parameter — were both
  rejected (401) on the Jellyfin version tested here, despite the key itself
  being valid and the server otherwise reachable (its unauthenticated
  `GET /System/Info/Public` endpoint responded normally). **Use the
  `Authorization: MediaBrowser Token="..."` header, not the legacy
  alternatives.**

## Read-only connectivity check (reference)

All three services were confirmed reachable with simple read-only GETs:

- Sonarr: `GET {base_url}/api/v3/system/status`
- Radarr: `GET {base_url}/api/v3/system/status`
- Jellyfin: `GET {base_url}/System/Info` (authenticated), or
  `GET {base_url}/System/Info/Public` (unauthenticated — useful as a pure
  reachability check independent of whether the API key is valid)

## Manual import (Sonarr) — verified write path

The rename/notify problem (previously listed here as open) is resolved —
see `media-pass-features.md` section 9 for the full result of the live
test. The mechanics confirmed working, for reference:

- `GET /api/v3/manualimport?folder={path}` scans a folder and proposes a
  match. **Do not also pass `seriesId`** on this scan call — doing so made
  Sonarr scan and return files from the series' existing library folder
  instead of the given staging folder, not just filter within it. Scope
  the scan by `folder` alone; let Sonarr auto-detect the series/episode
  from the staged file's name and media info, and only pass
  `seriesId`/`episodeIds` explicitly in the follow-up execute call.
- `POST /api/v3/command` with `name: "ManualImport"`, the matched file
  object from the scan, and `importMode: "move"` executes the import. Poll
  `GET /api/v3/command/{id}` until `status` is `completed`.
- A folder doesn't need to be a pre-registered root folder or
  download-client path — any path under a drive Sonarr's instance has
  mounted works. (This Sonarr instance runs containerized with Windows
  drives bind-mounted in — its own path mapping, readable via
  `GET /api/v3/remotepathmapping`, is the authoritative source for
  translating a native Windows path to the one to pass in API calls.)
- Scanning a file that's already inside a known library folder (e.g. to
  correct an already-imported file's metadata) does **not** give a usable
  result — Sonarr returns a minimal object with series/episode/quality
  left unresolved. To re-import an existing file (not just a new one),
  move it out to the staging folder first, scan it there (where Sonarr
  resolves everything correctly), then import it back — the same
  mechanism as a brand-new file, just round-tripped.
- Jellyfin does not need to be called directly afterward — Sonarr's own
  configured notification (`GET /api/v3/notification`, implementation
  `MediaBrowser`) fires automatically on a manual import, not just on its
  normal automatic-upgrade flow. But see `media-pass-features.md` section
  9 for two things the engine must handle rather than assume: a transient
  inconsistency window right after import if Jellyfin's real-time
  monitoring is on, and sidecar files Sonarr doesn't reliably clean up on
  every kind of replacement.

## Open questions

Not yet resolved:

- Which write operations beyond manual-import the engine actually needs,
  and what confirmation/preview step precedes each one generally (see
  `media-pass-features.md` section 6 for the stray-sidecar-deletion
  precedent: preview/confirm, not automatic, for destructive operations).

Resolved: Radarr's manual-import path works the same way as Sonarr's and
has been live-tested — see `media-pass-features.md` section 9. Its
notification event model is genuinely different from Sonarr's
(`onDownload`/`onUpgrade`/`onRename`/`updateLibrary`, no
`onImportComplete`), but the practical result is the same: Jellyfin gets
notified automatically. One real per-deployment difference found, not a
Sonarr-vs-Radarr behavioral one: this deployment's Radarr has no recycle
bin configured, so a replaced file is genuinely gone, not recoverable —
check each service's own recycle-bin config rather than assuming parity
across them.
