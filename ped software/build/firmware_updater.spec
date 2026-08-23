# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for SkyPanel Firmware Updater."""

from pathlib import Path

block_cipher = None
root = Path(SPECPATH).parent

datas = [
    (str(root / "app" / "i18n"), "app/i18n"),
    (str(root / "app" / "ui" / "assets"), "app/ui/assets"),
    (str(root / "firmware_updater_version.json"), "."),
    (str(root / "updates" / "firmware-updater"), "updates/firmware-updater"),
]

hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "msvcrt",
    "logging.handlers",
    "app.ui.firmware_update_window",
    "app.ui.update_dialog",
    "app.services.firmware_app_updater",
    "app.services.firmware_app_version",
    "app.services.firmware_updater",
    "app.services.app_updater",
    "app.services.update_source",
    "app.services.app_paths",
    "app.runtime_paths",
    "app.services.settings_manager",
    "app.services.serial_diag",
    "app.services.module_warmup",
]

a = Analysis(
    [str(root / "main_firmware_updater.py")],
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
    name="SkyPanelFirmwareUpdater",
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
    name="SkyPanelFirmwareUpdater",
)
