"""Standalone PySide6 window for local EFB/PFD/ND."""

from __future__ import annotations

import math

try:
    from app.services.backend_simvar_client import BackendSimVarClient
    from app.services.local_avionics_hub import LocalAvionicsHub
    from app.services.settings_manager import SettingsManager
    from app.services.sim_backend.shared import (
        peek_shared_sim_backend,
        try_acquire_shared_sim_backend,
        try_upgrade_shared_backend_to_wasm,
    )
except ModuleNotFoundError:
    import sys
    from pathlib import Path

    _PROJECT_ROOT = Path(__file__).resolve().parents[2]
    if str(_PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(_PROJECT_ROOT))
    from app.services.backend_simvar_client import BackendSimVarClient
    from app.services.local_avionics_hub import LocalAvionicsHub
    from app.services.settings_manager import SettingsManager
    from app.services.sim_backend.shared import (
        peek_shared_sim_backend,
        try_acquire_shared_sim_backend,
        try_upgrade_shared_backend_to_wasm,
    )

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


def _sim_float(simvars: BackendSimVarClient, name: str, units: str = "Number") -> float:
    try:
        return float(simvars.get(name, units))
    except Exception:
        return 0.0


def _decode_text_lvar(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip().upper()
    try:
        n = int(round(float(raw)))
    except Exception:
        return ""
    if n <= 0:
        return ""
    chars: list[str] = []
    for shift in range(0, 32, 8):
        code = (n >> shift) & 0xFF
        if code == 0:
            break
        if 32 <= code <= 126:
            chars.append(chr(code))
    return "".join(chars).strip().upper()


def _first_lvar_value(names: tuple[str, ...], max_age: float = 10.0):
    try:
        from app.services.sim_backend.wasm_push import lvar_cache_get
    except Exception:
        return None
    for name in names:
        value = lvar_cache_get(name if name.startswith("L:") else f"L:{name}", max_age=max_age)
        if value is not None:
            return value
    return None


class PfdWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.pitch = 0.0
        self.roll = 0.0
        self.heading = 0.0
        self.ias = 0.0
        self.alt = 0.0
        self.vs = 0.0
        self.on_ground = True

    def update_data(self, *, pitch: float, roll: float, heading: float, ias: float, alt: float, vs: float, on_ground: bool) -> None:
        self.pitch = pitch
        self.roll = roll
        self.heading = heading
        self.ias = ias
        self.alt = alt
        self.vs = vs
        self.on_ground = on_ground
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#0b1018"))

        w = self.width()
        h = self.height()
        cx = w / 2.0
        cy = h / 2.0

        att_rect = QRectF(w * 0.14, h * 0.10, w * 0.72, h * 0.80)
        painter.save()
        painter.setClipRect(att_rect)
        painter.translate(cx, cy)
        painter.rotate(-self.roll)
        y_shift = self.pitch * 4.0
        painter.fillRect(QRectF(-w, -h * 2 + y_shift, w * 2, h * 2), QColor("#3f7fca"))
        painter.fillRect(QRectF(-w, y_shift, w * 2, h * 2), QColor("#8b5a2b"))
        painter.setPen(QPen(QColor("#ffffff"), 2))
        painter.drawLine(QPointF(-w, y_shift), QPointF(w, y_shift))
        for deg in (-20, -10, 10, 20):
            dy = y_shift - deg * 4.0
            painter.drawLine(QPointF(-35, dy), QPointF(35, dy))
        painter.restore()

        painter.setPen(QPen(QColor("#d5e9ff"), 2))
        painter.drawRect(att_rect)
        painter.drawLine(int(cx - 36), int(cy), int(cx - 8), int(cy))
        painter.drawLine(int(cx + 8), int(cy), int(cx + 36), int(cy))
        painter.drawLine(int(cx), int(cy - 8), int(cx), int(cy + 8))

        painter.setPen(QColor("#65f6ff"))
        painter.setFont(QFont("Consolas", 12, QFont.Weight.Bold))
        painter.drawText(16, 30, f"IAS {self.ias:>5.0f}")
        painter.drawText(w - 150, 30, f"ALT {self.alt:>6.0f}")
        painter.drawText(16, h - 20, f"HDG {self.heading:>6.1f}")
        painter.drawText(w - 140, h - 20, f"VS {self.vs:>6.0f}")
        if self.on_ground:
            painter.setPen(QColor("#e8b04e"))
            painter.drawText(int(cx - 40), 26, "ON GND")


class NdWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.heading = 0.0
        self.track = 0.0
        self.gs = 0.0
        self.wind_dir = 0.0
        self.wind_spd = 0.0
        self.runway = ""

    def update_data(self, *, heading: float, track: float, gs: float, wind_dir: float, wind_spd: float, runway: str) -> None:
        self.heading = heading
        self.track = track
        self.gs = gs
        self.wind_dir = wind_dir
        self.wind_spd = wind_spd
        self.runway = runway
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#071018"))

        w = self.width()
        h = self.height()
        cx = w / 2.0
        cy = h / 2.0
        radius = min(w, h) * 0.36

        painter.setPen(QPen(QColor("#24435c"), 1))
        for frac in (0.35, 0.65, 1.0):
            r = radius * frac
            painter.drawEllipse(QPointF(cx, cy), r, r)

        painter.save()
        painter.translate(cx, cy)
        painter.rotate(-self.heading)
        for deg in range(0, 360, 10):
            length = 12 if deg % 30 == 0 else 6
            painter.setPen(QPen(QColor("#8cc3ef"), 2 if deg % 30 == 0 else 1))
            painter.drawLine(QPointF(0, -radius), QPointF(0, -radius + length))
            if deg % 30 == 0:
                label = str((deg // 10) % 36) if deg not in (0, 90, 180, 270) else {0: "N", 90: "E", 180: "S", 270: "W"}[deg]
                painter.setPen(QColor("#bde6ff"))
                painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
                painter.drawText(QRectF(-14, -radius + 16, 28, 20), Qt.AlignmentFlag.AlignCenter, label)
            painter.rotate(10)
        painter.restore()

        track_rel = (self.track - self.heading) * math.pi / 180.0
        tx = cx + math.sin(track_rel) * (radius - 22)
        ty = cy - math.cos(track_rel) * (radius - 22)
        painter.setPen(QPen(QColor("#68ff9a"), 2))
        painter.drawLine(QPointF(cx, cy), QPointF(tx, ty))
        painter.setBrush(QColor("#68ff9a"))
        painter.drawEllipse(QPointF(tx, ty), 4, 4)

        painter.setPen(QColor("#e4f7ff"))
        painter.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        painter.drawText(16, 28, f"HDG {self.heading:06.1f}")
        painter.drawText(w - 150, 28, f"TRK {self.track:06.1f}")
        painter.drawText(16, h - 18, f"GS {self.gs:03.0f} kt")
        painter.drawText(w - 180, h - 18, f"WIND {self.wind_dir:03.0f}/{self.wind_spd:02.0f}")
        painter.setPen(QColor("#ffcf5f"))
        painter.drawText(int(cx - 72), 28, f"RWY {self.runway or '--'}")


class EfbWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pages = QStackedWidget(self)
        self._menu_buttons: list[QPushButton] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(8)

        top = QFrame(self)
        top.setStyleSheet("QFrame{background:#101d2b;border:1px solid #29445a;border-radius:6px;}")
        top_l = QHBoxLayout(top)
        top_l.setContentsMargins(12, 8, 12, 8)
        self._title = QLabel("FENIX TABLET - LOCAL")
        self._title.setStyleSheet("QLabel{color:#e8f4ff;font-size:16px;font-weight:700;}")
        self._live_line = QLabel("AIRPORT -- | GATE -- | RWY --")
        self._live_line.setStyleSheet("QLabel{color:#9ec5e3;font-size:13px;}")
        top_l.addWidget(self._title)
        top_l.addStretch()
        top_l.addWidget(self._live_line)
        outer.addWidget(top)

        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        side = QFrame(self)
        side.setFixedWidth(240)
        side.setStyleSheet("QFrame{background:#0d1a27;border:1px solid #27435a;border-radius:6px;}")
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 8, 8, 8)
        side_layout.setSpacing(6)

        menu_items = (
            "MY FLIGHT",
            "GROUND SERVICE",
            "MASS & BALANCE",
            "DEPARTURE PERF",
            "ARRIVAL PERF",
            "PILOT BRIEF",
            "SETTINGS",
        )
        for idx, label in enumerate(menu_items):
            button = QPushButton(label, side)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, i=idx: self._set_page(i))
            button.setStyleSheet(
                "QPushButton{background:#132638;color:#c7def2;padding:10px;text-align:left;border:1px solid #2b4b64;}"
                "QPushButton:checked{background:#1e3a53;color:#f2f9ff;}"
            )
            side_layout.addWidget(button)
            self._menu_buttons.append(button)
        side_layout.addStretch()

        my_flight = QWidget(self._pages)
        my_grid = QGridLayout(my_flight)
        my_grid.setSpacing(10)
        self._cards: dict[str, QLabel] = {}
        for idx, (title, key) in enumerate(
            (
                ("AIRPORT", "airport"),
                ("GATE", "gate"),
                ("RUNWAY", "runway"),
                ("GROSS WEIGHT", "gw"),
                ("ZFW", "zfw"),
                ("FUEL", "fuel"),
            )
        ):
            frame = QFrame(my_flight)
            frame.setStyleSheet("QFrame{background:#0f1d2b;border:1px solid #27435a;border-radius:6px;}")
            v = QVBoxLayout(frame)
            t = QLabel(title, frame)
            t.setStyleSheet("QLabel{color:#86b8dc;font-size:12px;}")
            val = QLabel("--", frame)
            val.setStyleSheet("QLabel{color:#f3f9ff;font-size:24px;font-weight:600;}")
            v.addWidget(t)
            v.addWidget(val)
            r, c = divmod(idx, 3)
            my_grid.addWidget(frame, r, c)
            self._cards[key] = val
        self._pages.addWidget(my_flight)

        ground = QWidget(self._pages)
        gv = QVBoxLayout(ground)
        gv.addWidget(self._section_title("GROUND SERVICE"))
        self._ground_status = QLabel("GPU: OFF | BOARDING: OFF | CARGO: CLOSED | DOORS: CLOSED")
        self._ground_status.setStyleSheet("QLabel{color:#d1e8fb;font-size:14px;}")
        gv.addWidget(self._ground_status)
        gbtn = QGridLayout()
        self._ground_buttons: dict[str, QPushButton] = {}
        for idx, name in enumerate(("GPU", "BOARDING", "CARGO", "DOORS")):
            b = QPushButton(name)
            b.setCheckable(True)
            b.toggled.connect(self._update_ground_status)
            b.setStyleSheet(
                "QPushButton{background:#173149;color:#cde6fb;padding:8px;border:1px solid #2f5775;}"
                "QPushButton:checked{background:#2e6a42;color:#f5fff7;border:1px solid #4ea56d;}"
            )
            r, c = divmod(idx, 2)
            gbtn.addWidget(b, r, c)
            self._ground_buttons[name] = b
        gv.addLayout(gbtn)
        gv.addStretch()
        self._pages.addWidget(ground)

        mass = QWidget(self._pages)
        mv = QVBoxLayout(mass)
        mv.addWidget(self._section_title("MASS & BALANCE"))
        self._mass_line = QLabel("GW -- kg | ZFW -- kg | Fuel -- kg")
        self._mass_line.setStyleSheet("QLabel{color:#d8ecff;font-size:14px;}")
        mv.addWidget(self._mass_line)
        self._fuel_bar = QProgressBar()
        self._fuel_bar.setRange(0, 100)
        self._fuel_bar.setFormat("Fuel %p%")
        self._payload_bar = QProgressBar()
        self._payload_bar.setRange(0, 100)
        self._payload_bar.setFormat("Payload %p%")
        for bar in (self._fuel_bar, self._payload_bar):
            bar.setStyleSheet(
                "QProgressBar{background:#0f1d2b;border:1px solid #27435a;color:#e9f5ff;text-align:center;}"
                "QProgressBar::chunk{background:#2f8dd8;}"
            )
            mv.addWidget(bar)
        mv.addStretch()
        self._pages.addWidget(mass)

        dep = QWidget(self._pages)
        dv = QVBoxLayout(dep)
        dv.addWidget(self._section_title("DEPARTURE PERF"))
        self._dep_values = QLabel("V1 -- | VR -- | V2 --")
        self._dep_values.setStyleSheet("QLabel{color:#e8f7ff;font-size:24px;font-weight:700;}")
        dv.addWidget(self._dep_values)
        self._dep_note = QLabel("Quick values basierend auf aktuellem Gewicht.")
        self._dep_note.setStyleSheet("QLabel{color:#93bedc;font-size:13px;}")
        dv.addWidget(self._dep_note)
        dv.addStretch()
        self._pages.addWidget(dep)

        arr = QWidget(self._pages)
        av = QVBoxLayout(arr)
        av.addWidget(self._section_title("ARRIVAL PERF"))
        self._arr_values = QLabel("VAPP -- | CONF FULL")
        self._arr_values.setStyleSheet("QLabel{color:#e8f7ff;font-size:24px;font-weight:700;}")
        av.addWidget(self._arr_values)
        self._arr_note = QLabel("Landing quick values basierend auf aktuellem Gewicht.")
        self._arr_note.setStyleSheet("QLabel{color:#93bedc;font-size:13px;}")
        av.addWidget(self._arr_note)
        av.addStretch()
        self._pages.addWidget(arr)

        brief = QWidget(self._pages)
        bv = QVBoxLayout(brief)
        bv.addWidget(self._section_title("PILOT BRIEF"))
        self._checklist = QListWidget()
        self._checklist.addItems(
            [
                "Preflight setup completed",
                "Fuel and payload verified",
                "Departure runway confirmed",
                "Briefing complete",
                "Before start checklist",
            ]
        )
        self._checklist.setStyleSheet(
            "QListWidget{background:#0f1d2b;border:1px solid #27435a;color:#dcedff;font-size:14px;}"
        )
        bv.addWidget(self._checklist)
        self._pages.addWidget(brief)

        settings = QWidget(self._pages)
        sv = QVBoxLayout(settings)
        sv.addWidget(self._section_title("SETTINGS"))
        self._settings_info = QLabel(
            "Display: Dark\nBrightness: Auto\nData source: Local WASM/SimVars\nMode: Offline only"
        )
        self._settings_info.setStyleSheet("QLabel{color:#cfe6fb;font-size:14px;}")
        sv.addWidget(self._settings_info)
        sv.addStretch()
        self._pages.addWidget(settings)

        layout.addWidget(side)
        layout.addWidget(self._pages, stretch=1)
        outer.addLayout(layout, stretch=1)
        self._set_page(0)

    def _section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("QLabel{color:#8ec3ea;font-size:18px;font-weight:700;}")
        return label

    def _set_page(self, idx: int) -> None:
        self._pages.setCurrentIndex(idx)
        for i, btn in enumerate(self._menu_buttons):
            btn.setChecked(i == idx)

    def _update_ground_status(self) -> None:
        gpu = "ON" if self._ground_buttons["GPU"].isChecked() else "OFF"
        boarding = "ON" if self._ground_buttons["BOARDING"].isChecked() else "OFF"
        cargo = "OPEN" if self._ground_buttons["CARGO"].isChecked() else "CLOSED"
        doors = "OPEN" if self._ground_buttons["DOORS"].isChecked() else "CLOSED"
        self._ground_status.setText(f"GPU: {gpu} | BOARDING: {boarding} | CARGO: {cargo} | DOORS: {doors}")

    def update_data(self, *, airport: str, gate: str, runway: str, gw: float, zfw: float, fuel: float) -> None:
        self._cards["airport"].setText(airport or "--")
        self._cards["gate"].setText(gate or "--")
        self._cards["runway"].setText(runway or "--")
        self._cards["gw"].setText(f"{gw:.0f}")
        self._cards["zfw"].setText(f"{zfw:.0f}")
        self._cards["fuel"].setText(f"{fuel:.0f}")
        self._live_line.setText(f"AIRPORT {airport or '--'} | GATE {gate or '--'} | RWY {runway or '--'}")

        fuel_pct = int(max(0.0, min(100.0, (fuel / 12000.0) * 100.0)))
        payload = max(0.0, gw - fuel)
        payload_pct = int(max(0.0, min(100.0, (payload / 65000.0) * 100.0)))
        self._fuel_bar.setValue(fuel_pct)
        self._payload_bar.setValue(payload_pct)
        self._mass_line.setText(f"GW {gw:.0f} kg | ZFW {zfw:.0f} kg | Fuel {fuel:.0f} kg")

        v1 = int(128 + min(22.0, gw / 4200.0))
        vr = v1 + 3
        v2 = v1 + 8
        self._dep_values.setText(f"V1 {v1} | VR {vr} | V2 {v2}")

        vapp = int(124 + min(26.0, zfw / 4600.0))
        self._arr_values.setText(f"VAPP {vapp} | CONF FULL")


class LocalAvionicsWindow(QMainWindow):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Local Avionics - EFB / PFD / ND")
        self.resize(1120, 760)
        self.setStyleSheet(
            "QMainWindow{background:#060b12;color:#d9ecff;} "
            "QLabel{color:#d9ecff;font-size:14px;} "
            "QTabWidget::pane{border:1px solid #193247;background:#0a1420;} "
            "QTabBar::tab{background:#112131;color:#9fc2dd;padding:8px 16px;border:1px solid #1f3b52;} "
            "QTabBar::tab:selected{background:#18334a;color:#e8f4ff;}"
        )

        self._settings = SettingsManager()
        self._hub = LocalAvionicsHub()

        root = QWidget(self)
        layout = QVBoxLayout(root)
        self._status = QLabel("Warte auf MSFS/WASM ...")
        layout.addWidget(self._status)
        self._tabs = QTabWidget(root)
        layout.addWidget(self._tabs, stretch=1)
        self.setCentralWidget(root)

        self._efb_widget = EfbWidget(self._tabs)
        self._tabs.addTab(self._efb_widget, "EFB")

        self._pfd_widget = PfdWidget(self._tabs)
        self._tabs.addTab(self._pfd_widget, "PFD")

        self._nd_widget = NdWidget(self._tabs)
        self._tabs.addTab(self._nd_widget, "ND")

        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    def _resolve_backend(self):
        try:
            try_upgrade_shared_backend_to_wasm(self._settings)
        except Exception:
            pass
        return peek_shared_sim_backend() or try_acquire_shared_sim_backend(self._settings)

    @staticmethod
    def _runway_from_atc(simvars: BackendSimVarClient) -> str:
        num = _sim_float(simvars, "ATC RUNWAY NUMBER", "Number")
        if num <= 0:
            return ""
        suffix_map = {1: "L", 2: "R", 3: "C", 0: ""}
        des = int(_sim_float(simvars, "ATC RUNWAY DESIGNATOR", "Enum"))
        return f"{int(round(num)):02d}{suffix_map.get(des, '')}"

    @staticmethod
    def _airport_from_lvars() -> str:
        raw = _first_lvar_value(
            (
                "L:FSDT_GSX_AIRPORT",
                "L:FSDT_GSX_CURRENTAIRPORT",
                "L:S_AIRPORT_IDENT",
                "L:AIRPORT_IDENT",
            ),
            max_age=15.0,
        )
        return _decode_text_lvar(raw)

    @staticmethod
    def _gate_from_lvars() -> str:
        name_raw = _first_lvar_value(
            (
                "L:FSDT_GSX_SetGate_Name",
                "L:FSDT_GSX_PARKING_NAME",
                "L:FSDT_GSX_GATE_NAME",
            ),
            max_age=15.0,
        )
        num_raw = _first_lvar_value(
            (
                "L:FSDT_GSX_SetGate_Number",
                "L:FSDT_GSX_PARKING_NUMBER",
                "L:FSDT_GSX_GATE_NUMBER",
            ),
            max_age=15.0,
        )
        name = _decode_text_lvar(name_raw)
        gate_num = ""
        try:
            if num_raw is not None and float(num_raw) > 0:
                gate_num = str(int(round(float(num_raw))))
        except Exception:
            gate_num = ""
        if name and gate_num and gate_num not in name:
            return f"{name} {gate_num}".strip()
        if name:
            return name
        if gate_num:
            return f"Gate {gate_num}"
        return ""

    def _refresh(self) -> None:
        backend = self._resolve_backend()
        if backend is None:
            self._status.setText("Warte auf MSFS/WASM ...")
            return
        self._status.setText("Verbunden")

        simvars = BackendSimVarClient(backend)
        runway = self._runway_from_atc(simvars)
        airport = self._airport_from_lvars()
        gate = self._gate_from_lvars()

        gw_kg = _sim_float(simvars, "TOTAL WEIGHT", "Pounds") * 0.45359237
        fuel_kg = _sim_float(simvars, "FUEL TOTAL QUANTITY WEIGHT", "Pounds") * 0.45359237
        zfw_kg = max(0.0, gw_kg - fuel_kg)
        efb = self._hub.build_efb_state(
            airport=airport,
            gate=gate,
            runway=runway,
            gross_weight_kg=gw_kg,
            zfw_kg=zfw_kg,
            fuel_kg=fuel_kg,
        )
        pfd = self._hub.build_pfd_state(simvars)
        nd = self._hub.build_nd_state(simvars, selected_runway=runway)

        pitch = _sim_float(simvars, "PLANE PITCH DEGREES", "Degrees")
        bank = _sim_float(simvars, "PLANE BANK DEGREES", "Degrees")

        self._efb_widget.update_data(
            airport=efb.airport,
            gate=efb.gate,
            runway=efb.runway,
            gw=efb.gross_weight_kg,
            zfw=efb.zfw_kg,
            fuel=efb.fuel_kg,
        )

        self._pfd_widget.update_data(
            pitch=pitch,
            roll=bank,
            heading=pfd.heading_deg,
            ias=pfd.ias_kts,
            alt=pfd.altitude_ft,
            vs=pfd.vs_fpm,
            on_ground=pfd.on_ground,
        )
        self._nd_widget.update_data(
            heading=nd.heading_deg,
            track=nd.track_deg,
            gs=nd.gs_kts,
            wind_dir=nd.wind_dir_deg,
            wind_spd=nd.wind_spd_kts,
            runway=nd.selected_runway or runway,
        )


def run_local_avionics_window() -> int:
    app = QApplication.instance() or QApplication([])
    win = LocalAvionicsWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run_local_avionics_window())
