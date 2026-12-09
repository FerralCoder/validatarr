# Agent instructions

This file is the single source of truth for rules any AI coding agent
working in this repository should follow. Tool-specific files (`CLAUDE.md`,
`.github/copilot-instructions.md`, etc.) just point here — update this file,
not those.

For the project's architecture and design rationale, start at
[docs/README.md](docs/README.md), not here. This file is rules, not design.

## Hard rules

- **No personal information in this repository.** No usernames, passwords,
  API keys, hostnames/IPs, or deployment-specific file paths, in code,
  comments, docs, commit messages, or test fixtures. Anything specific to a
  real deployment belongs in that machine's local config or the gitignored
  `local/` folder, never in a tracked file. Test fixtures must be synthetic.
- **Own code, written from scratch.** Existing MCP/*arr integration
  projects referenced in design docs are idea sources only — any reuse needs
  an explicit license check and careful review first, not a copy-paste.
- **No destructive media operation (re-encode, in-place rewrite, deletion)
  runs without the operator's explicit, current go-ahead.** This is a
  standing safety rule, not just a current-phase restriction — it applies
  once the engine is built and running too, not only during design review.
- **Lint every change before considering it done.** Don't rely on a
  diagnostics hook firing — actively run the relevant linter (e.g.
  `npx -y markdownlint-cli2 "<glob>"` for Markdown) on anything you write or
  edit, and fix what it reports.
- **Never suppress a security or code-scanning alert (CodeQL, Dependabot,
  etc.) to make it go away.** No inline suppression comments, no dismissing
  it via the API, no other way of silencing it without addressing the
  underlying issue. For any such alert, either fix the real problem, or lay
  out the justification for the user so *they* can dismiss it themselves —
  dismissal is their call, not something to do unasked or on their behalf.
- **Close every discovered test gap with a new test, not just a fix.**
  Whenever a bug surfaces that the existing suite should have caught but
  didn't (a crash reported by the user, a bug found while investigating
  something else, a gap noticed while fixing a related bug elsewhere), add
  a regression test that would have caught it before writing the fix itself,
  and check for the same gap pattern elsewhere in the codebase. A fix without
  a test leaves the same class of bug free to resurface or recur in another
  file.

## Platform support

Windows is the primary development and test target right now (see
[docs/design/runtime-decision.md](docs/design/runtime-decision.md) for why).
Linux support is a near-term goal, not a someday-maybe: avoid gratuitous
Windows-only assumptions when they cost nothing today (prefer
`pathlib`/`shutil.which` over hardcoded `C:\`-style paths or Windows-only
APIs), and isolate anything genuinely Windows-specific behind its own
module rather than spreading it through the codebase. Details in
[docs/design/architecture.md](docs/design/architecture.md)'s "Platform
support" section.
