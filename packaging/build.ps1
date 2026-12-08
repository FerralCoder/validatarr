# Builds the standalone validatarr.exe locally (native Windows).
# See README.md's "Building the executable" section.

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

.venv\Scripts\pip install -e ".[packaging]"
.venv\Scripts\pyinstaller --noconfirm packaging\validatarr.spec

Write-Host ""
Write-Host "Built: dist\validatarr.exe"
