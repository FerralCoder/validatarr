"""MCP server entrypoint — a genuinely separate process from the engine
(the Claude desktop app manages its lifecycle, not the engine itself —
docs/design/architecture.md).

**Known stub, deliberately, not an oversight**: wiring tools.py's
functions into the actual MCP protocol (tool registration, request/
response framing, stdio transport) depends on the `mcp` package's
current API. A version check tonight found it's now at a 2.x major
version — a real jump from what's confidently known, so the risk of
writing plausible-looking but wrong integration code against a guessed
API is real. Rather than do that, this file is left as a clearly-marked
placeholder: the tool logic itself (tools.py) is real, tested, and
SDK-agnostic; only the protocol-framing glue is deferred until the
actual current `mcp` API is checked against real docs, not guessed.
"""

from __future__ import annotations


def main() -> None:
    raise NotImplementedError(
        "MCP protocol wiring is a deliberate stub — see this module's docstring. "
        "The tool logic itself lives in validatarr.mcp_server.tools and is fully "
        "tested; only the actual mcp-package integration is deferred."
    )


if __name__ == "__main__":
    main()
