"""Speed Brake + Flaps Kalibrierung — Unter-Reiter im Panel Hub."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.services.speed_brake_cal import (
    FENIX_LVAR,
    cal_is_valid,
    cal_summary,
    load_cal,
    map_raw_to_sim,
    save_cal,
)
from panel_hub.flaps_cal_tab import FlapsCalTab


class SpeedBrakeCalTab(QWidget):
    def __init__(self, hub=None, base_dir: str | Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self._hub = hub
        self._base = Path(base_dir or Path.cwd())
        self._cal = load_cal(self._base)
        self._last_raw: int | None = None

        self._poll = QTimer(self)
        self._poll.setInterval(250)
        self._poll.timeout.connect(self._poll_raw)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self._subtabs = QTabWidget()
        self._speed_page = QWidget()
        self._build_speed_page(self._speed_page)
        self._flaps_tab = FlapsCalTab(hub=hub, base_dir=self._base, parent=self._subtabs)
        self._subtabs.addTab(self._speed_page, "Speed Brake")
        self._subtabs.addTab(self._flaps_tab, "Flaps Kal.")
        self._subtabs.currentChanged.connect(self._on_subtab_changed)
        root.addWidget(self._subtabs)

    def _build_speed_page(self, page: QWidget) -> None:
        root = QVBoxLayout(page)
        root.setContentsMargins(12, 12, 12, 12)

        head = QLabel("Speed Brake — Endpunkt-Kalibrierung")
        head.setStyleSheet("font-size: 15px; font-weight: 700; color: #e8e8e8;")
        root.addWidget(head)

        hint = QLabel(
            f"Fenix HubHop: {FENIX_LVAR} (0=RETRACT, 1=ARM, 2=50%, 3=FULL)\n"
            "Dein Hall-Sensor: RETRACT = hoher raw (~850–1020), FULL = niedriger raw (~10–150)\n"
            "1. Hebel zurück (RETRACT) → „RETRACT speichern“\n"
            "2. Hebel ausgefahren (FULL) → „FULL speichern“\n"
            "3. „Kalibrierung aktivieren“ (min. 120 ADC Abstand zwischen beiden)"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9aa0a6; font-size: 12px;")
        root.addWidget(hint)

        live = QGroupBox("Live (Bridge → Speed Brake)")
        live_form = QFormLayout(live)
        self._lbl_raw = QLabel("—")
        self._lbl_mapped = QLabel("—")
        self._lbl_pos = QLabel("—")
        self._bar = QProgressBar()
        self._bar.setRange(0, 300)
        self._bar.setValue(0)
        self._bar.setFormat("%v / 300")
        for lab in (self._lbl_raw, self._lbl_mapped, self._lbl_pos):
            lab.setStyleSheet("font-family: Consolas, monospace; color: #c8d0d8;")
        live_form.addRow("ADC raw:", self._lbl_raw)
        live_form.addRow("Sim-Wert (0–3):", self._lbl_mapped)
        live_form.addRow("Position:", self._lbl_pos)
        live_form.addRow("Skala:", self._bar)
        root.addWidget(live)

        cal_box = QGroupBox("Gespeicherte Endpunkte")
        cal_form = QFormLayout(cal_box)
        self._lbl_cal = QLabel(cal_summary(self._cal))
        self._lbl_cal.setWordWrap(True)
        self._lbl_cal.setStyleSheet("font-family: Consolas, monospace; color: #c8d0d8;")
        cal_form.addRow("Kalibrierung:", self._lbl_cal)
        root.addWidget(cal_box)

        btn_row = QHBoxLayout()
        self._btn_retract = QPushButton("RETRACT speichern (0)")
        self._btn_full = QPushButton("FULL speichern (3)")
        self._btn_save = QPushButton("Kalibrierung aktivieren")
        self._btn_invert = QPushButton("Richtung tauschen")
        btn_row.addWidget(self._btn_retract)
        btn_row.addWidget(self._btn_full)
        btn_row.addWidget(self._btn_invert)
        btn_row.addWidget(self._btn_save)
        root.addLayout(btn_row)

        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setStyleSheet(
            "background: #0d0d0d; color: #c8d0d8; font-family: Consolas, monospace; font-size: 11px;"
        )
        root.addWidget(self._log, 1)

        self._btn_retract.clicked.connect(self._capture_retract)
        self._btn_full.clicked.connect(self._capture_full)
        self._btn_save.clicked.connect(self._activate_cal)
        self._btn_invert.clicked.connect(self._toggle_invert)

    def _on_subtab_changed(self, index: int) -> None:
        if index == 0:
            self._cal = load_cal(self._base)
            self._refresh_cal_label()
            self._poll.start()
            self._flaps_tab.on_tab_hidden()
        elif index == 1:
            self._poll.stop()
            self._flaps_tab.on_tab_shown()
        else:
            self._poll.stop()
            self._flaps_tab.on_tab_hidden()

    def on_tab_shown(self) -> None:
        self._on_subtab_changed(self._subtabs.currentIndex())

    def on_tab_hidden(self) -> None:
        self._poll.stop()
        self._flaps_tab.on_tab_hidden()

    def shutdown(self) -> None:
        self._poll.stop()
        self._flaps_tab.shutdown()

    def _log_line(self, msg: str) -> None:
        self._log.append(msg)

    def _poll_raw(self) -> None:
        raw = None
        connected = False
        if self._hub is not None:
            connected = self._hub.speed_brake_connected()
            raw = self._hub.speed_brake_live_raw()
        if raw is None:
            if not connected:
                if self._hub is not None and not self._hub.is_bridge_running():
                    msg = "— (Bridge offline — Panel Hub neu starten?)"
                else:
                    msg = "— (Speed Brake nicht verbunden — COM40 / Pedestal prüfen)"
            else:
                msg = "— (verbunden — Hebel leicht bewegen für ADC-Wert)"
            self._lbl_raw.setText(msg)
            self._lbl_mapped.setText("—")
            self._lbl_pos.setText("—")
            self._bar.setValue(0)
            return
        self._last_raw = int(raw)
        self._lbl_raw.setText(str(self._last_raw))
        mapped = None
        src = ""
        if self._hub is not None:
            mapped, src = self._hub.speed_brake_live_mapped()
        if mapped is None:
            mapped = map_raw_to_sim(self._last_raw, self._cal)
            src = "file" if cal_is_valid(self._cal) else ""
        if mapped is not None:
            self._lbl_mapped.setText(f"{mapped:.3f}" + (f" ({src})" if src else ""))
            self._bar.setValue(int(round(mapped * 100)))
            if mapped <= 0.05:
                self._lbl_pos.setText("RETRACT")
            elif mapped >= 2.95:
                self._lbl_pos.setText("FULL")
            else:
                self._lbl_pos.setText("ZWISCHEN")
        else:
            self._lbl_mapped.setText(
                "(Kalibrierung läuft — Hebel zurück halten, dann einmal FULL ausfahren)"
                if not cal_is_valid(self._cal)
                else "(Kalibrierung fehlt)"
            )
            pct = 0
            if cal_is_valid(self._cal):
                pct = 0
            self._bar.setValue(pct)

    def _capture_retract(self) -> None:
        if self._last_raw is None:
            self._log_line("[ERR] Kein raw-Wert — Speed Brake verbunden?")
            return
        self._cal["raw_retract"] = self._last_raw
        self._cal["sim_retract"] = 0
        self._log_line(f"[OK] RETRACT gespeichert: raw={self._last_raw} → Sim 0")
        self._refresh_cal_label()

    def _capture_full(self) -> None:
        if self._last_raw is None:
            self._log_line("[ERR] Kein raw-Wert — Speed Brake verbunden?")
            return
        self._cal["raw_full"] = self._last_raw
        self._cal["sim_full"] = 3
        self._log_line(f"[OK] FULL gespeichert: raw={self._last_raw} → Sim 3")
        self._refresh_cal_label()

    def _toggle_invert(self) -> None:
        self._cal["invert"] = not bool(self._cal.get("invert"))
        state = "AN" if self._cal["invert"] else "AUS"
        self._log_line(f"[INFO] Richtung invertiert: {state}")
        self._refresh_cal_label()

    def _activate_cal(self) -> None:
        if not cal_is_valid(self._cal):
            self._log_line("[ERR] Beide Endpunkte nötig (RETRACT + FULL, min. 120 ADC Unterschied).")
            return
        try:
            path = save_cal(self._cal, self._base)
        except ValueError as exc:
            self._log_line(f"[ERR] {exc}")
            return
        if self._hub is not None:
            self._hub.reload_speed_brake_cal()
        self._log_line(f"[OK] Kalibrierung aktiv: {cal_summary(self._cal)}")
        self._log_line(f"[OK] Gespeichert: {path}")
        self._refresh_cal_label()

    def _refresh_cal_label(self) -> None:
        self._lbl_cal.setText(cal_summary(self._cal))
