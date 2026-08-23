from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import Translator, tr
from app.services.settings_manager import SettingsManager


class SettingsDialog(QDialog):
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
        self.resize(760, 520)
        self._build_ui()
        self._load_values()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        self._tabs = QTabWidget()
        root.addWidget(self._tabs, stretch=1)

        self._general_tab = QWidget()
        self._general_tab_layout = QVBoxLayout(self._general_tab)
        self._general_tab_layout.setContentsMargins(0, 0, 0, 0)
        self._general_tab_layout.setSpacing(12)
        self._tabs.addTab(self._general_tab, "")

        self._general_group = QGroupBox()
        general_form = QFormLayout(self._general_group)
        self._language_combo = QComboBox()
        self._language_combo.addItem("", userData="de")
        self._language_combo.addItem("", userData="en")
        self._language_combo.currentIndexChanged.connect(self._preview_language)
        self._language_label = QLabel()
        general_form.addRow(self._language_label, self._language_combo)
        self._wasm_backend_label = QLabel()
        self._wasm_backend_value = QLabel()
        self._wasm_backend_value.setWordWrap(True)
        self._wasm_backend_value.setStyleSheet("color: #8aa0b5;")
        general_form.addRow(self._wasm_backend_label, self._wasm_backend_value)
        self._wait_sim_checkbox = QCheckBox()
        self._wait_sim_label = QLabel()
        general_form.addRow(self._wait_sim_label, self._wait_sim_checkbox)
        self._general_tab_layout.addWidget(self._general_group)

        self._log_group = QGroupBox()
        log_form = QFormLayout(self._log_group)
        self._swr_log_checkbox = QCheckBox()
        self._swr_log_label = QLabel()
        log_form.addRow(self._swr_log_label, self._swr_log_checkbox)
        self._live_dialog_log_checkbox = QCheckBox()
        self._live_dialog_log_label = QLabel()
        log_form.addRow(self._live_dialog_log_label, self._live_dialog_log_checkbox)
        self._general_tab_layout.addWidget(self._log_group)

        self._panel_tab = QWidget()
        self._panel_tab_layout = QVBoxLayout(self._panel_tab)
        self._panel_tab_layout.setContentsMargins(0, 0, 0, 0)
        self._panel_tab_layout.setSpacing(12)
        self._tabs.addTab(self._panel_tab, "")

        self._panel_group = QGroupBox()
        panel_form = QFormLayout(self._panel_group)
        self._output_push_checkbox = QCheckBox()
        self._output_push_label = QLabel()
        panel_form.addRow(self._output_push_label, self._output_push_checkbox)
        self._pot_deadband_raw_spin = QSpinBox()
        self._pot_deadband_raw_spin.setRange(1, 200)
        self._pot_deadband_raw_label = QLabel()
        panel_form.addRow(self._pot_deadband_raw_label, self._pot_deadband_raw_spin)
        self._pot_deadband_scaled_spin = QDoubleSpinBox()
        self._pot_deadband_scaled_spin.setRange(0.001, 0.5)
        self._pot_deadband_scaled_spin.setDecimals(3)
        self._pot_deadband_scaled_spin.setSingleStep(0.005)
        self._pot_deadband_scaled_label = QLabel()
        panel_form.addRow(self._pot_deadband_scaled_label, self._pot_deadband_scaled_spin)
        self._pot_min_interval_spin = QSpinBox()
        self._pot_min_interval_spin.setRange(5, 500)
        self._pot_min_interval_spin.setSuffix(" ms")
        self._pot_min_interval_label = QLabel()
        panel_form.addRow(self._pot_min_interval_label, self._pot_min_interval_spin)
        self._panel_tab_layout.addWidget(self._panel_group)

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
        language = self._settings.language
        index = self._language_combo.findData(language, Qt.ItemDataRole.UserRole)
        self._language_combo.blockSignals(True)
        self._language_combo.setCurrentIndex(index if index >= 0 else 0)
        self._language_combo.blockSignals(False)
        self._output_push_checkbox.setChecked(self._settings.output_push_enabled)
        self._pot_deadband_raw_spin.setValue(self._settings.pot_deadband_raw)
        self._pot_deadband_scaled_spin.setValue(self._settings.pot_deadband_scaled)
        self._pot_min_interval_spin.setValue(self._settings.pot_min_interval_ms)
        self._wait_sim_checkbox.setChecked(self._settings.bridge_wait_for_sim)
        self._swr_log_checkbox.setChecked(self._settings.swr_status_log_enabled)
        self._live_dialog_log_checkbox.setChecked(self._settings.live_dialog_log_enabled)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("settings.title"))
        self._language_label.setText(tr("settings.language"))
        self._language_combo.setItemText(0, tr("settings.language.de"))
        self._language_combo.setItemText(1, tr("settings.language.en"))
        self._wasm_backend_label.setText(tr("settings.sim_backend"))
        self._wasm_backend_value.setText(tr("settings.sim_backend.wasm"))
        self._wait_sim_label.setText(tr("settings.bridge_wait_for_sim"))
        self._wait_sim_checkbox.setText(tr("settings.bridge_wait_for_sim_hint"))
        self._tabs.setTabText(0, tr("settings.tab.general"))
        self._tabs.setTabText(1, tr("settings.tab.panel"))
        self._general_group.setTitle(tr("settings.general"))
        self._log_group.setTitle(tr("settings.logs"))
        self._panel_group.setTitle(tr("settings.panel"))
        self._output_push_label.setText(tr("settings.output_push"))
        self._output_push_checkbox.setText(tr("settings.output_push.hint"))
        self._pot_deadband_raw_label.setText(tr("settings.pot_deadband_raw"))
        self._pot_deadband_scaled_label.setText(tr("settings.pot_deadband_scaled"))
        self._pot_min_interval_label.setText(tr("settings.pot_min_interval"))
        self._swr_log_label.setText(tr("settings.log.ansagen"))
        self._swr_log_checkbox.setText(tr("settings.log.enable"))
        self._live_dialog_log_label.setText(tr("settings.log.live_dialog"))
        self._live_dialog_log_checkbox.setText(tr("settings.log.enable"))
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("settings.save"))
        self._buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("settings.cancel"))

    def _save(self) -> None:
        language = self._language_combo.currentData(Qt.ItemDataRole.UserRole) or "de"
        self._settings.set_language(str(language))
        self._settings.set_sim_backend("wasm")
        self._settings.set_output_push_enabled(self._output_push_checkbox.isChecked())
        self._settings.set_pot_deadband_raw(self._pot_deadband_raw_spin.value())
        self._settings.set_pot_deadband_scaled(self._pot_deadband_scaled_spin.value())
        self._settings.set_pot_min_interval_ms(self._pot_min_interval_spin.value())
        # Profil-Auswahl entfernt: immer Full-Cockpit-Verhalten.
        self._settings.set_app_profile("full_cockpit")
        self._settings.set_bridge_wait_for_sim(self._wait_sim_checkbox.isChecked())
        self._settings.set_swr_status_log_enabled(self._swr_log_checkbox.isChecked())
        self._settings.set_live_dialog_log_enabled(self._live_dialog_log_checkbox.isChecked())
        self._translator.apply_language(str(language))
        QMessageBox.information(
            self,
            tr("settings.title"),
            tr("settings.saved"),
        )
        self.accept()

    def reject(self) -> None:
        self._translator.apply_language(self._initial_language)
        super().reject()

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
