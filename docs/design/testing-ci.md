# Testing and CI

## Tooling

- **pytest** for tests, **ruff** for linting/formatting — standard
  choices, no real alternative worth weighing for this project.

## Fixture policy (non-negotiable)

Automated tests — unit tests, CI, anything that runs without a human
watching — **never touch the real Sonarr/Radarr/Jellyfin or real media
files.** Only synthetic data and mocked responses. This is a direct
extension of the project's hard rule against any destructive action
without explicit go-ahead, not a judgment call with a reasonable
alternative. Any testing against the real home server stays a separate,
explicit, manually-approved action — the same way the live Sonarr/Radarr
verification tests in `media-pass-features.md` section 9 were each
confirmed individually before running.

- **ffmpeg/integrity tests**: tiny generated synthetic clips (same
  approach used for the WSL-vs-native benchmark in `runtime-decision.md`
  — `ffmpeg -f lavfi testsrc2` style sources), never real library content.
- **Sonarr/Radarr/Jellyfin tests**: mocked HTTP responses built from the
  *real* response shapes captured during tonight's live verification
  (the actual manual-import object shape, Radarr's notification fields,
  etc.) — genuinely useful fixture data since it's drawn from real
  observed behavior, not invented from the API docs alone.

## What runs when

- Lint (`ruff`) and unit tests run on every push/PR.
- Building the actual `.exe` (PyInstaller) runs on-demand or on a release
  tag only — not on every commit. The packaging step is slower and
  unnecessary for most small changes.

## CI platform matrix

**Both `windows-latest` and `ubuntu-latest`, from the start** — not
Windows-only. This directly enforces the cross-platform goal already
stated in `architecture.md` ("Platform support") continuously: a
Windows-only assumption gets caught the moment it's written, rather than
sitting unnoticed until real Linux testing begins later. Running on Linux
in CI doesn't require the actual Sonarr/Radarr/Jellyfin/ffmpeg
integration to be proven on Linux yet (that's still a later, deliberate
validation step) — it just means the *test suite itself*, with its
synthetic/mocked fixtures, must pass on both platforms from day one.

## First prototype's scope

**Depth on the core engine, a thin slice on everything else.** Real,
tested implementation of: config loading, the job/plan data model,
integrity classification (benign/finding), the track-selection rule
engine, and `pass_runner` (strip/check/encode via ffmpeg subprocess calls)
— this is the hardest, most novel logic, and the piece most worth having
real test coverage on before building anything else on top of it. The
GUI and MCP server get a minimal, functional-but-shallow version (enough
to exercise the engine end-to-end — start a job, see it finish, see a
result) rather than being skipped entirely, so there's an actual
end-to-end path to demonstrate, just without depth or polish on those two
layers yet.
