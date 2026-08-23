from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox, QTabWidget, QVBoxLayout, QWidget

from app.i18n.translator import Translator, tr
from app.services.config_loader import load_config
from app.services.pcb_manager import PcbManager
from app.services.settings_manager import SettingsManager
from app.ui.dialogs.settings_dialog import SettingsDialog
from app.ui.tabs.hardware_diag_tab import HardwareDiagTab
from app.ui.tabs.lvar_editor import LvarEditorTab
from app.ui.tabs.ohp_diag_tab import OhpDiagTab
from app.ui.tabs.serial_diag_tab import SerialDiagTab


class IntegrationMainWindow(QMainWindow):
    """Lightweight integration-only window for max stability."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._translator = Translator.instance()
        self._settings = SettingsManager()
        self._translator.apply_language(self._settings.language)
        self._menu_actions: dict[str, QAction] = {}
        self.setWindowTitle("Fenix Integration Diag")
        self.resize(1180, 760)
        self.setMinimumSize(1100, 700)

        loaded = load_config()
        self._mappings = loaded.mappings
        self._pcb_manager = PcbManager()
        for hw in loaded.hardware:
            self._pcb_manager.register_from_hardware(hw)

        root = QWidget(self)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._title = QLabel("Welcome To Fenix", root)
        title = self._title
        title.setObjectName("integrationTitle")
        layout.addWidget(title)

        self._tabs = QTabWidget(root)
        layout.addWidget(self._tabs, stretch=1)
        self.setCentralWidget(root)

        bridge_running_cb = lambda: False
        bridge_stop_cb = lambda: None

        self._integration_diag = OhpDiagTab(
            self._pcb_manager,
            mappings=self._mappings,
            bridge_running_cb=bridge_running_cb,
            bridge_stop_cb=bridge_stop_cb,
            parent=self._tabs,
        )
        self._hardware_diag = HardwareDiagTab(
            self._pcb_manager,
            mappings=self._mappings,
            bridge_running_cb=bridge_running_cb,
            bridge_stop_cb=bridge_stop_cb,
            parent=self._tabs,
        )
        self._lvar_editor = LvarEditorTab(
            self._pcb_manager,
            mappings=self._mappings,
            bridge_running_cb=bridge_running_cb,
            bridge_stop_cb=bridge_stop_cb,
            parent=self._tabs,
        )
        self._serial_diag = SerialDiagTab(
            pcb_manager=self._pcb_manager,
            bridge=None,
            parent=self._tabs,
        )

        self._tabs.addTab(self._integration_diag, "Integration Diag")
        self._tabs.addTab(self._hardware_diag, "HW Diag")
        self._tabs.addTab(self._lvar_editor, "LVAR Editor")
        self._tabs.addTab(self._serial_diag, "Serial Diag")
        self._tabs.currentChanged.connect(self._on_tab_changed)
        self._on_tab_changed(0)
        self._build_menu_bar()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)
        # Startup-Refresh fuer COM-Erkennung: direkt und mit kurzem Retry.
        QTimer.singleShot(120, self._kickstart_port_discovery)
        QTimer.singleShot(1400, self._kickstart_port_discovery)

    def _on_tab_changed(self, index: int) -> None:
        pages = [
            self._integration_diag,
            self._hardware_diag,
            self._lvar_editor,
            self._serial_diag,
        ]
        for idx, page in enumerate(pages):
            if idx == index and hasattr(page, "on_tab_shown"):
                page.on_tab_shown()
            elif idx != index and hasattr(page, "on_tab_hidden"):
                page.on_tab_hidden()

    def _kickstart_port_discovery(self) -> None:
        try:
            self._pcb_manager.request_refresh(
                auto_identify=True,
                bridge_running=False,
            )
        except Exception:
            pass
        current = self._tabs.currentWidget()
        if current is not None and hasattr(current, "on_tab_shown"):
            try:
                current.on_tab_shown()
            except Exception:
                pass

    def closeEvent(self, event) -> None:  # type: ignore[override]
        for page in (
            self._integration_diag,
            self._hardware_diag,
            self._lvar_editor,
            self._serial_diag,
        ):
            shutdown = getattr(page, "shutdown", None)
            if callable(shutdown):
                try:
                    shutdown()
                except Exception:
                    pass
        super().closeEvent(event)

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()
        settings_menu = menu_bar.addMenu("")
        settings_action = QAction(self)
        settings_action.triggered.connect(self._open_settings)
        settings_menu.addAction(settings_action)
        self._menu_actions["menu.settings"] = settings_menu.menuAction()
        self._menu_actions["menu.settings.open"] = settings_action

    def _open_settings(self) -> None:
        try:
            dialog = SettingsDialog(self._settings, parent=self)
            dialog.exec()
        except Exception as exc:
            QMessageBox.critical(self, tr("settings.title"), f"{tr('settings.title')}: {exc}")

    def retranslate_ui(self) -> None:
        self.setWindowTitle("Fenix Integration Diag")
        self._title.setText("Welcome To Fenix")
        self._tabs.setTabText(0, tr("nav.ohp_diag"))
        self._tabs.setTabText(1, tr("nav.hw_diag"))
        self._tabs.setTabText(2, tr("nav.lvar_editor"))
        self._tabs.setTabText(3, tr("nav.serial_diag"))
        for key, action in self._menu_actions.items():
            action.setText(tr(key))
        for page in (self._integration_diag, self._hardware_diag, self._lvar_editor, self._serial_diag):
            fn = getattr(page, "retranslate_ui", None)
            if callable(fn):
                fn()
