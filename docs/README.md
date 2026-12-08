# Validatarr documentation

- `design/` — architecture, technical findings, and open design questions.
  Written as decisions are made, not after the fact.
- `user/` — how to install, configure, and run Validatarr.

## Design docs

- [architecture.md](design/architecture.md) — why this project exists, its
  components, and the principles it's built under.
- [runtime-decision.md](design/runtime-decision.md) — native Windows vs. WSL
  for the engine, with the benchmark behind that call.
- [service-integration.md](design/service-integration.md) — Sonarr, Radarr,
  and Jellyfin API notes (authentication, endpoints used, open questions).
- [engine-design.md](design/engine-design.md) — the engine's job model,
  storage, pause/resume mechanism, and API surface sketch.
- [media-pass-features.md](design/media-pass-features.md) — running log of
  feature-by-feature decisions for the media pass itself (what's in scope,
  what's retired, what's configurable).
- [code-structure.md](design/code-structure.md) — module/file layout,
  dependency choices, and the GUI frontend decision.
- [mcp-tools.md](design/mcp-tools.md) — the MCP tool surface Claude gets,
  and the preview/confirm-token pattern for anything destructive.
- [security.md](design/security.md) — the shared local token, subprocess
  argument-list safety, and other things that need protection.
- [testing-ci.md](design/testing-ci.md) — fixture policy, CI platform
  matrix, and the first prototype's scope.

## User docs

- [configuration.md](user/configuration.md) — the local config file Validatarr
  reads its per-machine settings from.
