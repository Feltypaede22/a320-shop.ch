"""Tab 5: FUNK – VATSIM Live, COM1 Active/STBY, Grün=exakt / Rot=nah.

800×400 Touch: große Frequenzen, große Tasten, eine ATC-Liste (kein Mini-UI).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import config
from gui.widgets.status import LedIndicator
from modules.freq_match import (
    MatchKind,
    best_match_kind,
    freq_match_kind,
    normalize_freq,
)
from modules.simbrief import SimBriefOfp
from modules.vatsim import UNICOM, VatsimController, VatsimRouteAtc, VatsimSnapshot


class RadioTab(QWidget):
    squawk_set = Signal(str)
    vatsim_refresh_clicked = Signal()
    note_append = Signal(str)
    # freq, target ("active"|"stby")
    einfunk_clicked = Signal(str, str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self._compact = bool(compact)
        self.setObjectName("RadioTab")
        self._dep_icao = "----"
        self._arr_icao = "----"
        self._com_active: str | None = None
        self._com_stby: str | None = None
        self._ofp_freqs: list[str] = []
        self._live_freqs: list[str] = []
        self._tune_target = "active"  # active | stby
        self._panel_kind_act: MatchKind = "none"
        self._panel_kind_stby: MatchKind = "none"
        self._blink_on = False
        self._blink = QTimer(self)
        self._blink.setInterval(450)
        self._blink.timeout.connect(self._toggle_near_blink)
        self._ctrl_rows: list[tuple[VatsimController, QFrame, LedIndicator, QPushButton]] = []
        if self._compact:
            self._build_compact()
        else:
            self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 4)
        root.setSpacing(5)

        head = QHBoxLayout()
        title = QLabel("FUNK & NOTIZEN — VATSIM LIVE")
        title.setObjectName("Brand")
        self.btn_vatsim = QPushButton("REFRESH VATSIM ATC")
        self.btn_vatsim.setObjectName("BtnToggle")
        self.btn_vatsim.setMinimumHeight(32)
        self.btn_vatsim.clicked.connect(self.vatsim_refresh_clicked.emit)
        head.addWidget(title, 1)
        head.addWidget(self.btn_vatsim, 0)
        root.addLayout(head)

        com_row = QHBoxLayout()
        com_row.setSpacing(6)
        self._act_frame, self.com_active_value, self.com_active_hint = self._com_panel(
            "COM1 ACTIVE"
        )
        self._stby_frame, self.com_stby_value, self.com_stby_hint = self._com_panel(
            "COM1 STBY"
        )
        com_row.addWidget(self._act_frame, 1)
        com_row.addWidget(self._stby_frame, 1)
        root.addLayout(com_row)

        tgt = QHBoxLayout()
        tgt.setSpacing(6)
        tl = QLabel("Antippen setzt →")
        tl.setObjectName("StatusHint")
        self.btn_tgt_act = QPushButton("ACTIVE")
        self.btn_tgt_stby = QPushButton("STBY")
        for b in (self.btn_tgt_act, self.btn_tgt_stby):
            b.setObjectName("BtnToggle")
            b.setMinimumHeight(32)
            b.setCheckable(True)
        self.btn_tgt_act.setChecked(True)
        self.btn_tgt_act.clicked.connect(lambda: self._set_tune_target("active"))
        self.btn_tgt_stby.clicked.connect(lambda: self._set_tune_target("stby"))
        tgt.addWidget(tl, 0)
        tgt.addWidget(self.btn_tgt_act, 1)
        tgt.addWidget(self.btn_tgt_stby, 1)
        root.addLayout(tgt)

        status_row = QHBoxLayout()
        self.vatsim_led = LedIndicator(size=14)
        self.vatsim_status = QLabel("Warte auf SimBrief-Route / VATSIM…")
        self.vatsim_status.setObjectName("StatusHint")
        self.vatsim_status.setWordWrap(True)
        status_row.addWidget(self.vatsim_led)
        status_row.addWidget(self.vatsim_status, 1)
        root.addLayout(status_row)

        cols = QHBoxLayout()
        cols.setSpacing(6)
        self.dep_box = self._atc_column("DEPARTURE ATC")
        self.enr_box = self._atc_column("ENROUTE RADAR (CTR)")
        self.arr_box = self._atc_column("ARRIVAL ATC")
        cols.addWidget(self.dep_box, 1)
        cols.addWidget(self.enr_box, 1)
        cols.addWidget(self.arr_box, 1)
        root.addLayout(cols, 3)

        bottom = QHBoxLayout()
        sq = QFrame()
        sq.setObjectName("ControlPanel")
        sql = QVBoxLayout(sq)
        sql.setContentsMargins(6, 4, 6, 4)
        self.squawk_value = QLabel("STBY")
        self.squawk_value.setObjectName("StatusValue")
        sql.addWidget(self.squawk_value)
        brow = QHBoxLayout()
        for label, code in (
            ("VFR", getattr(config, "RADIO_SQUAWK_VFR", "7000")),
            ("IFR", getattr(config, "RADIO_SQUAWK_IFR", "2000")),
            ("STBY", "STBY"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("BtnToggle")
            btn.setMinimumHeight(30)
            btn.clicked.connect(lambda _=False, c=code: self._set_squawk(c))
            brow.addWidget(btn)
        sql.addLayout(brow)
        bottom.addWidget(sq, 1)

        notes = QFrame()
        notes.setObjectName("InfoCard")
        nl = QVBoxLayout(notes)
        nl.setContentsMargins(6, 4, 6, 4)
        nt = QLabel("NOTIZEN — Frequenz = Active/STBY (Umschalter oben)")
        nt.setObjectName("PanelTitle")
        nl.addWidget(nt)
        self.notes = QTextEdit()
        self.notes.setPlaceholderText("z. B. 118.100 (LSZH_TWR)")
        self.notes.setObjectName("NotesField")
        self.notes.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        nl.addWidget(self.notes, 1)
        bottom.addWidget(notes, 2)
        root.addLayout(bottom, 1)

        self._show_offline(self.dep_box, "DEPARTURE")
        self._show_offline(self.enr_box, "ENROUTE")
        self._show_offline(self.arr_box, "ARRIVAL")

    def _build_compact(self) -> None:
        """800×400 Touch: große COM-Displays, eine scrollbare ATC-Liste."""
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 2)
        root.setSpacing(3)

        head = QHBoxLayout()
        head.setSpacing(4)
        title = QLabel("FUNK")
        title.setObjectName("Brand")
        self.btn_vatsim = QPushButton("VATSIM")
        self.btn_vatsim.setObjectName("BtnToggle")
        self.btn_vatsim.setMinimumHeight(40)
        self.btn_vatsim.setMinimumWidth(100)
        self.btn_vatsim.clicked.connect(self.vatsim_refresh_clicked.emit)
        head.addWidget(title, 0)
        self.vatsim_led = LedIndicator(size=16)
        head.addWidget(self.vatsim_led, 0)
        self.vatsim_status = QLabel("VATSIM / SimBrief…")
        self.vatsim_status.setObjectName("StatusHint")
        self.vatsim_status.setWordWrap(False)
        head.addWidget(self.vatsim_status, 1)
        head.addWidget(self.btn_vatsim, 0)
        root.addLayout(head)

        com_row = QHBoxLayout()
        com_row.setSpacing(4)
        self._act_frame, self.com_active_value, self.com_active_hint = self._com_panel(
            "ACTIVE", compact=True
        )
        self._stby_frame, self.com_stby_value, self.com_stby_hint = self._com_panel(
            "STBY", compact=True
        )
        com_row.addWidget(self._act_frame, 1)
        com_row.addWidget(self._stby_frame, 1)
        root.addLayout(com_row)

        tgt = QHBoxLayout()
        tgt.setSpacing(4)
        self.btn_tgt_act = QPushButton("→ ACTIVE")
        self.btn_tgt_stby = QPushButton("→ STBY")
        for b in (self.btn_tgt_act, self.btn_tgt_stby):
            b.setObjectName("BtnToggle")
            b.setMinimumHeight(42)
            b.setCheckable(True)
        self.btn_tgt_act.setChecked(True)
        self.btn_tgt_act.clicked.connect(lambda: self._set_tune_target("active"))
        self.btn_tgt_stby.clicked.connect(lambda: self._set_tune_target("stby"))
        tgt.addWidget(self.btn_tgt_act, 1)
        tgt.addWidget(self.btn_tgt_stby, 1)
        for label, code in (
            ("VFR", getattr(config, "RADIO_SQUAWK_VFR", "7000")),
            ("IFR", getattr(config, "RADIO_SQUAWK_IFR", "2000")),
            ("STBY", "STBY"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("BtnToggle")
            btn.setMinimumHeight(42)
            btn.setMaximumWidth(72)
            btn.clicked.connect(lambda _=False, c=code: self._set_squawk(c))
            tgt.addWidget(btn, 0)
        root.addLayout(tgt)

        self.squawk_value = QLabel("STBY")
        self.squawk_value.hide()

        # Eine Liste: DEP / ENR / ARR untereinander — lesbar auf 800×400
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        self._compact_list = QVBoxLayout(host)
        self._compact_list.setContentsMargins(0, 0, 0, 0)
        self._compact_list.setSpacing(4)

        self.dep_box = self._atc_column("DEP", compact=True)
        self.enr_box = self._atc_column("ENR", compact=True)
        self.arr_box = self._atc_column("ARR", compact=True)
        self._compact_list.addWidget(self.dep_box)
        self._compact_list.addWidget(self.enr_box)
        self._compact_list.addWidget(self.arr_box)
        self._compact_list.addStretch(1)
        scroll.setWidget(host)
        root.addWidget(scroll, 1)

        # Notizen unsichtbar, aber vorhanden (EINFUNK schreibt weiter hinein)
        self.notes = QTextEdit()
        self.notes.hide()

        self._show_offline(self.dep_box, "DEP")
        self._show_offline(self.enr_box, "ENR")
        self._show_offline(self.arr_box, "ARR")
        self._set_tune_target("active")

    def _com_panel(
        self, title: str, *, compact: bool = False
    ) -> tuple[QFrame, QLabel, QLabel]:
        frame = QFrame()
        frame.setObjectName("Com1Panel")
        cl = QVBoxLayout(frame)
        if compact:
            cl.setContentsMargins(6, 4, 6, 4)
            cl.setSpacing(0)
        else:
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(2)
        lab = QLabel(title)
        lab.setObjectName("PanelTitle")
        lab.setAlignment(Qt.AlignCenter)
        val = QLabel("—.---")
        val.setObjectName("Com1Freq")
        val.setAlignment(Qt.AlignCenter)
        if compact:
            val.setMinimumHeight(44)
        hint = QLabel("—")
        hint.setObjectName("StatusHint")
        hint.setAlignment(Qt.AlignCenter)
        if compact:
            hint.setMaximumHeight(16)
        cl.addWidget(lab)
        cl.addWidget(val)
        cl.addWidget(hint)
        return frame, val, hint

    def _set_tune_target(self, target: str) -> None:
        self._tune_target = "stby" if target == "stby" else "active"
        self.btn_tgt_act.setChecked(self._tune_target == "active")
        self.btn_tgt_stby.setChecked(self._tune_target == "stby")
        self.btn_tgt_act.setObjectName(
            "BtnOn" if self._tune_target == "active" else "BtnToggle"
        )
        self.btn_tgt_stby.setObjectName(
            "BtnOn" if self._tune_target == "stby" else "BtnToggle"
        )
        self._polish(self.btn_tgt_act)
        self._polish(self.btn_tgt_stby)

    def _atc_column(self, title: str, *, compact: bool = False) -> QFrame:
        box = QFrame()
        box.setObjectName("ControlPanel")
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        vl = QVBoxLayout(box)
        vl.setContentsMargins(4, 3, 4, 3 if compact else 4)
        head = QHBoxLayout()
        lab = QLabel(title)
        lab.setObjectName("PanelTitle")
        lab.setWordWrap(True)
        led = LedIndicator(size=14 if compact else 12)
        led.set_kind("unknown")
        head.addWidget(lab, 1)
        head.addWidget(led)
        vl.addLayout(head)
        if compact:
            # Kein Nested-Scroll — Buttons direkt in der Spalte
            host = QWidget()
            lst = QVBoxLayout(host)
            lst.setContentsMargins(0, 0, 0, 0)
            lst.setSpacing(3)
            vl.addWidget(host)
            box._list_host = host  # type: ignore[attr-defined]
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            host = QWidget()
            lst = QVBoxLayout(host)
            lst.setContentsMargins(0, 0, 0, 0)
            lst.setSpacing(4)
            lst.addStretch(1)
            scroll.setWidget(host)
            vl.addWidget(scroll, 1)
        box._title_label = lab  # type: ignore[attr-defined]
        box._led = led  # type: ignore[attr-defined]
        box._list_layout = lst  # type: ignore[attr-defined]
        return box

    def prepare_route(self, ofp: SimBriefOfp) -> None:
        self._dep_icao = ofp.origin
        self._arr_icao = ofp.destination
        if self._compact:
            self.dep_box._title_label.setText(f"DEP {ofp.origin}")  # type: ignore[attr-defined]
            firs = ", ".join(ofp.fir_codes[:3]) if ofp.fir_codes else "—"
            self.enr_box._title_label.setText(f"ENR {firs}")  # type: ignore[attr-defined]
            self.arr_box._title_label.setText(f"ARR {ofp.destination}")  # type: ignore[attr-defined]
        else:
            self.dep_box._title_label.setText(f"DEPARTURE ATC ({ofp.origin})")  # type: ignore[attr-defined]
            firs = ", ".join(ofp.fir_codes[:4]) if ofp.fir_codes else "—"
            self.enr_box._title_label.setText(f"ENROUTE RADAR ({firs})")  # type: ignore[attr-defined]
            self.arr_box._title_label.setText(f"ARRIVAL ATC ({ofp.destination})")  # type: ignore[attr-defined]
        self.vatsim_status.setText("VATSIM wird geladen…")

    def set_ofp_frequencies(self, freqs: list[str]) -> None:
        self._ofp_freqs = list(freqs or [])
        self._recompute_match()

    def set_com1(self, freq: str | None) -> None:
        """Compat: nur Active setzen."""
        self.set_com_radios(active=freq, stby=None)

    def set_com_radios(
        self,
        *,
        active: str | None = None,
        stby: str | None = None,
    ) -> None:
        if active is not None:
            self._com_active = normalize_freq(active)
            self.com_active_value.setText(self._com_active or "—.---")
        if stby is not None:
            self._com_stby = normalize_freq(stby)
            self.com_stby_value.setText(self._com_stby or "—.---")
        self._recompute_match()

    def _match_targets(self) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for f in list(self._live_freqs) + list(self._ofp_freqs):
            n = normalize_freq(f)
            if n and n not in seen:
                seen.add(n)
                out.append(n)
        return out

    def _recompute_match(self) -> None:
        targets = self._match_targets()
        self._panel_kind_act = freq_match_kind(self._com_active, targets)
        self._panel_kind_stby = freq_match_kind(self._com_stby, targets)
        self._apply_panel_style(
            self._act_frame,
            self.com_active_value,
            self.com_active_hint,
            self._panel_kind_act,
            self._com_active,
            "ACTIVE",
        )
        self._apply_panel_style(
            self._stby_frame,
            self.com_stby_value,
            self.com_stby_hint,
            self._panel_kind_stby,
            self._com_stby,
            "STBY",
        )
        near_any = (
            self._panel_kind_act == "near" or self._panel_kind_stby == "near"
        )
        if near_any:
            if not self._blink.isActive():
                self._blink.start()
                self._blink_on = True
        else:
            self._blink.stop()
            self._blink_on = False
        self._refresh_row_leds()

    def _apply_panel_style(
        self,
        frame: QFrame,
        value: QLabel,
        hint: QLabel,
        kind: MatchKind,
        freq: str | None,
        role: str,
    ) -> None:
        if kind == "exact":
            frame.setObjectName("Com1PanelOk")
            value.setObjectName("Com1FreqOk")
            hint.setText("OK" if self._compact else f"{role} OK — RMP trifft ATC")
        elif kind == "near":
            frame.setObjectName("Com1PanelAlert")
            value.setObjectName(
                "Com1FreqBlinkOn" if self._blink_on else "Com1FreqBlinkOff"
            )
            hint.setText("NAHE" if self._compact else f"{role} NAHE — noch drehen")
        else:
            frame.setObjectName("Com1Panel")
            value.setObjectName("Com1Freq")
            if self._compact:
                hint.setText(freq or "—")
            else:
                hint.setText(f"{role}: {freq or '—'}")
        self._polish(frame)
        self._polish(value)

    def _toggle_near_blink(self) -> None:
        if self._panel_kind_act != "near" and self._panel_kind_stby != "near":
            self._blink.stop()
            return
        self._blink_on = not self._blink_on
        if self._panel_kind_act == "near":
            self.com_active_value.setObjectName(
                "Com1FreqBlinkOn" if self._blink_on else "Com1FreqBlinkOff"
            )
            self._polish(self.com_active_value)
        if self._panel_kind_stby == "near":
            self.com_stby_value.setObjectName(
                "Com1FreqBlinkOn" if self._blink_on else "Com1FreqBlinkOff"
            )
            self._polish(self.com_stby_value)

    def _refresh_row_leds(self) -> None:
        for ctrl, row, led, btn in self._ctrl_rows:
            kind = best_match_kind(
                self._com_active, self._com_stby, [ctrl.frequency]
            )
            if kind == "exact":
                led.set_kind("on")
                row.setObjectName("AtcRowOk")
                btn.setObjectName("BtnAtcOk")
            elif kind == "near":
                led.set_kind("unknown")
                row.setObjectName("AtcRowNear")
                btn.setObjectName("BtnAtcNear")
            else:
                led.set_kind("off")
                row.setObjectName("InfoCard")
                btn.setObjectName("BtnOn")
            self._polish(row)
            self._polish(btn)
            bits = []
            if freq_match_kind(self._com_active, [ctrl.frequency]) == "exact":
                bits.append("ACTIVE")
            if freq_match_kind(self._com_stby, [ctrl.frequency]) == "exact":
                bits.append("STBY")
            if bits:
                btn.setToolTip(f"RMP {'+'.join(bits)} = {ctrl.frequency}")
            else:
                btn.setToolTip(
                    f"Antippen → COM1 {self._tune_target.upper()} "
                    f"{ctrl.frequency}"
                )

    @staticmethod
    def _polish(w: QWidget) -> None:
        w.style().unpolish(w)
        w.style().polish(w)

    def apply_vatsim(self, snap: VatsimSnapshot) -> None:
        route = snap.route
        if route is None and snap.ok:
            route = VatsimRouteAtc(
                dep_icao=self._dep_icao,
                arr_icao=self._arr_icao,
                departure=snap.airports[0].controllers if snap.airports else [],
                arrival=snap.airports[1].controllers if len(snap.airports) > 1 else [],
                enroute=snap.airports[2].controllers if len(snap.airports) > 2 else [],
                ok=snap.ok,
                message=snap.message,
            )
        if route is None:
            self.vatsim_led.set_kind("off")
            self.vatsim_status.setText(snap.message or "VATSIM offline")
            self._live_freqs = []
            self._show_offline(self.dep_box, "DEP" if self._compact else "DEPARTURE")
            self._show_offline(self.enr_box, "ENR" if self._compact else "ENROUTE")
            self._show_offline(self.arr_box, "ARR" if self._compact else "ARRIVAL")
            self._recompute_match()
            return

        self._ctrl_rows.clear()
        dep_title = f"DEP {route.dep_icao}" if self._compact else f"DEPARTURE ATC ({route.dep_icao})"
        enr_title = "ENR" if self._compact else "ENROUTE RADAR (CTR)"
        arr_title = f"ARR {route.arr_icao}" if self._compact else f"ARRIVAL ATC ({route.arr_icao})"
        self._fill_live(self.dep_box, route.departure, dep_title)
        self._fill_live(self.enr_box, route.enroute, enr_title)
        self._fill_live(self.arr_box, route.arrival, arr_title)

        live: list[str] = []
        for lst in (route.departure, route.enroute, route.arrival):
            for c in lst:
                n = normalize_freq(c.frequency)
                if n:
                    live.append(n)
        self._live_freqs = live

        if route.total_online > 0:
            self.vatsim_led.set_kind("on")
        else:
            self.vatsim_led.set_kind("unknown")
        msg = route.message or snap.message or ""
        if self._compact and len(msg) > 42:
            msg = msg[:40] + "…"
        self.vatsim_status.setText(msg)

        if route.pilot and route.pilot.online and not self._compact:
            p = route.pilot
            self.vatsim_status.setText(
                f"{route.message} · YOU {p.callsign} ALT {p.altitude_ft or '—'} "
                f"GS {p.groundspeed_kts or '—'} XPDR {p.squawk}"
            )
        self._recompute_match()

    def _fill_live(
        self, box: QFrame, controllers: list[VatsimController], title: str
    ) -> None:
        box._title_label.setText(title)  # type: ignore[attr-defined]
        layout: QVBoxLayout = box._list_layout  # type: ignore[attr-defined]
        self._clear_layout(layout)
        if not controllers:
            box._led.set_kind("unknown")  # type: ignore[attr-defined]
            banner = QLabel(f"NO ATC — UNICOM {UNICOM}")
            banner.setObjectName("AtcOfflineBanner")
            banner.setWordWrap(True)
            banner.setAlignment(Qt.AlignCenter)
            layout.addWidget(banner)
            btn = QPushButton(f"UNICOM {UNICOM}")
            btn.setObjectName("BtnToggle")
            btn.setMinimumHeight(48 if self._compact else 36)
            note = f"{UNICOM} (UNICOM)"
            btn.clicked.connect(
                lambda _=False, f=UNICOM, n=note: self._einfunk(f, n)
            )
            layout.addWidget(btn)
            if not self._compact:
                layout.addStretch(1)
            return

        box._led.set_kind("on")  # type: ignore[attr-defined]
        for ctrl in controllers:
            layout.addWidget(self._controller_button(ctrl))
        if not self._compact:
            layout.addStretch(1)

    def _show_offline(self, box: QFrame, _label: str) -> None:
        self._fill_live(box, [], box._title_label.text())  # type: ignore[attr-defined]

    def _controller_button(self, ctrl: VatsimController) -> QFrame:
        row = QFrame()
        row.setObjectName("InfoCard")
        hl = QHBoxLayout(row)
        hl.setContentsMargins(4, 2, 4, 2)
        hl.setSpacing(4)
        led = LedIndicator(size=12 if self._compact else 10)
        led.set_kind("off")
        if self._compact:
            text = f"{ctrl.frequency}  {ctrl.position}"
            if ctrl.callsign:
                text += f"  {ctrl.callsign}"
        else:
            text = f"{ctrl.position} {ctrl.frequency}\n{ctrl.callsign}"
            if ctrl.name and ctrl.name != "ATC":
                text = (
                    f"{ctrl.position} {ctrl.frequency}\n"
                    f"{ctrl.callsign} · {ctrl.name}"
                )
        btn = QPushButton(text)
        btn.setObjectName("BtnOn")
        btn.setMinimumHeight(50 if self._compact else 44)
        btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        note = f"{ctrl.frequency} ({ctrl.callsign})"
        btn.clicked.connect(
            lambda _=False, f=ctrl.frequency, n=note: self._einfunk(f, n)
        )
        hl.addWidget(led)
        hl.addWidget(btn, 1)
        self._ctrl_rows.append((ctrl, row, led, btn))
        return row

    def _set_squawk(self, code: str) -> None:
        self.squawk_value.setText(code)
        self.squawk_set.emit(code)

    def _einfunk(self, freq: str, note: str) -> None:
        self._copy_to_notes(note)
        norm = normalize_freq(freq)
        if norm:
            self.einfunk_clicked.emit(norm, self._tune_target)

    def _copy_to_notes(self, text: str) -> None:
        cur = self.notes.toPlainText().strip()
        self.notes.setPlainText((cur + "\n" if cur else "") + text)
        self.note_append.emit(text)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def apply_ofp_freqs(self, ofp: SimBriefOfp) -> None:
        self.prepare_route(ofp)
