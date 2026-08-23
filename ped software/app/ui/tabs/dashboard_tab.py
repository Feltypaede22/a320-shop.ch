from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from app.models.hardware import HardwareConfig
from app.models.mapping import ProjectConfig


class DashboardTab(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hardware_status = self._create_stat_card("PCB Konfiguration", "Noch nicht eingerichtet")
        self._mapping_status = self._create_stat_card("Fenix Mapping", "Noch nicht eingerichtet")
        self._firmware_status = self._create_stat_card("Firmware", "Noch nicht gebaut")
        self._device_status = self._create_stat_card("Pico Status", "Nicht verbunden")

        grid = QGridLayout()
        grid.addWidget(self._hardware_status, 0, 0)
        grid.addWidget(self._mapping_status, 0, 1)
        grid.addWidget(self._firmware_status, 1, 0)
        grid.addWidget(self._device_status, 1, 1)

        hint = QLabel(
            "Die Pin-Belegung und Fenix-Mappings werden automatisch aus dem config/ Ordner geladen. "
            "Unter Fenix Connect startest du die Verbindung zu MSFS. "
            "Unter Flash lädst du deine eigene .uf2-Firmware auf den Pico."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8aa0b5; padding: 8px 0;")

        layout = QVBoxLayout(self)
        layout.addLayout(grid)
        layout.addWidget(hint)
        layout.addStretch()

    def update_hardware(self, config: HardwareConfig | None) -> None:
        if not config:
            self._set_card(
                self._hardware_status,
                "PCB Konfiguration",
                "Noch nicht eingerichtet",
                "statusWarn",
            )
            return
        self._set_card(
            self._hardware_status,
            "PCB Konfiguration",
            f"{len(config.devices)} Geräte — {config.module_name or 'Overhead'}",
            "statusOk",
        )

    def update_mapping(self, config: ProjectConfig | None) -> None:
        if not config:
            self._set_card(
                self._mapping_status,
                "Fenix Mapping",
                "Noch nicht eingerichtet",
                "statusWarn",
            )
            return
        total = len(config.inputs) + len(config.outputs)
        self._set_card(
            self._mapping_status,
            "Fenix Mapping",
            f"{total} Mappings ({len(config.inputs)} In / {len(config.outputs)} Out)",
            "statusOk",
        )

    def update_device_status(self, text: str, level: str = "statusWarn") -> None:
        self._set_card(self._device_status, "Pico Status", text, level)

    def _create_stat_card(self, title: str, value: str) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        value_label = QLabel(value)
        value_label.setObjectName("statusWarn")
        value_label.setWordWrap(True)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        card._value_label = value_label
        return card

    def _set_card(self, card: QFrame, title: str, value: str, status_class: str) -> None:
        title_label = card.layout().itemAt(0).widget()
        title_label.setText(title)
        card._value_label.setText(value)
        card._value_label.setObjectName(status_class)
        card._value_label.style().unpolish(card._value_label)
        card._value_label.style().polish(card._value_label)
