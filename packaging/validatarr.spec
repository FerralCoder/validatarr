# PyInstaller spec for the single-file validatarr executable.
#
# Run from the repo root via packaging/build.sh or packaging/build.ps1
# (both just wrap `pyinstaller packaging/validatarr.spec`), or see
# README.md's "Building the executable" section.
#
# The GUI's templates/static directories are plain data at runtime
# (validatarr/engine/api/main.py resolves them relative to its own
# __file__), so they're bundled here at the same relative path they
# live at in the source tree — PyInstaller's frozen __file__ handling
# then resolves them correctly with no code changes needed.

from pathlib import Path

REPO_ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(REPO_ROOT / "validatarr" / "engine" / "__main__.py")],
    pathex=[str(REPO_ROOT)],
    datas=[
        (
            str(REPO_ROOT / "validatarr" / "engine" / "gui" / "templates"),
            "validatarr/engine/gui/templates",
        ),
        (
            str(REPO_ROOT / "validatarr" / "engine" / "gui" / "static"),
            "validatarr/engine/gui/static",
        ),
    ],
    hiddenimports=[
        "uvicorn.lifespan.on",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
    ],
    hookspath=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="validatarr",
    console=True,
    onefile=True,
)
