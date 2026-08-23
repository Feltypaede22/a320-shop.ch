# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for SkyPanel."""

import sys
from pathlib import Path

block_cipher = None
root = Path(SPECPATH).parent

datas = [
    (str(root / "config"), "config"),
    (str(root / "data"), "data"),
    (str(root / "app" / "i18n"), "app/i18n"),
    (str(root / "app" / "ui" / "assets"), "app/ui/assets"),
    (str(root / "version.json"), "."),
    (str(root / "updates"), "updates"),
]

hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "serial",
    "SimConnect",
    "win32api",
    "win32con",
    "win32file",
    "msvcrt",
    "logging.handlers",
    "app.ui.main_window",
    "app.ui.update_dialog",
    "app.services.app_updater",
    "app.services.app_version",
    "app.services.update_source",
    "app.services.app_paths",
    "app.runtime_paths",
    "app.services.module_warmup",
    "app.services.serial_diag",
    "app.services.fenix_bridge",
    "app.services.bridge_autoconnect",
    "app.services.wasm_interface_service",
    "app.services.mcdu_fenix_bridge",
    "app.services.pcb_manager",
    "app.services.winwing_hid_device",
]

a = Analysis(
    [str(root / "skypanel.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SkyPanel",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(root / "installer" / "assets" / "logo.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="SkyPanel",
)
