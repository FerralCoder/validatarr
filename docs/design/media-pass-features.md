# Media pass: feature decisions (running log)

Decided feature-by-feature during design review, in the order reviewed. This
is the record of *what's in scope and how*, not the mechanics of the engine
itself (see `engine-design.md`) or the still-open rename/notify problem (see
`service-integration.md`).

## 1. Integrity / damage detection

- **Full-read check** (`ffmpeg -c copy -f null`, judged by stderr content,
  not exit code): in scope, already part of the job model's `check` mode.
- **Benign-vs-finding stderr classification**: in scope. Ships with proven
  built-in defaults (3D MVC `sps_id` out of range, TrueHD seek-boundary
  checksum errors, "keyframes not correctly marked" off-keyframe-seek
  notices, "Truncating packet" EOF lacing messages, cover-art/attached-
  picture streams excluded from the read entirely rather than worked around,
  iPhone/QuickTime's trailing zero-filled `free` atom) **plus a
  user-editable override** so a newly discovered false positive can be added
  without a code change.
- **Genuine-damage signature** (multi-MB zero-filled runs, confirmed at the
  byte level): in scope, unchanged.
- **Resumable scan state** keyed by path+size, and the held-file retry on
  size/mtime change: in scope, already in the job/held-file model.
- **Cheap header/size-only pre-check tier**: in scope, kept as an
  **optional** fast first pass ahead of the full read (not mandatory — most
  files still get their one authoritative read inside the main pass itself).
- **Windowed/time-sliced large-file reads with confirm-only-flagged-windows
  escalation**: retired. This was a workaround for the old chat-VM's ~175s
  per-call time limit. The engine is a persistent native process with no
  such constraint — it reads a file straight through in one pass, which
  also removes the seek-boundary false-positive class this mechanism caused
  (TrueHD checksum-at-seek, off-keyframe seek notices).

## 2. Audio/subtitle track selection

- **Rule configurability, overall**: fully config-driven. The language
  keep-list, the audio-format priority ranking, and the subtitle policy are
  all overridable via config/GUI, with the original rule set (keep
  eng/und/zxx/mis/mul; the specific audio-format priority ranking from
  TrueHD Atmos 7.1 down to AAC 2.0; first non-SDH English subtitle kept,
  rest dropped) shipped as the default. This is a deliberate choice to make
  this genuinely usable by someone with a different library policy, not
  just tuned to one person's rules.
- **Commentary-track language rule**: inherits the general configurable
  keep-list rather than being a fixed English-only override. If the
  keep-list is widened, commentary in that language is kept too — a
  deliberate behavior change from the original (English-only-regardless)
  rule, chosen for consistency with the configurability decision above.
- **Accessibility tracks** (audio-description, isolated-score/music-only):
  always dropped by default, any language, but with an **opt-in toggle**
  to keep them — the original rule had no such toggle; added so someone
  who wants audio-description tracks preserved can keep them.
- **Protected foreign-original titles**: kept as a feature — a
  user-maintained per-title exception list. A protected title's real
  (foreign) audio is never stripped; its foreign-language subtitles still
  are; it keeps its original language as the default audio track and
  English subtitles as the default subtitle track.
- **Foreign-original auto-flagging**: kept as a feature — a standing report
  surfacing any file whose only real (non-commentary) audio is foreign, for
  review. This catches wrong-language-tag cases as much as real foreign
  originals; a flagged file isn't necessarily added to the protected list.
- **Default-audio-track fix**: kept as its own standalone, lightweight
  operation (`mkvpropedit` for MKV, an `ffmpeg` metadata-only remux for
  MP4) — fixes just the default flag when the kept track isn't flagged
  default, without a full strip/encode rewrite.
- **Unknown-codec subtitle tracks**: carried over as a safety default — if
  ffprobe reports a subtitle stream's codec as unknown, all subtitle tracks
  on that file are dropped rather than guessing.

## 3. Container/metadata cleanup

- **MKV internal title handling**: configurable three-way mode —
  **clear** (empty), **leave** (untouched), or **set to the expected title**
  (derived from the filename). **Default: set to expected title** — a
  deliberate change from the original policy, which only ever cleared a
  junk title and explicitly never set one. `mkvpropedit`, no rewrite.
- **Scope**: MKV-only. MP4/AVI titles are left alone — clearing or setting
  them needs a full remux just for a cosmetic metadata change, which isn't
  worth the I/O on its own.

## 4. Rewrite-pass safety mechanics

These are correctness/safety logic, not preferences — unlike section 2,
deliberately **not** exposed as user config, since a misconfigured value
here could weaken a real data-loss protection rather than just change a
style choice.

- **Numeric safety thresholds** (minimum-savings gate for encode,
  duration/size tolerances): fixed in code, not configurable.
- **Encode eligibility gate** (only 8-bit yuv420p h264/mpeg4/mpeg2,
  non-HDR, no cover-art stream): fixed safety list, not configurable —
  files outside it fall back to strip/check rather than being re-encoded.
- Everything else in this category (expected-duration tail-probe check with
  same-duration fallback, warning-comparison against the original read with
  the same stream map, re-verifying the original's size/mtime immediately
  before replacing it, the one-time `-fflags +genpts` retry on an
  "unknown timestamp" remux failure, stripping stale per-stream statistics
  tags after encode, lowered OS process priority during encode) carries
  over unchanged — these are how the pass stays safe, not decisions with
  a real alternative.

## 5. Job/plan/state management

Most of this is already in `engine-design.md` (status vocabulary, the
per-folder opt-in list, rescan-by-path to catch new and replaced-in-place
files). Two items decided here:

- **Tiny-savings policy**: unconditional default — every file with
  anything removable goes into the plan however small the saving, no
  minimum-savings threshold. Matches the original decision; the file gets
  read once by the pass regardless of whether it's processed.
- **Stale-record removal**: fully automatic, every run — a plan/status/
  held-list entry whose file no longer exists is removed outright, not
  just hidden, with no confirmation step. Low risk since it only touches
  tracking records, never actual media files.

## 6. Stray sidecar cleanup

- **Deletion mode**: preview/confirm, not automatic — a deliberate change
  from the original "delete without asking" rule, to stay consistent with
  the general write-safety posture (`media-features-spec.md`'s "replace
  operations need preview and confirm") now that this is a general tool,
  not a one-off personal session with a human watching every step.
- **Artwork whitelist** (names never flagged as a stray — poster, banner,
  backdrop, fanart, logo, clearart, season\*-poster, etc.): organized as
  **named server groups**, not one flat list. The current list becomes the
  default **Jellyfin** group; other media servers (Plex, Emby, Kodi, …)
  can get their own named group with their own artwork-naming convention,
  and a group can be customized (extended/overridden) without affecting
  the others. The active deployment picks a default group and can layer
  its own additions on top of it.
- Detection logic (sidecar matches no current video's stem in the folder;
  "import in flight" judged only by sidecar mtime, never video mtime, since
  video mtimes are unreliable on some storage) carries over unchanged.

## 7. Bogus modified-date detection

- **Dropped.** Too niche to carry forward as a Validatarr feature.

## 8. Jellyfin database health

Scope decided: **API-only**, nothing that touches Jellyfin's database file
directly.

- **In scope**: detecting staleness (e.g. a file's size/metadata in
  Jellyfin not matching reality after a pass) and triggering/recommending
  a library rescan via Jellyfin's REST API.
- **In scope**: ghost-row and duplicate-season detection and cleanup,
  carried out through Jellyfin's own API (`DELETE /Items/{id}`, by exact
  ID) — the same safe mechanism the original work used, not a new
  capability.
- **Explicitly out of scope**: anything requiring direct SQLite access —
  the broader orphan-row/foreign-key audit and the raw-SQL deletes for
  rows the REST API can't reach, which the original work only did with the
  Jellyfin server stopped and a fresh verified backup in hand. That's real
  database surgery, a meaningfully bigger risk and maintenance surface than
  anything else in this list, and stays a manual, out-of-band activity.

## 9. Rename + Sonarr/Radarr/Jellyfin notify-on-replace

Previously open; decided now:

- **Approach: Option A** (Sonarr/Radarr-native manual import). The pass
  writes the new file to a staging folder outside the library; Validatarr
  calls Sonarr/Radarr's manual-import API (move mode), which names it with
  the correct codec token and sends Jellyfin its own upgrade notification.
  Options B (in-place rewrite + self-rename + rescan) and C (notify-only)
  are not pursued — B carries a documented risk of Sonarr history/
  release-group loss, and C doesn't fix the filename or Sonarr/Radarr's
  own records.
- **Live verification: done (2026-12-08), real episode, Option A pathway,
  four import cycles** (a real codec re-encode, then three release-group-
  only retags used to isolate specific questions). Findings:
  - Sonarr renames the file with the correct token on every import (codec
    token on an encode; release-group tag on a retag) — reliable across
    all four cycles.
  - Sonarr's Jellyfin notification **fires automatically on a manual
    import**, not just on its normal automatic-upgrade flow.
  - Jellyfin does **not** reliably keep the same internal item ID across a
    replacement — it changed on the first (codec) replacement and stayed
    stable on later (retag-only) ones. Not something to rely on either way;
    anything referencing "this episode's Jellyfin item" must re-resolve
    the ID after any replacement rather than caching it.
  - **Watch history survives regardless of the ID change**: `Played`,
    `PlayCount`, and `LastPlayedDate` consistently carried over (Jellyfin's
    own reconciliation almost certainly matches by season/episode number
    against the show's metadata, not by file path or item ID).
  - **Real-time library monitoring, left on, causes a transient but
    real race**: with it on, Jellyfin's own filesystem watcher and
    Sonarr's explicit notification both react to the same change
    independently. Observed effect: a brief flapping period (intermittent
    404s, a stale `Path` pointing at the now-nonexistent old filename)
    before eventually settling to the correct state. With monitoring off
    during the import, reconciliation is immediate and clean every time.
    This is a real production concern, not just a test-isolation detail —
    a live server normally runs with monitoring on, so the engine needs to
    tolerate this transient state (e.g. don't treat a 404 or stale path
    immediately after an import as a final failure) rather than assume
    the single clean path.
  - **Sidecar files (local `.nfo`/thumbnail metadata Jellyfin writes, not
    Sonarr) are orphaned on some replacements and not others, independent
    of the monitoring setting** (confirmed with monitoring off). Evidence
    from the recycle bin: the first (codec) replacement swept the old
    video *and* its `.nfo`/thumb together into Sonarr's recycle bin as one
    unit — no orphans. Three later release-group-only retags each left the
    old `.nfo`/thumb behind in the library folder while Sonarr only moved
    the video. Best explanation from the evidence (inferred from observed
    behavior, not confirmed from Sonarr's source): Sonarr's fuller
    replace-and-sweep-associated-files path likely only triggers for what
    it internally classifies as a genuine quality upgrade; a same-quality
    rename/retag takes a lighter path that touches only the video file.
    **Practical consequence: Validatarr cannot assume Sonarr will clean up
    sidecars.** The stray-sidecar-cleanup step (section 6) must run
    unconditionally after *every* Sonarr-triggered import/rename, not only
    when something "looks like" a real replacement.
  - **Conclusion: Option A works end to end**, with two things the engine
    must actually handle rather than assume: tolerate transient
    inconsistency right after an import instead of treating it as failure,
    and always run stray-sidecar cleanup afterward rather than relying on
    Sonarr to have done it.
  - **Decided: the engine never touches Jellyfin's real-time monitoring
    setting.** Considered and rejected disabling it automatically around
    each import to get the cleaner/faster settling we saw in testing.
    Rejected because: (a) `EnableRealtimeMonitor` is a per-*library*
    setting, not per-folder/item — disabling it blinds Jellyfin to every
    other change in that library, not just the one file being imported,
    for as long as it's off; and (b) the race doesn't actually corrupt
    anything — Jellyfin reached the correct final state every time we
    tested with monitoring on, it just took longer and passed through a
    stale/404-ish window first. That makes it an eventual-consistency
    delay to tolerate, not a correctness problem to engineer around by
    disabling a safety feature. The fix belongs in the engine's own
    post-import verification (bounded poll/retry, don't treat an
    immediate 404 or stale path as final failure), not in changing the
    user's Jellyfin configuration as a side effect of every import.
- **Release-group retagging**: a modified file no longer matches what the
  original release group actually published, so Validatarr claims its own
  release-group tag (`-Validatarr` in the filename, same mechanism as any
  other release group tag) when importing it, rather than keeping the
  original release group's name on a file it didn't produce. The *tag
  text* is configurable (default `"Validatarr"`), and *which operations
  trigger the retag* is also configurable — **default: full re-encodes
  only**. A lossless strip (dropping tracks, no change to the kept
  audio/video data) keeps the original release group tag by default; a
  full re-encode (genuinely different video data) does not. This wasn't
  a question the original project ever faced, since its old in-place
  rewrite approach never went through Sonarr's import/rename path at all.
- **Radarr/Movies verified too (2026-12-08), same method, one real
  movie.** Confirms the mechanism generalizes, with real differences from
  the Sonarr/TV case worth designing around rather than assuming identical
  behavior:
  - Radarr's manual-import API works the same way as Sonarr's (`folder`
    scan, `movieId` instead of `seriesId`/`episodeIds` on execute).
  - **Radarr's notification event model is genuinely different from
    Sonarr's**, not just a different on/off state — there's no
    `onImportComplete` field at all. The real flags are `onDownload`,
    `onUpgrade`, `onRename`, plus a separate `updateLibrary` toggle that's
    Radarr's own explicit "tell Jellyfin" switch. Despite the different
    model, the end result was the same: Jellyfin got notified
    automatically, no direct call needed from Validatarr.
  - Watch history (`Played`, `PlayCount`) survived exactly as it did for
    Sonarr/TV — this is not a TV-specific behavior.
  - **This specific deployment's Radarr has no recycle bin configured**
    (Sonarr's does). The old file was permanently deleted, not moved
    anywhere recoverable — confirmed by checking the recycle bin folder
    directly and finding nothing there. This is a per-deployment
    configuration fact, not a Sonarr-vs-Radarr behavioral difference, but
    it means the engine cannot assume a recycle-bin safety net exists on
    the Radarr side just because it does on the Sonarr side — check, don't
    assume, per service/per deployment.
  - **The per-file sidecar-orphan problem found in the Sonarr/TV test does
    not apply to Movies the same way.** Movie-level local metadata
    (`movie.nfo`, `folder.jpg`, `backdrop.jpg`, `landscape.jpg`,
    `logo.png`) uses **fixed, generic filenames**, not tied to the video
    file's own name — unlike TV episodes, where the `.nfo`/thumb filename
    embeds the episode video's exact filename. Renaming the video changes
    nothing about what Jellyfin names these files, so there's nothing to
    orphan. The stray-sidecar-cleanup feature's `.nfo`/thumb-orphan case
    is a **TV-episode-specific** problem, not a general one.
  - **A `.trickplay` cache folder (filename-based, both Movies and TV) was
    transiently orphaned after the rename, then disappeared** within
    about a minute — cleaned up rather than left stuck like the TV
    `.nfo`/thumb orphans were. Whether a fresh trickplay cache
    regenerates under the new name wasn't observed (trickplay generation
    is normally a separate scheduled task, not tied directly to import) —
    treat `.trickplay` folders as a lower-urgency stray type than
    `.nfo`/thumb: worth including in the stray-detection patterns, but not
    evidence of the same "stays stuck forever" severity.
  - **Jellyfin's post-import settling was milder here than for Sonarr/TV**
    (no 404s, no stale path — just a brief window where the video codec
    field was still empty) even with real-time monitoring on throughout.
    Same underlying category (a bounded settling delay to tolerate, not a
    correctness bug), just a less severe manifestation for a movie item
    than for a TV episode item. Doesn't change the decision above about
    never touching the monitoring setting — if anything it reinforces it,
    since tolerating a short, variable settling window already covers
    both severities.

## 10. Reporting

- **xlsx exports**: dropped, in favor of first-class GUI views. Rather than
  generating `.xlsx` files, the held/damaged-files list, the foreign-
  original-audio-flag list, and the per-file track-strip plan (keep/drop
  decisions) are all readable *and editable* directly in the GUI — see the
  "Platform support"/Components update in `architecture.md`. If the GUI
  genuinely covers reading and editing this data well, there's no need for
  a separate export format.
- **ETA calculation**: a rolling average of recent throughput, with a
  **large window** — not a short/twitchy one. The original work observed
  speed varying a lot file to file (slow stretches of 17-47 MB/s next to
  fast stretches of 54-95+ MB/s on the same run), so a large window avoids
  the ETA swinging wildly between files while still responding to a real,
  sustained change in speed (e.g. the disk getting busy for an extended
  period).

## 11. Confirmed out of scope

Not up for debate — carried over as-is from the original project scope:

- All Pictures work (.AAE sidecars, Live Photo pairing, HEIC indexing,
  dedupe).
- Concerts files: never mentioned in status/progress reporting.
- Any mounted/virtual-drive "Test" library path.
- One-off personal remediation tasks (specific episode replacements,
  re-enabling an unrelated backup service, deleting a superseded script) —
  operational to-dos, not Validatarr features.
