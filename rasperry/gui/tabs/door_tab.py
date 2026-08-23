"""Tab 1: DOOR / POWER – Banner, Master-Buttons."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import config
from gui.widgets.status import LedIndicator


class DoorBanner(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DoorBannerStandby")
        self.setMinimumHeight(56)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 14, 8)
        row.setSpacing(12)
        self.led_l = LedIndicator(size=22)
        self.led_r = LedIndicator(size=22)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = QLabel("COCKPIT STANDBY / READY")
        self.title.setObjectName("DoorBannerTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.sub = QLabel("DOOR DISPLAY")
        self.sub.setObjectName("DoorBannerSub")
        self.sub.setAlignment(Qt.AlignCenter)
        col.addWidget(self.title)
        col.addWidget(self.sub)
        row.addWidget(self.led_l)
        row.addLayout(col, 1)
        row.addWidget(self.led_r)
        self.set_flight_active(False)

    def set_flight_active(self, active: bool) -> None:
        if active:
            self.apply_mode(
                "flight",
                "FLIGHT IN PROGRESS — DO NOT DISTURB",
                "PC / MSFS ACTIVE",
            )
        else:
            self.apply_mode(
                "open",
                "COCKPIT STANDBY / READY",
                "DOOR DISPLAY · SYSTEMS IDLE",
            )

    def apply_mode(self, mode: str, title: str, subtitle: str) -> None:
        """mode: open | board | flight | dnd"""
        mode = (mode or "open").lower()
        if mode in ("dnd", "flight"):
            self.setObjectName("DoorBannerFlight")
            self.led_l.set_kind("off")
            self.led_r.set_kind("off")
        elif mode == "board":
            self.setObjectName("DoorBannerBoard")
            self.led_l.set_kind("unknown")
            self.led_r.set_kind("unknown")
        else:
            self.setObjectName("DoorBannerStandby")
            self.led_l.set_kind("on")
            self.led_r.set_kind("on")
        self.title.setText(title)
        self.sub.setText(subtitle)
        self.style().unpolish(self)
        self.style().polish(self)


class DoorTab(QWidget):
    master_power_on_clicked = Signal()
    master_shutdown_clicked = Signal()
    passenger_view_reset_clicked = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self._compact = compact
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if self._compact else Qt.ScrollBarAlwaysOff
        )
        body = QWidget()
        root = QVBoxLayout(body)
        m = 6 if self._compact else 12
        root.setContentsMargins(m, m, m, m)
        root.setSpacing(6 if self._compact else 12)

        head = QHBoxLayout()
        brand = QLabel("DOOR / POWER")
        brand.setObjectName("Brand")
        brand.setStyleSheet("font-size: 14px;" if self._compact else "font-size: 20px;")
        self.clock = QLabel("—")
        self.clock.setObjectName("ClockUtc")
        self.clock.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(brand, 1)
        head.addWidget(self.clock, 0)
        root.addLayout(head)

        self.banner = DoorBanner()
        if self._compact:
            self.banner.setMinimumHeight(44)
        root.addWidget(self.banner)

        pad = 6 if self._compact else 12
        vpad = 4 if self._compact else 8

        link = QFrame()
        link.setObjectName("ControlPanel")
        ll = QHBoxLayout(link)
        ll.setContentsMargins(pad, vpad, pad, vpad)
        ll.setSpacing(8 if self._compact else 10)
        self.fenix_led = LedIndicator(size=18)
        self.fenix_led.set_kind("off")
        self.fenix_status = QLabel("FENIX CONTROL: —")
        self.fenix_status.setObjectName("PanelTitle")
        self.fenix_hint = QLabel("Warte auf Status…")
        self.fenix_hint.setObjectName("StatusHint")
        ll.addWidget(self.fenix_led, 0)
        ll.addWidget(self.fenix_status, 0)
        ll.addWidget(self.fenix_hint, 1)
        root.addWidget(link)

        packs = QFrame()
        packs.setObjectName("ControlPanel")
        plp = QHBoxLayout(packs)
        plp.setContentsMargins(pad, vpad, pad, vpad)
        plp.setSpacing(8 if self._compact else 10)
        self.packs_led = LedIndicator(size=18)
        self.packs_led.set_kind("off")
        self.packs_status = QLabel("PACKS: OFF")
        self.packs_status.setObjectName("PanelTitle")
        self.packs_hint = QLabel(
            "Pack 1/2 Druckknöpfe (nicht Temp-Regler) → Wind/Shelly"
        )
        self.packs_hint.setObjectName("StatusHint")
        plp.addWidget(self.packs_led, 0)
        plp.addWidget(self.packs_status, 0)
        plp.addWidget(self.packs_hint, 1)
        root.addWidget(packs)

        flow = QFrame()
        flow.setObjectName("ControlPanel")
        plf = QHBoxLayout(flow)
        plf.setContentsMargins(pad, vpad, pad, vpad)
        plf.setSpacing(8 if self._compact else 10)
        self.flow_led = LedIndicator(size=18)
        self.flow_led.set_kind("unknown")
        self.flow_status = QLabel("PACK FLOW: —")
        self.flow_status.setObjectName("PanelTitle")
        self.flow_hint = QLabel("Drehschalter LO / NORM / HI — warte auf Bridge")
        self.flow_hint.setObjectName("StatusHint")
        plf.addWidget(self.flow_led, 0)
        plf.addWidget(self.flow_status, 0)
        plf.addWidget(self.flow_hint, 1)
        root.addWidget(flow)

        air = QFrame()
        air.setObjectName("ControlPanel")
        pla = QHBoxLayout(air)
        pla.setContentsMargins(pad, vpad, pad, vpad)
        pla.setSpacing(8 if self._compact else 10)
        self.air_led = LedIndicator(size=18)
        self.air_led.set_kind("unknown")
        self.air_status = QLabel("AIR COND: —")
        self.air_status.setObjectName("PanelTitle")
        self.air_hint = QLabel("CKPT / FWD / AFT Temp-Regler — warte auf Bridge")
        self.air_hint.setObjectName("StatusHint")
        pla.addWidget(self.air_led, 0)
        pla.addWidget(self.air_status, 0)
        pla.addWidget(self.air_hint, 1)
        root.addWidget(air)

        # Passagier-Sicht nur auf Flusi-PC sinnvoll — auf Pi/Compact ausblenden
        self.passenger_led = LedIndicator(size=18)
        self.passenger_led.set_kind("off")
        self.passenger_status = QLabel("Passagier-Sicht: AUS")
        self.passenger_status.setObjectName("PanelTitle")
        self.passenger_hint = QLabel(
            "MSFS Pop-out → 2. Display / borderless (ohne OBS)"
        )
        self.passenger_hint.setObjectName("StatusHint")
        self.btn_passenger_center = QPushButton("Sichtfenster zentrieren")
        self.btn_camera_reset = QPushButton("Kamera-Sicht Reset")
        if not self._compact and not getattr(config, "IS_RASPBERRY_PI", False):
            passenger = QFrame()
            passenger.setObjectName("ControlPanel")
            pp = QVBoxLayout(passenger)
            pp.setContentsMargins(pad, vpad, pad, vpad)
            pp.setSpacing(8)
            prow = QHBoxLayout()
            prow.setSpacing(10)
            prow.addWidget(self.passenger_led, 0)
            prow.addWidget(self.passenger_status, 0)
            prow.addWidget(self.passenger_hint, 1)
            pp.addLayout(prow)
            btn_row = QHBoxLayout()
            btn_row.setSpacing(8)
            self.btn_passenger_center.setMinimumHeight(44)
            self.btn_passenger_center.clicked.connect(
                self.passenger_view_reset_clicked.emit
            )
            self.btn_camera_reset.setMinimumHeight(44)
            self.btn_camera_reset.clicked.connect(self.passenger_view_reset_clicked.emit)
            if config.HIDE_CURSOR:
                self.btn_passenger_center.setCursor(Qt.BlankCursor)
                self.btn_camera_reset.setCursor(Qt.BlankCursor)
            btn_row.addWidget(self.btn_passenger_center, 1)
            btn_row.addWidget(self.btn_camera_reset, 1)
            pp.addLayout(btn_row)
            root.addWidget(passenger)
        else:
            self.passenger_led.hide()
            self.passenger_status.hide()
            self.passenger_hint.hide()
            self.btn_passenger_center.hide()
            self.btn_camera_reset.hide()

        panel = QFrame()
        panel.setObjectName("ControlPanel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(pad + 2, pad, pad + 2, pad)
        pl.setSpacing(8 if self._compact else 14)
        pt = QLabel("MASTER CONTROL")
        pt.setObjectName("PanelTitle")
        pl.addWidget(pt)

        master_h = 52 if self._compact else 80
        self.btn_on = QPushButton("MASTER POWER ON")
        self.btn_on.setObjectName("BtnMasterOn")
        self.btn_on.setMinimumHeight(master_h)
        self.btn_on.clicked.connect(self.master_power_on_clicked.emit)

        self.btn_off = QPushButton("COCKPIT OFF")
        self.btn_off.setObjectName("BtnMasterOff")
        self.btn_off.setMinimumHeight(master_h)
        self.btn_off.clicked.connect(self.master_shutdown_clicked.emit)

        if config.HIDE_CURSOR:
            self.btn_on.setCursor(Qt.BlankCursor)
            self.btn_off.setCursor(Qt.BlankCursor)

        pl.addWidget(self.btn_on)
        pl.addWidget(self.btn_off)

        hint = QLabel(
            "ON = Wake-on-LAN + Shelly Licht + Chime/TTS\n"
            "OFF = Licht AUS + Shutdown-UDP + Power-Down/TTS"
        )
        hint.setObjectName("StatusHint")
        hint.setAlignment(Qt.AlignCenter)
        if self._compact:
            hint.setWordWrap(True)
        pl.addWidget(hint)
        root.addWidget(panel, 1)

        self.footer = QLabel("Status: Bereit")
        self.footer.setObjectName("FooterAccent")
        root.addWidget(self.footer)

        body.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        scroll.setWidget(body)
        outer.addWidget(scroll)

    def set_flight_active(self, active: bool) -> None:
        self.banner.set_flight_active(active)

    def set_footer(self, message: str) -> None:
        self.footer.setText(f"Status: {message}")

    def set_fenix_control_status(self, running: bool, detail: str = "") -> None:
        if running:
            self.fenix_led.set_kind("on")
            self.fenix_status.setText("FENIX CONTROL: OFFEN")
            self.fenix_hint.setText(
                detail or "Control Panel laeuft — DOME via Bridge/Panel-UDP"
            )
        else:
            self.fenix_led.set_kind("off")
            self.fenix_status.setText("FENIX CONTROL: GESCHLOSSEN")
            self.fenix_hint.setText(
                detail or "Control Panel zu — DOME ueber Standalone-Bridge"
            )

    def set_packs_status(
        self, pack1_on: bool, pack2_on: bool | None = None
    ) -> None:
        # Rueckwaertskompatibel: set_packs_status(True) == beide/gesamt
        if pack2_on is None:
            pack2_on = bool(pack1_on)
            pack1_on = bool(pack1_on)
        any_on = bool(pack1_on or pack2_on)
        self.packs_led.set_kind("on" if any_on else "off")
        self.packs_status.setText(
            f"PACK1: {'ON' if pack1_on else 'OFF'}  |  "
            f"PACK2: {'ON' if pack2_on else 'OFF'}"
        )
        if any_on:
            self.packs_hint.setText("Druckknöpfe — Ventilation / Shelly Fan aktiv")
        else:
            self.packs_hint.setText("Beide Packs OFF — Druckknöpfe am Overhead")

    def set_pack_flow(self, flow: int | str | None) -> None:
        """flow: 0/1/2 oder 'LO'/'NORM'/'HI'."""
        labels = {0: "LO", 1: "NORM", 2: "HI"}
        label = "—"
        idx: int | None = None
        if isinstance(flow, str):
            u = flow.strip().upper()
            rev = {"LO": 0, "NORM": 1, "HI": 2}
            if u in rev:
                idx = rev[u]
                label = u
        elif flow is not None:
            try:
                idx = max(0, min(2, int(round(float(flow)))))
                label = labels[idx]
            except (TypeError, ValueError):
                idx = None
        self.flow_status.setText(f"PACK FLOW: {label}")
        if idx == 0:
            self.flow_led.set_kind("unknown")
            self.flow_hint.setText("LO — reduzierter Pack-Flow (80%)")
        elif idx == 2:
            self.flow_led.set_kind("on")
            self.flow_hint.setText("HI — hoher Pack-Flow (120%)")
        elif idx == 1:
            self.flow_led.set_kind("on")
            self.flow_hint.setText("NORM — normaler Pack-Flow (100%)")
        else:
            self.flow_led.set_kind("off")
            self.flow_hint.setText("Drehschalter LO / NORM / HI — warte auf Bridge")

    def set_air_cond_status(
        self, ckpt: float | None, fwd: float | None, aft: float | None
    ) -> None:
        def pct(v: float | None) -> str:
            if v is None:
                return "—"
            return f"{int(round(max(0.0, min(1.0, float(v))) * 100))}%"

        self.air_led.set_kind("on")
        self.air_status.setText("AIR COND (Drehregler)")
        self.air_hint.setText(
            f"Cockpit {pct(ckpt)}   FWD Cabin {pct(fwd)}   AFT Cabin {pct(aft)}"
        )

    def set_passenger_view_status(
        self,
        message: str,
        *,
        locked: bool | None = None,
        searching: bool = False,
    ) -> None:
        """Statuszeile: GELOCKED / SUCHE… / AUS."""
        msg = (message or "").strip()
        if locked is True:
            self.passenger_led.set_kind("on")
            self.passenger_status.setText("Passagier-Sicht: GELOCKED")
        elif searching or "SUCHE" in msg.upper():
            self.passenger_led.set_kind("unknown")
            self.passenger_status.setText("Passagier-Sicht: SUCHE…")
        elif locked is False:
            self.passenger_led.set_kind("off")
            self.passenger_status.setText("Passagier-Sicht: OFFEN")
        else:
            self.passenger_led.set_kind("off")
            self.passenger_status.setText("Passagier-Sicht: —")
        self.passenger_hint.setText(msg or "—")

    def update_clock(self) -> None:
        local = datetime.now().astimezone()
        utc = datetime.now(timezone.utc)
        self.clock.setText(
            f"{local.strftime('%H:%M:%S')} L  |  {utc.strftime('%H:%M:%S')} Z"
        )
