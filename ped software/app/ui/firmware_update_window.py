from __future__ import annotations

import threading

from PySide6.QtCore import QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import Translator, tr
from app.models.panels import PANEL_FIRMWARE_SPECS, PANEL_BY_NAME
from app.services.firmware_app_version import firmware_app_version, firmware_version_text
from app.services.pcb_manager import PcbManager
from app.services.settings_manager import SettingsManager
from app.ui.dialogs.firmware_language_settings_dialog import FirmwareLanguageSettingsDialog
from app.ui.styles import APP_STYLESHEET
from app.ui.tabs.firmware_updates_tab import FirmwareUpdatesTab
from app.ui.tabs.pro_micro_flash_tab import ProMicroFlashTab

SHOP_URL = "https://a320-shop.ch"
SHOP_DOWNLOADS_URL = "https://a320-shop.ch/konto/downloads"

_PROFILE_TO_PANEL = {
    "rmp": "RMP",
    "acp": "ACP",
    "tcas": "ATC-TCAS",
    "wxr": "PED-WXR",
    "ecam": "PED-ECAM-SW",
    "accu_press": "MIP-HYD-PRS",
    "chrono": "Chrono",
    "autobrake": "Autobrake",
}


class FirmwareUpdateWindow(QMainWindow):
    _app_update_check_done = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._settings = SettingsManager()
        self._translator = Translator.instance()
        self._menu_actions: dict[str, QAction] = {}
        self._app_update_check_done.connect(self._on_app_update_check_result)
        self._pcb_manager = PcbManager()

        self.resize(980, 720)
        self.setMinimumSize(860, 620)
        self.setStyleSheet(APP_STYLESHEET)

        self._updates = FirmwareUpdatesTab(
            settings=self._settings,
            simple_mode=True,
            on_firmware_downloaded=lambda _panel: self._after_firmware_download(),
            parent=self,
        )
        self._flash = ProMicroFlashTab(
            self._pcb_manager,
            github_firmware_resolver=self._resolve_github_firmware,
            parent=self,
        )

        self._tabs = QTabWidget()
        self._tabs.addTab(self._wrap_scroll(self._flash), "")
        self._tabs.addTab(self._wrap_scroll(self._updates), "")
        self._tabs.currentChanged.connect(self._on_tab_changed)

        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._build_header())
        layout.addWidget(self._tabs, stretch=1)
        self.setCentralWidget(host)

        self._build_menu_bar()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)
        QTimer.singleShot(400, self._updates.check_updates_on_startup)
        QTimer.singleShot(3500, self._sync_panel_labels_from_updates)
        QTimer.singleShot(1200, self._maybe_auto_app_update_check)

    def _sync_panel_labels_from_updates(self) -> None:
        self._flash.sync_github_panel_labels(self._updates.panel_label_map())

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(widget)
        return scroll

    def _resolve_github_firmware(self, profile_key: str) -> object:
        for spec in PANEL_FIRMWARE_SPECS:
            if spec.profile_key == profile_key:
                path = self._updates.updater.resolve_firmware_path(spec.panel_name)
                return path if path else None
        return None

    def _after_firmware_download(self) -> None:
        self._flash.sync_github_panel_labels(self._updates.panel_label_map())
        self._flash._on_panel_changed()

    def _on_tab_changed(self, index: int) -> None:
        if index == 0:
            self._flash.sync_github_panel_labels(self._updates.panel_label_map())
            self._flash.on_tab_shown()
            self._flash._on_panel_changed()
        else:
            self._flash.on_tab_hidden()

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("appHeader")

        logo_label = QLabel()
        logo_label.setObjectName("appLogo")
        logo_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        from pathlib import Path

        logo_path = Path(__file__).resolve().parent / "assets" / "logo.png"
        logo_height = 72
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            if not pixmap.isNull():
                scaled = pixmap.scaled(
                    logo_height,
                    logo_height,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                logo_label.setPixmap(scaled)
                logo_label.setFixedSize(scaled.size())

        self._title_label = QLabel()
        self._title_label.setObjectName("appTitle")
        self._subtitle_label = QLabel(firmware_version_text())
        self._subtitle_label.setObjectName("appSubtitle")

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(2)
        title_box.addWidget(self._title_label)
        title_box.addWidget(self._subtitle_label)

        row = QHBoxLayout(header)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(12)
        row.addWidget(logo_label, alignment=Qt.AlignmentFlag.AlignLeft)
        row.addLayout(title_box)
        row.addStretch()

        return header

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        settings_menu = menu_bar.addMenu("")
        settings_action = QAction(self)
        settings_action.triggered.connect(self._open_settings)
        settings_menu.addAction(settings_action)
        self._menu_actions["menu.settings.open"] = settings_action
        self._menu_actions["menu.settings"] = settings_menu.menuAction()

        help_menu = menu_bar.addMenu("")
        check_app_updates_action = QAction(self)
        check_app_updates_action.triggered.connect(self._check_app_updates_now)
        help_menu.addAction(check_app_updates_action)
        self._menu_actions["menu.help.check_updates"] = check_app_updates_action

        shop_action = QAction(self)
        shop_action.triggered.connect(lambda: self._open_url(SHOP_URL))
        help_menu.addAction(shop_action)
        self._menu_actions["menu.help.shop"] = shop_action

        downloads_action = QAction(self)
        downloads_action.triggered.connect(lambda: self._open_url(SHOP_DOWNLOADS_URL))
        help_menu.addAction(downloads_action)
        self._menu_actions["menu.help.downloads"] = downloads_action

        help_menu.addSeparator()

        about_action = QAction(self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)
        self._menu_actions["menu.help.about"] = about_action
        self._menu_actions["menu.help"] = help_menu.menuAction()

    def _maybe_auto_app_update_check(self) -> None:
        from app.services.firmware_app_updater import check_for_updates, should_auto_check

        if not should_auto_check(self._settings):
            return

        def _worker() -> None:
            try:
                info = check_for_updates(self._settings)
            except Exception:
                return
            self._app_update_check_done.emit(info)

        threading.Thread(
            target=_worker,
            daemon=True,
            name="fw-updater-app-update-check",
        ).start()

    def _on_app_update_check_result(self, info: object) -> None:
        from app.services.firmware_app_updater import UpdateInfo, ignore_until_days, is_ignored
        from app.ui.update_dialog import UpdateDialog

        if not isinstance(info, UpdateInfo):
            return
        if info.offline or not info.available or is_ignored(self._settings, info):
            return
        dlg = UpdateDialog(
            self._settings,
            info,
            self,
            lock_filename="skypanel_firmware_main.lock",
            ignore_settings_fn=ignore_until_days,
        )
        dlg.exec()

    def _check_app_updates_now(self) -> None:
        from app.services.firmware_app_updater import UpdateInfo, check_for_updates

        try:
            info = check_for_updates(self._settings)
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("update.check.title"),
                tr("update.status.error", err=str(exc)),
            )
            return
        if info.offline:
            QMessageBox.information(
                self,
                tr("update.check.title"),
                tr("update.status.offline"),
            )
            return
        if not info.available:
            QMessageBox.information(
                self,
                tr("update.check.title"),
                tr(
                    "update.status.up_to_date",
                    version=info.current_version or firmware_app_version(),
                ),
            )
            return
        from app.services.firmware_app_updater import ignore_until_days
        from app.ui.update_dialog import UpdateDialog

        dlg = UpdateDialog(
            self._settings,
            info,
            self,
            lock_filename="skypanel_firmware_main.lock",
            ignore_settings_fn=ignore_until_days,
        )
        dlg.exec()

    def _open_url(self, url: str) -> None:
        QDesktopServices.openUrl(QUrl(url))

    def _open_settings(self) -> None:
        dialog = FirmwareLanguageSettingsDialog(self._settings, parent=self)
        dialog.exec()

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            tr("fw_updater.about.title"),
            tr("fw_updater.about.text", version=firmware_app_version()),
        )

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("fw_updater.title"))
        self._title_label.setText(tr("fw_updater.title"))
        self._subtitle_label.setText(firmware_version_text())
        self._tabs.setTabText(0, tr("fw_updater.tab.flash"))
        self._tabs.setTabText(1, tr("fw_updater.tab.updates"))
        self._menu_actions["menu.settings"].setText(tr("menu.settings"))
        self._menu_actions["menu.settings.open"].setText(tr("menu.settings.open"))
        self._menu_actions["menu.help"].setText(tr("menu.help"))
        self._menu_actions["menu.help.check_updates"].setText(tr("menu.help.check_app_updates"))
        self._menu_actions["menu.help.shop"].setText(tr("menu.help.shop"))
        self._menu_actions["menu.help.downloads"].setText(tr("menu.help.downloads"))
        self._menu_actions["menu.help.about"].setText(tr("menu.help.about"))

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            self._flash.shutdown()
            self._updates.shutdown()
        except Exception:
            pass
        super().closeEvent(event)
