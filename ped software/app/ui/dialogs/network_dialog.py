"""Dialog für Network-Einstellungen (Panel-Agent)."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QVBoxLayout

from app.i18n.translator import Translator, tr
from app.services.settings_manager import SettingsManager
from app.ui.widgets.network_settings_widget import NetworkSettingsWidget


class NetworkDialog(QDialog):
    def __init__(
        self,
        settings: SettingsManager,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._translator = Translator.instance()
        self.setModal(True)
        self.resize(640, 480)
        self._panel = NetworkSettingsWidget(settings, parent=self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(self._panel)
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("nav.network"))
        self._panel.retranslate_ui()
