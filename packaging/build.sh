#!/bin/sh
# Builds the standalone validatarr executable locally (Linux/WSL/macOS).
# See README.md's "Building the executable" section.
set -e

cd "$(dirname "$0")/.."

.venv/bin/pip install -e ".[packaging]"
.venv/bin/pyinstaller --noconfirm packaging/validatarr.spec

echo
echo "Built: dist/validatarr"
