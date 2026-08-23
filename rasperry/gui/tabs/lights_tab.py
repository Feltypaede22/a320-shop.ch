"""Tab 4: LICHT & SZENEN."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import config


class LightsTab(QWidget):
    scene_day_clicked = Signal()
    scene_night_clicked = Signal()
    scene_cold_clicked = Signal()
    light_on_clicked = Signal()
    light_off_clicked = Signal()
    light_toggle_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(10)

        title = QLabel("LICHT & SZENEN")
        title.setObjectName("Brand")
        title.setStyleSheet("font-size: 18px;")
        root.addWidget(title)
        sub = QLabel(f"Shelly {config.SHELLY_IP} · Szenen & manueller Override")
        sub.setObjectName("Subtitle")
        root.addWidget(sub)

        self.status = QLabel("Licht: —")
        self.status.setObjectName("StatusValue")
        root.addWidget(self.status)

        scenes = QFrame()
        scenes.setObjectName("ControlPanel")
        sl = QVBoxLayout(scenes)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(10)
        st = QLabel("SZENEN")
        st.setObjectName("PanelTitle")
        sl.addWidget(st)

        self.btn_day = QPushButton("DAY BOARDING")
        self.btn_day.setObjectName("BtnMasterOn")
        self.btn_day.setMinimumHeight(56)
        self.btn_day.setToolTip("Volles Licht / Shelly EIN")
        self.btn_day.clicked.connect(self.scene_day_clicked.emit)

        self.btn_night = QPushButton("NIGHT CRUISE")
        self.btn_night.setObjectName("BtnToggle")
        self.btn_night.setMinimumHeight(56)
        self.btn_night.setToolTip("Nacht-Profil (Licht EIN)")
        self.btn_night.clicked.connect(self.scene_night_clicked.emit)

        self.btn_cold = QPushButton("COLD & DARK")
        self.btn_cold.setObjectName("BtnMasterOff")
        self.btn_cold.setMinimumHeight(56)
        self.btn_cold.setToolTip("Licht komplett AUS")
        self.btn_cold.clicked.connect(self.scene_cold_clicked.emit)

        if config.HIDE_CURSOR:
            for b in (self.btn_day, self.btn_night, self.btn_cold):
                b.setCursor(Qt.BlankCursor)

        sl.addWidget(self.btn_day)
        sl.addWidget(self.btn_night)
        sl.addWidget(self.btn_cold)
        root.addWidget(scenes)

        manual = QFrame()
        manual.setObjectName("InfoCard")
        ml = QVBoxLayout(manual)
        ml.setContentsMargins(12, 10, 12, 10)
        mt = QLabel("MANUELL")
        mt.setObjectName("PanelTitle")
        ml.addWidget(mt)
        row = QHBoxLayout()
        for text, obj, sig in (
            ("AN", "BtnOn", self.light_on_clicked),
            ("AUS", "BtnOff", self.light_off_clicked),
            ("TOGGLE", "BtnToggle", self.light_toggle_clicked),
        ):
            btn = QPushButton(text)
            btn.setObjectName(obj)
            btn.setMinimumHeight(50)
            btn.clicked.connect(sig.emit)
            if config.HIDE_CURSOR:
                btn.setCursor(Qt.BlankCursor)
            row.addWidget(btn, 1)
        ml.addLayout(row)
        root.addWidget(manual)
        root.addStretch(1)

        self.footer = QLabel("Bereit")
        self.footer.setObjectName("Footer")
        root.addWidget(self.footer)

    def set_light_state(self, on: bool | None, hint: str = "") -> None:
        if on is None:
            self.status.setText(f"Licht: —  {hint}".strip())
        else:
            self.status.setText(f"Licht: {'AN' if on else 'AUS'}  {hint}".strip())

    def set_footer(self, message: str) -> None:
        self.footer.setText(message)
