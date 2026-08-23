"""Tab 4: SIMBRIEF / ROUTE – ETE / ETA Zulu / Live-Countdown + METAR."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import config
from modules.metar import MetarInfo
from modules.simbrief import SimBriefOfp
from modules.user_settings import get_simbrief_username


class SimBriefTab(QWidget):
    load_clicked = Signal(str)
    refresh_clicked = Signal()
    metar_refresh_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 4)
        root.setSpacing(5)

        head = QHBoxLayout()
        title = QLabel("SIMBRIEF & ROUTE")
        title.setObjectName("Brand")
        self.btn_refresh = QPushButton("REFRESH")
        self.btn_refresh.setObjectName("BtnToggle")
        self.btn_refresh.setMinimumHeight(34)
        self.btn_refresh.clicked.connect(self.refresh_clicked.emit)
        head.addWidget(title, 1)
        head.addWidget(self.btn_refresh, 0)
        root.addLayout(head)

        id_box = QFrame()
        id_box.setObjectName("ControlPanel")
        idl = QHBoxLayout(id_box)
        idl.setContentsMargins(8, 6, 8, 6)
        self.username_edit = QLineEdit()
        self.username_edit.setObjectName("SimBriefInput")
        self.username_edit.setPlaceholderText("Navigraph-Alias oder Pilot-ID")
        initial = get_simbrief_username(config.SIMBRIEF_USERNAME)
        if initial.lower() in {"deinusername", "yourusername"}:
            initial = ""
        self.username_edit.setText(initial)
        self.username_edit.setMinimumHeight(34)
        self.btn_load = QPushButton("FLUGPLAN LADEN")
        self.btn_load.setObjectName("BtnMasterOn")
        self.btn_load.setMinimumHeight(34)
        self.btn_load.clicked.connect(
            lambda: self.load_clicked.emit(self.username_edit.text().strip())
        )
        idl.addWidget(self.username_edit, 1)
        idl.addWidget(self.btn_load, 0)
        root.addWidget(id_box)

        pair = QFrame()
        pair.setObjectName("ControlPanel")
        pl = QVBoxLayout(pair)
        pl.setContentsMargins(10, 6, 10, 6)
        self.route_pair = QLabel("----  →  ----")
        self.route_pair.setObjectName("PfdValue")
        self.route_pair.setAlignment(Qt.AlignCenter)
        self.meta = QLabel("FLT ----  ·  ACFT ----  ·  ALTN ----")
        self.meta.setObjectName("StatusHint")
        self.meta.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.route_pair)
        pl.addWidget(self.meta)
        root.addWidget(pair)

        # Drei getrennte Zeit-Felder
        times = QHBoxLayout()
        times.setSpacing(6)
        self.ete_card = self._metric_card("ETE (Flugdauer)", "--:-- h")
        self.eta_card = self._metric_card("ETA (Ankunft)", "--:-- ZULU")
        self.cdn_card = self._metric_card("LIVE COUNTDOWN", "STANDBY / NOT IN FLIGHT")
        times.addWidget(self.ete_card[0], 1)
        times.addWidget(self.eta_card[0], 1)
        times.addWidget(self.cdn_card[0], 1)
        root.addLayout(times)

        fuel_box = QFrame()
        fuel_box.setObjectName("InfoCard")
        fl = QHBoxLayout(fuel_box)
        fl.setContentsMargins(10, 6, 10, 6)
        self.fuel_label = QLabel("FUEL — %")
        self.fuel_label.setObjectName("StatusValue")
        self.fuel_bar = QProgressBar()
        self.fuel_bar.setRange(0, 100)
        self.fuel_bar.setObjectName("FuelBar")
        self.fuel_bar.setMinimumHeight(20)
        fl.addWidget(self.fuel_label, 0)
        fl.addWidget(self.fuel_bar, 1)
        root.addWidget(fuel_box)

        metar_head = QHBoxLayout()
        mt = QLabel("METAR DEP / ARR")
        mt.setObjectName("SectionTitle")
        self.btn_metar = QPushButton("REFRESH METAR")
        self.btn_metar.setObjectName("BtnToggle")
        self.btn_metar.setMinimumHeight(30)
        self.btn_metar.clicked.connect(self.metar_refresh_clicked.emit)
        metar_head.addWidget(mt, 1)
        metar_head.addWidget(self.btn_metar, 0)
        root.addLayout(metar_head)

        metar_row = QHBoxLayout()
        metar_row.setSpacing(6)
        self.dep_metar = self._metar_card("DEP")
        self.arr_metar = self._metar_card("ARR")
        metar_row.addWidget(self.dep_metar["frame"], 1)
        metar_row.addWidget(self.arr_metar["frame"], 1)
        root.addLayout(metar_row, 1)

        self.footer = QLabel("Bereit")
        self.footer.setObjectName("Footer")
        root.addWidget(self.footer)

    def _metric_card(self, title: str, value: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("PfdCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        card.setMinimumHeight(64)
        v = QVBoxLayout(card)
        v.setContentsMargins(8, 4, 8, 4)
        t = QLabel(title)
        t.setObjectName("InfoTitle")
        val = QLabel(value)
        val.setObjectName("PfdValue")
        val.setWordWrap(True)
        val.setStyleSheet("font-size: 15px;")
        v.addWidget(t)
        v.addWidget(val)
        return card, val

    def _metar_card(self, role: str) -> dict:
        frame = QFrame()
        frame.setObjectName("InfoCard")
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        v = QVBoxLayout(frame)
        v.setContentsMargins(8, 6, 8, 6)
        title = QLabel(f"{role} ----")
        title.setObjectName("PanelTitle")
        badge = QLabel("—")
        badge.setObjectName("MetarBadgeUnk")
        badge.setAlignment(Qt.AlignCenter)
        badge.setMinimumHeight(20)
        raw = QLabel("METAR —")
        raw.setObjectName("MetarText")
        raw.setWordWrap(True)
        detail = QLabel("Wind —  ·  T/Td —  ·  QNH —")
        detail.setObjectName("StatusHint")
        v.addWidget(title)
        v.addWidget(badge)
        v.addWidget(raw, 1)
        v.addWidget(detail)
        return {"frame": frame, "title": title, "badge": badge, "raw": raw, "detail": detail}

    def current_username(self) -> str:
        return self.username_edit.text().strip()

    def apply_ofp(self, ofp: SimBriefOfp) -> None:
        self.route_pair.setText(f"{ofp.origin}  →  {ofp.destination}")
        self.meta.setText(
            f"FLT {ofp.flight_number}  ·  ACFT {ofp.aircraft}  ·  ALTN {ofp.alternate}"
        )
        self.ete_card[1].setText(ofp.ete_display())
        self.eta_card[1].setText(ofp.eta_zulu_display())
        self.cdn_card[1].setText(ofp.live_countdown(in_flight=False))
        if ofp.fuel_percent is not None:
            pct = int(round(ofp.fuel_percent))
            self.fuel_bar.setValue(pct)
            detail = f" ({ofp.fuel_plan_kg:.0f} kg)" if ofp.fuel_plan_kg else ""
            self.fuel_label.setText(f"FUEL {pct}%{detail}")
        else:
            self.fuel_bar.setValue(0)
            self.fuel_label.setText("FUEL —")
        self.dep_metar["title"].setText(f"DEP {ofp.origin}")
        self.arr_metar["title"].setText(f"ARR {ofp.destination}")
        self.footer.setText(ofp.message)

    def tick_times(self, ofp: SimBriefOfp | None, in_flight: bool) -> None:
        if ofp is None or not ofp.raw_ok:
            return
        self.ete_card[1].setText(ofp.ete_display())
        self.eta_card[1].setText(ofp.eta_zulu_display())
        self.cdn_card[1].setText(ofp.live_countdown(in_flight=in_flight))

    def apply_metars(self, dep: MetarInfo | None, arr: MetarInfo | None) -> None:
        if dep is not None:
            self._fill_metar(self.dep_metar, dep)
        if arr is not None:
            self._fill_metar(self.arr_metar, arr)

    def _fill_metar(self, card: dict, info: MetarInfo) -> None:
        parts = card["title"].text().split()
        role = parts[0] if parts else "METAR"
        card["title"].setText(f"{role} {info.icao}")
        card["raw"].setText(info.raw or info.message or "METAR —")
        cat = info.category or "UNK"
        card["badge"].setText(cat)
        obj = {
            "VFR": "MetarBadgeVfr",
            "MVFR": "MetarBadgeMvfr",
            "IFR": "MetarBadgeIfr",
            "LIFR": "MetarBadgeLifr",
        }.get(cat, "MetarBadgeUnk")
        card["badge"].setObjectName(obj)
        card["badge"].style().unpolish(card["badge"])
        card["badge"].style().polish(card["badge"])
        t = "—" if info.temperature_c is None else f"{info.temperature_c:.0f}°"
        td = "—" if info.dewpoint_c is None else f"{info.dewpoint_c:.0f}°"
        qnh = "—" if info.qnh_hpa is None else f"{info.qnh_hpa}"
        card["detail"].setText(f"Wind {info.wind}  ·  T/Td {t}/{td}  ·  QNH {qnh}")
