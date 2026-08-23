"""Multi-PC / Netzwerk-Einstellungen (Sidebar Network + Agent-Dialog)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import Translator, tr
from app.services.settings_manager import SettingsManager


class NetworkSettingsWidget(QWidget):
    def __init__(
        self,
        settings: SettingsManager,
        *,
        parent: QWidget | None = None,
        show_save_button: bool = True,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._translator = Translator.instance()
        self._build_ui(show_save_button)
        self.load_values()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)

    def _build_ui(self, show_save_button: bool) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self._group = QGroupBox()
        form = QFormLayout(self._group)

        self._mode_combo = QComboBox()
        self._mode_combo.addItem("", userData="standalone")
        self._mode_combo.addItem("", userData="master")
        self._mode_combo.addItem("", userData="agent")
        self._mode_combo.currentIndexChanged.connect(self._update_fields)
        self._mode_label = QLabel()
        form.addRow(self._mode_label, self._mode_combo)

        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")
        form.addRow(self._hint)

        self._master_host = QLineEdit()
        self._master_host_label = QLabel()
        form.addRow(self._master_host_label, self._master_host)

        self._master_port = QSpinBox()
        self._master_port.setRange(1024, 65535)
        self._master_port_label = QLabel()
        form.addRow(self._master_port_label, self._master_port)

        self._agent_id = QLineEdit()
        self._agent_id_label = QLabel()
        form.addRow(self._agent_id_label, self._agent_id)

        self._agent_name = QLineEdit()
        self._agent_name_label = QLabel()
        form.addRow(self._agent_name_label, self._agent_name)

        self._remote_modules = QLineEdit()
        self._remote_modules_label = QLabel()
        form.addRow(self._remote_modules_label, self._remote_modules)

        self._agent_modules = QLineEdit()
        self._agent_modules_label = QLabel()
        form.addRow(self._agent_modules_label, self._agent_modules)

        root.addWidget(self._group)

        if show_save_button:
            self._save_btn = QPushButton()
            self._save_btn.clicked.connect(self.save)
            root.addWidget(self._save_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        else:
            self._save_btn = None

        root.addStretch()

    def load_values(self) -> None:
        mode_index = self._mode_combo.findData(
            self._settings.distributed_mode,
            Qt.ItemDataRole.UserRole,
        )
        self._mode_combo.setCurrentIndex(mode_index if mode_index >= 0 else 0)
        self._master_host.setText(self._settings.distributed_master_host)
        self._master_port.setValue(self._settings.distributed_master_port)
        self._agent_id.setText(self._settings.distributed_agent_id)
        self._agent_name.setText(self._settings.distributed_agent_name)
        self._remote_modules.setText(
            ", ".join(self._settings.distributed_remote_modules)
        )
        self._agent_modules.setText(
            ", ".join(self._settings.distributed_agent_modules)
        )
        self._update_fields()

    def retranslate_ui(self) -> None:
        self._group.setTitle(tr("settings.distributed"))
        self._mode_label.setText(tr("settings.distributed.mode"))
        self._mode_combo.setItemText(0, tr("settings.distributed.mode.standalone"))
        self._mode_combo.setItemText(1, tr("settings.distributed.mode.master"))
        self._mode_combo.setItemText(2, tr("settings.distributed.mode.agent"))
        self._hint.setText(tr("settings.distributed.hint"))
        self._master_host_label.setText(tr("settings.distributed.master_host"))
        self._master_port_label.setText(tr("settings.distributed.master_port"))
        self._agent_id_label.setText(tr("settings.distributed.agent_id"))
        self._agent_name_label.setText(tr("settings.distributed.agent_name"))
        self._remote_modules_label.setText(tr("settings.distributed.remote_modules"))
        self._agent_modules_label.setText(tr("settings.distributed.agent_modules"))
        if self._save_btn is not None:
            self._save_btn.setText(tr("settings.save"))

    def _update_fields(self) -> None:
        mode = self._mode_combo.currentData(Qt.ItemDataRole.UserRole) or "standalone"
        is_master = mode == "master"
        is_agent = mode == "agent"
        self._master_port.setEnabled(is_master or is_agent)
        self._master_host.setEnabled(is_agent)
        self._agent_id.setEnabled(is_agent)
        self._agent_name.setEnabled(is_agent)
        self._remote_modules.setEnabled(is_master)
        self._agent_modules.setEnabled(is_agent)

    @staticmethod
    def _parse_module_list(text: str) -> list[str]:
        return [part.strip() for part in text.split(",") if part.strip()]

    def save(self) -> None:
        previous_mode = self._settings.distributed_mode
        mode = self._mode_combo.currentData(Qt.ItemDataRole.UserRole) or "standalone"
        self._settings.set_distributed_mode(str(mode))
        self._settings.set_distributed_master_host(self._master_host.text().strip())
        self._settings.set_distributed_master_port(self._master_port.value())
        self._settings.set_distributed_agent_id(self._agent_id.text().strip())
        self._settings.set_distributed_agent_name(self._agent_name.text().strip())
        self._settings.set_distributed_remote_modules(
            self._parse_module_list(self._remote_modules.text())
        )
        self._settings.set_distributed_agent_modules(
            self._parse_module_list(self._agent_modules.text())
        )
        parent = self.window()
        QMessageBox.information(parent, tr("nav.network"), tr("network.saved"))
        if str(mode) != previous_mode:
            QMessageBox.information(parent, tr("nav.network"), tr("network.restart_hint"))
