# Builds the standalone validatarr.exe locally (native Windows).
# Works from a completely fresh checkout — creates .venv if it doesn't
# exist yet. See README.md's "Building the executable" section.

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path .venv)) {
    Write-Host "No .venv found -- creating one..."
    python -m venv .venv
}

.venv\Scripts\pip install -e ".[packaging]"
.venv\Scripts\pyinstaller --noconfirm packaging\validatarr.spec

Write-Host ""
Write-Host "Built: dist\validatarr.exe"
Write-Host "Run it: dist\validatarr.exe"
