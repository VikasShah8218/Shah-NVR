# -*- mode: python ; coding: utf-8 -*-
# The exe has no Git: freeze the version into BUILD.json next to the code (docs/VERSIONING_PLAN.md).
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, SPECPATH)
from app.core.version import BUILD

build_info = Path(SPECPATH) / 'build' / 'BUILD.json'
build_info.parent.mkdir(exist_ok=True)
build_info.write_text(json.dumps({'version': BUILD.version, 'commit': BUILD.commit,
                                  'built_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}), encoding='utf-8')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('ui', 'ui'), ('assets', 'assets'), ('branding.json', '.'), (str(build_info), '.')],
    hiddenimports=[],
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
    [],
    exclude_binaries=True,
    name='Shah-NVR',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Shah-NVR',
)
