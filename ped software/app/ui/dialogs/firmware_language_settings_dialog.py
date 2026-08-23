from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from app.i18n.translator import Translator, tr
from app.services.settings_manager import SettingsManager


class FirmwareLanguageSettingsDialog(QDialog):
    """Minimal settings dialog for the standalone firmware updater (language only)."""

    def __init__(
        self,
        settings: SettingsManager,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._translator = Translator.instance()
        self._initial_language = settings.language

        self.setModal(True)
        self.resize(420, 160)
        self._build_ui()
        self._load_values()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        form = QFormLayout()
        self._language_label = QLabel()
        self._language_combo = QComboBox()
        self._language_combo.addItem("", userData="de")
        self._language_combo.addItem("", userData="en")
        self._language_combo.currentIndexChanged.connect(self._preview_language)
        form.addRow(self._language_label, self._language_combo)
        root.addLayout(form)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.accepted.connect(self._save)
        self._buttons.rejected.connect(self.reject)
        root.addWidget(self._buttons)

    def _preview_language(self, index: int) -> None:
        language = self._language_combo.itemData(index, Qt.ItemDataRole.UserRole) or "de"
        self._translator.apply_language(str(language))

    def _load_values(self) -> None:
        index = self._language_combo.findData(
            self._settings.language,
            Qt.ItemDataRole.UserRole,
        )
        self._language_combo.blockSignals(True)
        self._language_combo.setCurrentIndex(index if index >= 0 else 0)
        self._language_combo.blockSignals(False)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("fw_updater.settings.title"))
        self._language_label.setText(tr("settings.language"))
        self._language_combo.setItemText(0, tr("settings.language.de"))
        self._language_combo.setItemText(1, tr("settings.language.en"))
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("settings.save"))
        self._buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            tr("settings.cancel")
        )

    def _save(self) -> None:
        language = self._language_combo.currentData(Qt.ItemDataRole.UserRole) or "de"
        self._settings.set_language(str(language))
        self._translator.apply_language(str(language))
        QMessageBox.information(
            self,
            tr("fw_updater.settings.title"),
            tr("settings.saved"),
        )
        self.accept()

    def reject(self) -> None:
        self._translator.apply_language(self._initial_language)
        super().reject()
