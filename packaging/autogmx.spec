# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: freeze the AutoGMX GUI + CLI for the Inno Setup installer.

Builds a one-folder ``dist/AutoGMX/`` containing:
  * AutoGMX.exe       - windowed GUI (no console)
  * autogmx-cli.exe   - console CLI (install / verify / workflow / analyze)
plus bundled data (configs, templates, examples, docs). GROMACS is NOT bundled;
it is detected/reused at runtime (native Windows), and Linux-only ligand tools
run through WSL2. Build with:  pyinstaller packaging/autogmx.spec --noconfirm

This spec runs on the build machine (Windows), where PySide6/numpy/matplotlib
are installed; adjust ``hiddenimports``/``datas`` there if a module is missed.
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(os.path.abspath(SPECPATH)).parent          # noqa: F821 - SPECPATH is injected
BLOCK_CIPHER = None

# Bundle the app's read-only resources next to the executables.
datas = []
for folder in ("configs", "config", "templates", "examples"):
    source = ROOT / folder
    if source.is_dir():
        datas.append((str(source), folder))
# Compatibility reports load these matrices relative to the frozen bundle
# root, so they must be present beside the Python modules in both the legacy
# one-folder build and the one-file bootstrap build.
compatibility = ROOT / "compatibility"
if compatibility.is_dir():
    datas.append((str(compatibility), "compatibility"))
for document in (
    "README.md", "USER_GUIDE.md", "MD_WORKFLOW_GUIDE.md", "INSTALLATION.md",
    "GROMACS_OFFICIAL_AUDIT.md", "LICENSE",
):
    path = ROOT / document
    if path.is_file():
        datas.append((str(path), "."))

# Analysis/workflow submodules are imported lazily, so declare them explicitly.
hiddenimports = (
    collect_submodules("analysis")
    + collect_submodules("workflow")
    + collect_submodules("installer")
    + [
        "app.cli", "app.console", "app.main", "app.paths", "app.gui.main_window",
        "app.gui.console_page",
        "app.gui.heme_panel", "app.gui.phosphate_buffer_panel",
        "app.gui.explicit_buffer_panel", "app.gui.theme",
    ]
)
datas += collect_data_files("PySide6", includes=["**/*.qm"])

icon = ROOT / "app" / "resources" / "autogmx.ico"
icon_arg = str(icon) if icon.is_file() else None

gui_analysis = Analysis(                                # noqa: F821
    [str(ROOT / "packaging" / "entry_gui.py")],
    pathex=[str(ROOT)], binaries=[], datas=datas,
    hiddenimports=hiddenimports, hookspath=[], runtime_hooks=[],
    excludes=["tkinter"], cipher=BLOCK_CIPHER, noarchive=False,
)
cli_analysis = Analysis(                                # noqa: F821
    [str(ROOT / "packaging" / "entry_cli.py")],
    pathex=[str(ROOT)], binaries=[], datas=datas,
    hiddenimports=hiddenimports, hookspath=[], runtime_hooks=[],
    excludes=["tkinter"], cipher=BLOCK_CIPHER, noarchive=False,
)

MERGE((gui_analysis, "AutoGMX", "AutoGMX"),             # noqa: F821 - share common deps
      (cli_analysis, "autogmx-cli", "autogmx-cli"))

gui_pyz = PYZ(gui_analysis.pure, gui_analysis.zipped_data, cipher=BLOCK_CIPHER)   # noqa: F821
cli_pyz = PYZ(cli_analysis.pure, cli_analysis.zipped_data, cipher=BLOCK_CIPHER)   # noqa: F821

gui_exe = EXE(                                          # noqa: F821
    gui_pyz, gui_analysis.scripts, [], exclude_binaries=True,
    name="AutoGMX", console=False, icon=icon_arg,
    version=str(ROOT / "packaging" / "windows-version.txt") if (ROOT / "packaging" / "windows-version.txt").is_file() else None,
)
cli_exe = EXE(                                          # noqa: F821
    cli_pyz, cli_analysis.scripts, [], exclude_binaries=True,
    name="autogmx-cli", console=True, icon=icon_arg,
)

COLLECT(                                                # noqa: F821
    gui_exe, gui_analysis.binaries, gui_analysis.zipfiles, gui_analysis.datas,
    cli_exe, cli_analysis.binaries, cli_analysis.zipfiles, cli_analysis.datas,
    strip=False, upx=False, name="AutoGMX",
)
