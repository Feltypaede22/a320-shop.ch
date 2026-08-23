"""Flaps Kalibrierung (ACP Hall) — UP=0, FULL=4 → Fenix L:S_FC_FLAPS."""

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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.services.flaps_cal import (
    FENIX_LVAR,
    cal_is_valid,
    cal_summary,
    flaps_position_label,
    load_cal,
    map_raw_to_sim,
    save_cal,
)


class FlapsCalTab(QWidget):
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
        root.setContentsMargins(12, 12, 12, 12)

        head = QLabel("Flaps — Endpunkt-Kalibrierung (ACP Hall)")
        head.setStyleSheet("font-size: 15px; font-weight: 700; color: #e8e8e8;")
        root.addWidget(head)

        hint = QLabel(
            f"Fenix HubHop: {FENIX_LVAR} (0=UP, 1, 2, 3, 4=FULL)\n"
            "Hall ohne Anschlag — Endpunkte manuell setzen:\n"
            "1. Flaps auf UP → „UP speichern“\n"
            "2. Flaps auf FULL → „FULL speichern“\n"
            "3. „Kalibrierung aktivieren“"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9aa0a6; font-size: 12px;")
        root.addWidget(hint)

        live = QGroupBox("Live (Bridge → CPT ACP Flaps)")
        live_form = QFormLayout(live)
        self._lbl_raw = QLabel("—")
        self._lbl_mapped = QLabel("—")
        self._lbl_pos = QLabel("—")
        self._bar = QProgressBar()
        self._bar.setRange(0, 400)
        self._bar.setValue(0)
        self._bar.setFormat("%v / 400")
        for lab in (self._lbl_raw, self._lbl_mapped, self._lbl_pos):
            lab.setStyleSheet("font-family: Consolas, monospace; color: #c8d0d8;")
        live_form.addRow("ADC raw:", self._lbl_raw)
        live_form.addRow("Sim-Wert (0–4):", self._lbl_mapped)
        live_form.addRow("Detent:", self._lbl_pos)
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
        self._btn_up = QPushButton("UP speichern (0)")
        self._btn_full = QPushButton("FULL speichern (4)")
        self._btn_save = QPushButton("Kalibrierung aktivieren")
        self._btn_invert = QPushButton("Richtung tauschen")
        btn_row.addWidget(self._btn_up)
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

        self._btn_up.clicked.connect(self._capture_up)
        self._btn_full.clicked.connect(self._capture_full)
        self._btn_save.clicked.connect(self._activate_cal)
        self._btn_invert.clicked.connect(self._toggle_invert)

    def on_tab_shown(self) -> None:
        self._cal = load_cal(self._base)
        self._refresh_cal_label()
        self._poll.start()

    def on_tab_hidden(self) -> None:
        self._poll.stop()

    def shutdown(self) -> None:
        self._poll.stop()

    def _log_line(self, msg: str) -> None:
        self._log.append(msg)

    def _poll_raw(self) -> None:
        raw = None
        if self._hub is not None:
            raw = self._hub.flaps_live_raw()
        if raw is None:
            self._lbl_raw.setText("— (ACP nicht aktiv / Bridge offline)")
            self._lbl_mapped.setText("—")
            self._lbl_pos.setText("—")
            self._bar.setValue(0)
            return
        self._last_raw = int(raw)
        self._lbl_raw.setText(str(self._last_raw))
        mapped = None
        if self._hub is not None:
            mapped, _ = self._hub.flaps_live_mapped()
        if mapped is None:
            mapped = map_raw_to_sim(self._last_raw, self._cal)
        if mapped is not None:
            self._lbl_mapped.setText(f"{mapped:.0f}")
            self._bar.setValue(int(round(mapped * 100)))
            self._lbl_pos.setText(flaps_position_label(mapped))
        else:
            self._lbl_mapped.setText(
                "(Kalibrierung fehlt — UP + FULL speichern)"
                if not cal_is_valid(self._cal)
                else "(Kalibrierung fehlt)"
            )
            self._bar.setValue(0)

    def _capture_up(self) -> None:
        if self._last_raw is None:
            self._log_line("[ERR] Kein raw-Wert — CPT ACP verbunden?")
            return
        self._cal["raw_up"] = self._last_raw
        self._cal["sim_up"] = 0
        self._log_line(f"[OK] UP gespeichert: raw={self._last_raw} → Sim 0")
        self._refresh_cal_label()

    def _capture_full(self) -> None:
        if self._last_raw is None:
            self._log_line("[ERR] Kein raw-Wert — CPT ACP verbunden?")
            return
        self._cal["raw_full"] = self._last_raw
        self._cal["sim_full"] = 4
        self._log_line(f"[OK] FULL gespeichert: raw={self._last_raw} → Sim 4")
        self._refresh_cal_label()

    def _toggle_invert(self) -> None:
        self._cal["invert"] = not bool(self._cal.get("invert"))
        state = "AN" if self._cal["invert"] else "AUS"
        self._log_line(f"[INFO] Richtung invertiert: {state}")
        self._refresh_cal_label()

    def _activate_cal(self) -> None:
        if not cal_is_valid(self._cal):
            self._log_line("[ERR] Beide Endpunkte nötig (UP + FULL, min. 40 ADC Unterschied).")
            return
        try:
            path = save_cal(self._cal, self._base)
        except ValueError as exc:
            self._log_line(f"[ERR] {exc}")
            return
        if self._hub is not None:
            self._hub.reload_flaps_cal()
        self._log_line(f"[OK] Kalibrierung aktiv: {cal_summary(self._cal)}")
        self._log_line(f"[OK] Gespeichert: {path}")
        self._refresh_cal_label()

    def _refresh_cal_label(self) -> None:
        self._lbl_cal.setText(cal_summary(self._cal))
