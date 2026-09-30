# -*- mode: python ; coding: utf-8 -*-
import shutil
from PyInstaller.utils.hooks import collect_data_files

node_path = shutil.which('node')
if not node_path:
    raise RuntimeError('Install Node.js 22+ before building Motiv (YouTube JS solver).')

a = Analysis(
    ['a1.py'],
    pathex=[],
    binaries=[('mpv.exe', '.'), ('mpv.com', '.'), ('vulkan-1.dll', '.'), (node_path, '.')],
    datas=collect_data_files('yt_dlp_ejs'),
    hiddenimports=['yt_dlp', 'yt_dlp_ejs', 'pylnk3'],
    hookspath=[],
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
    name='Motiv',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
