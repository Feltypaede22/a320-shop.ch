"""Tab: FLUG-TELEMETRIE (MSFS PFD / Autopilot / Phase)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import config
from gui.widgets.status import LedIndicator
from modules.flight_data import PHASES, FlightData, offline_flight_data


class PfdCard(QFrame):
    def __init__(self, title: str, unit: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PfdCard")
        self.setMinimumHeight(90)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        self.title = QLabel(title.upper())
        self.title.setObjectName("InfoTitle")
        self.value = QLabel("---")
        self.value.setObjectName("PfdValue")
        self.unit = QLabel(unit)
        self.unit.setObjectName("InfoHint")

        layout.addWidget(self.title)
        layout.addStretch(1)
        layout.addWidget(self.value)
        layout.addWidget(self.unit)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


class ApLed(QFrame):
    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ApChip")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(8)
        self.led = LedIndicator(size=14)
        self.label = QLabel(name)
        self.label.setObjectName("ApLabel")
        row.addWidget(self.led)
        row.addWidget(self.label, 1)

    def set_active(self, active: bool) -> None:
        self.led.set_kind("on" if active else "unknown")
        self.label.setProperty("active", "true" if active else "false")
        self.label.setObjectName("ApLabelOn" if active else "ApLabel")
        self.label.style().unpolish(self.label)
        self.label.style().polish(self.label)


class FlightTab(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build()
        self.update_data(offline_flight_data())

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("FLUG-TELEMETRIE")
        title.setObjectName("Brand")
        title.setStyleSheet("font-size: 18px;")
        self._pc_online = False
        self.link_label = QLabel(self._standby_text())
        self.link_label.setObjectName("ClockUtc")
        header.addWidget(title, 1)
        header.addWidget(self.link_label, 0)
        root.addLayout(header)

        if getattr(config, "IS_RASPBERRY_PI", False) or getattr(config, "ROLE", "") == "pi":
            sub = QLabel("PRIMARY FLIGHT  ·  AUTOPILOT  ·  PHASE  —  Telemetrie vom Flusi-PC (UDP)")
        else:
            sub = QLabel(
                "PRIMARY FLIGHT  ·  AUTOPILOT  ·  PHASE  —  Microsoft Flight Simulator"
            )
        sub.setObjectName("Subtitle")
        root.addWidget(sub)

        # PFD cards
        grid = QGridLayout()
        grid.setSpacing(8)
        self.card_alt = PfdCard("Altitude", "FEET")
        self.card_spd = PfdCard("Airspeed", "KNOTS")
        self.card_hdg = PfdCard("Heading", "MAG / TRUE")
        self.card_vs = PfdCard("Vertical Speed", "FT / MIN")
        grid.addWidget(self.card_alt, 0, 0)
        grid.addWidget(self.card_spd, 0, 1)
        grid.addWidget(self.card_hdg, 0, 2)
        grid.addWidget(self.card_vs, 0, 3)
        root.addLayout(grid)

        # Autopilot
        ap_box = QFrame()
        ap_box.setObjectName("InfoCard")
        ap_l = QVBoxLayout(ap_box)
        ap_l.setContentsMargins(12, 8, 12, 8)
        ap_l.setSpacing(8)
        ap_title = QLabel("AUTOPILOT")
        ap_title.setObjectName("PanelTitle")
        ap_l.addWidget(ap_title)

        ap_row = QHBoxLayout()
        ap_row.setSpacing(8)
        self.ap_master = ApLed("AP MASTER")
        self.ap_nav = ApLed("NAV")
        self.ap_alt = ApLed("ALT HOLD")
        self.ap_app = ApLed("APP")
        for w in (self.ap_master, self.ap_nav, self.ap_alt, self.ap_app):
            ap_row.addWidget(w, 1)
        ap_l.addLayout(ap_row)
        root.addWidget(ap_box)

        # Phase
        phase_box = QFrame()
        phase_box.setObjectName("InfoCard")
        phase_l = QVBoxLayout(phase_box)
        phase_l.setContentsMargins(12, 8, 12, 8)
        phase_l.setSpacing(6)
        p_title = QLabel("FLIGHT PHASE")
        p_title.setObjectName("PanelTitle")
        phase_l.addWidget(p_title)

        self.phase_row = QHBoxLayout()
        self.phase_row.setSpacing(4)
        self.phase_labels: dict[str, QLabel] = {}
        for i, name in enumerate(PHASES):
            lab = QLabel(name)
            lab.setObjectName("PhaseIdle")
            lab.setAlignment(Qt.AlignCenter)
            lab.setMinimumHeight(28)
            self.phase_labels[name] = lab
            self.phase_row.addWidget(lab, 1)
            if i < len(PHASES) - 1:
                arrow = QLabel("➔")
                arrow.setObjectName("PhaseArrow")
                arrow.setAlignment(Qt.AlignCenter)
                self.phase_row.addWidget(arrow, 0)
        phase_l.addLayout(self.phase_row)
        root.addWidget(phase_box)
        root.addStretch(1)

    def _is_pi(self) -> bool:
        return bool(
            getattr(config, "IS_RASPBERRY_PI", False)
            or getattr(config, "ROLE", "") == "pi"
        )

    def _standby_text(self) -> str:
        # Auf dem Pi gibt es kein lokales SimConnect — „MSFS OFFLINE“ wäre irreführend
        if self._is_pi():
            if self._pc_online:
                return "TELEMETRIE: WARTE AUF STREAM"
            return "TELEMETRIE: STANDBY"
        return "MSFS: OFFLINE"

    def set_pc_online(self, online: bool) -> None:
        """PC-Ping vom MainWindow — aktualisiert Standby-Text wenn keine Live-Daten."""
        self._pc_online = bool(online)
        text = self.link_label.text()
        if text.startswith("MSFS: LIVE"):
            return
        self.link_label.setText(self._standby_text())

    def update_data(self, data: FlightData) -> None:
        if not data.connected:
            self.link_label.setText(self._standby_text())
            self.card_alt.set_value("---")
            self.card_spd.set_value("---")
            self.card_hdg.set_value("---°")
            self.card_vs.set_value("---")
            for led in (self.ap_master, self.ap_nav, self.ap_alt, self.ap_app):
                led.set_active(False)
            # PHASES enthält kein OFFLINE — alle Chips bleiben idle
            self._set_phase("")
            return

        src = data.source.upper()
        self.link_label.setText(f"MSFS: LIVE ({src})")

        alt = data.altitude_ft
        self.card_alt.set_value(f"{alt:,.0f} FT" if alt is not None else "---")

        spd = data.airspeed_kts
        self.card_spd.set_value(f"{spd:.0f} KTS" if spd is not None else "---")

        self.card_hdg.set_value(data.heading_label())

        vs = data.vertical_speed_fpm
        if vs is None:
            self.card_vs.set_value("---")
        else:
            sign = "+" if vs >= 0 else ""
            self.card_vs.set_value(f"{sign}{vs:.0f}")

        self.ap_master.set_active(data.ap_master)
        self.ap_nav.set_active(data.ap_nav)
        self.ap_alt.set_active(data.ap_alt)
        self.ap_app.set_active(data.ap_app)
        self._set_phase(data.phase)

    def _set_phase(self, phase: str) -> None:
        for name, lab in self.phase_labels.items():
            active = name == phase
            lab.setObjectName("PhaseActive" if active else "PhaseIdle")
            lab.style().unpolish(lab)
            lab.style().polish(lab)
