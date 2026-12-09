#!/bin/sh
# Builds the standalone validatarr executable locally (Linux/WSL/macOS).
# Works from a completely fresh checkout — creates .venv if it doesn't
# exist yet. See README.md's "Building the executable" section.
set -e

cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
    echo "No .venv found — creating one..."
    python3 -m venv .venv
fi

.venv/bin/pip install -e ".[packaging]"
.venv/bin/pyinstaller --noconfirm packaging/validatarr.spec

echo
echo "Built: dist/validatarr"
echo "Run it: ./dist/validatarr"
