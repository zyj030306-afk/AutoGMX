# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['C:\\Users\\name is zyj\\Desktop\\school\\postgraduate\\Royal Jelly acid\\codex\\.autogmx-v0611-source-133104\\exe_bootstrap.py'],
    pathex=[],
    binaries=[('D:\\pymol\\Library\\bin\\liblzma.dll', '.'), ('D:\\pymol\\Library\\bin\\libbz2.dll', '.'), ('D:\\pymol\\Library\\bin\\tcl86t.dll', '.'), ('D:\\pymol\\Library\\bin\\tk86t.dll', '.'), ('D:\\pymol\\Library\\bin\\libssl-3-x64.dll', '.'), ('D:\\pymol\\Library\\bin\\libcrypto-3-x64.dll', '.'), ('D:\\pymol\\Library\\bin\\ffi-8.dll', '.')],
    datas=[('C:\\Users\\name is zyj\\Desktop\\school\\postgraduate\\Royal Jelly acid\\codex\\.autogmx-v0611-source-133104\\build\\windows-exe\\payload', 'payload')],
    hiddenimports=[],
    hookspath=['C:\\Users\\name is zyj\\Desktop\\school\\postgraduate\\Royal Jelly acid\\codex\\.autogmx-v0611-source-133104\\packaging\\hooks'],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='AutoGMX-Setup-v0.6.15',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='C:\\Users\\name is zyj\\Desktop\\school\\postgraduate\\Royal Jelly acid\\codex\\.autogmx-v0611-source-133104\\build\\windows-exe\\windows-version.txt',
)
