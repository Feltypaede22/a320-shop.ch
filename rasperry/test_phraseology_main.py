#!/usr/bin/env python3
"""
TEST: Phraseologie-Buch + SimBrief-Autofill (Standalone) — kompaktes Layout.

Start:
    python test_phraseology_main.py
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import config
from modules.phraseology import PHASES, Phrase, fill_phrase
from modules.simbrief import SimBriefOfp, fetch_simbrief_ofp
from modules.user_settings import get_simbrief_username, set_simbrief_username


STYLE = """
QWidget#Root {
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "Segoe UI", "DejaVu Sans", sans-serif;
    font-size: 12px;
}
QLabel#Brand {
    color: #F59E0B;
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 1px;
}
QLabel#Hint { color: #64748B; font-size: 10px; }
QLabel#StatusOk { color: #4ADE80; font-size: 10px; font-weight: 600; }
QLabel#StatusErr { color: #F87171; font-size: 10px; font-weight: 600; }
QLabel#Section {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.5px;
}
QFrame#Panel {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 6px;
}
QListWidget {
    background-color: #0F172A;
    border: none;
    color: #E2E8F0;
    font-size: 11px;
    font-weight: 600;
    outline: none;
}
QListWidget::item {
    padding: 6px 8px;
    border-bottom: 1px solid #1E293B;
}
QListWidget::item:selected {
    background-color: #B45309;
    color: #FFFBEB;
}
QPushButton#PhraseBtn {
    background-color: #334155;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    text-align: left;
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 600;
    min-height: 34px;
}
QPushButton#PhraseBtn:hover { background-color: #475569; }
QPushButton#PhraseBtn:checked {
    background-color: #065F46;
    border-color: #34D399;
}
QPushButton#Action {
    background-color: #1D4ED8;
    color: white;
    border: none;
    border-radius: 6px;
    font-weight: 700;
    min-height: 30px;
    padding: 4px 10px;
}
QPushButton#ActionGreen {
    background-color: #15803D;
    color: white;
    border: none;
    border-radius: 6px;
    font-weight: 700;
    min-height: 30px;
}
QPushButton#ActionOrange {
    background-color: #B45309;
    color: white;
    border: none;
    border-radius: 6px;
    font-weight: 700;
    min-height: 30px;
}
QLineEdit {
    background-color: #0F172A;
    border: 1px solid #475569;
    border-radius: 4px;
    color: #F8FAFC;
    padding: 3px 6px;
    min-height: 22px;
    font-size: 12px;
}
QLineEdit#Filled {
    border: 1px solid #22C55E;
    background-color: #052E16;
}
QTextEdit#Out {
    background-color: #052E16;
    border: 2px solid #22C55E;
    border-radius: 6px;
    color: #BBF7D0;
    font-family: Consolas, monospace;
    font-size: 14px;
    font-weight: 700;
    padding: 6px;
}
QTextEdit#OutAtc {
    background-color: #0F172A;
    border: 1px solid #334155;
    border-radius: 6px;
    color: #CBD5E1;
    font-size: 11px;
    padding: 4px;
}
QFrame#ClearanceCard {
    background-color: #422006;
    border: 2px solid #F59E0B;
    border-radius: 8px;
}
QLabel#CardTitle {
    color: #FCD34D;
    font-size: 11px;
    font-weight: 800;
}
QLabel#CardLab {
    color: #FDE68A;
    font-size: 9px;
    font-weight: 700;
}
QLineEdit#CardEdit {
    background-color: #1C1917;
    border: 1px solid #D97706;
    border-radius: 4px;
    color: #FFFBEB;
    font-family: Consolas, monospace;
    font-size: 13px;
    font-weight: 800;
    min-height: 24px;
    padding: 2px 4px;
}
QPushButton#QuickRed, QPushButton#QuickAmber {
    border: none;
    border-radius: 5px;
    font-weight: 700;
    font-size: 10px;
    min-height: 28px;
    padding: 2px 6px;
}
QPushButton#QuickRed { background-color: #991B1B; color: #FEF2F2; }
QPushButton#QuickRed:hover { background-color: #B91C1C; }
QPushButton#QuickAmber { background-color: #92400E; color: #FFFBEB; }
QPushButton#QuickAmber:hover { background-color: #B45309; }
QScrollArea { border: none; background: transparent; }
QSplitter::handle { background: #334155; width: 3px; height: 3px; }
"""

# Felder nur auf Clearance-Card (Hauptwerte)
CARD_KEYS = ("CALLSIGN", "SID", "RWY", "ALT", "FREQ", "SQUAWK")

# Extra-Felder rechts (scrollbar, 2 Spalten)
EXTRA_KEYS = (
    "DEP",
    "ARR",
    "ALTN",
    "STAR",
    "ATIS",
    "STAND",
    "APPR",
    "WPT",
    "STATION",
    "HEADING",
    "SPEED",
    "QNH",
    "POSITION",
    "NATURE",
    "SOULS",
    "INTENTION",
    "INSTRUCTION",
)


class SimBriefWorker(QThread):
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, username: str, parent=None) -> None:
        super().__init__(parent)
        self.username = username

    def run(self) -> None:
        try:
            ofp = fetch_simbrief_ofp(self.username)
            if not ofp.raw_ok:
                self.finished_err.emit(ofp.message or "OFP Fehler")
                return
            self.finished_ok.emit(ofp)
        except Exception as exc:  # noqa: BLE001
            self.finished_err.emit(str(exc))


class PhraseologyTestWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("TEST — Phraseologie + SimBrief")
        self.resize(1280, 800)
        self.setMinimumSize(1024, 640)
        self._phase_idx = 0
        self._phrase: Phrase | None = None
        self._phrase_buttons: list[QPushButton] = []
        self._ofp: SimBriefOfp | None = None
        self._worker: SimBriefWorker | None = None
        self._syncing = False
        self.fields: dict[str, QLineEdit] = {}
        self.card_edits: dict[str, QLineEdit] = {}
        self._build()
        idx = next(
            (i for i, p in enumerate(PHASES) if p.key == "confirm_forgot"),
            0,
        )
        self.phase_list.setCurrentRow(idx)

    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        # --- Kopfzeile: Brand + SimBrief ---
        head = QHBoxLayout()
        head.setSpacing(8)
        brand = QLabel("PHRASEOLOGY")
        brand.setObjectName("Brand")
        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("SimBrief ID / Username")
        self.user_edit.setMaximumWidth(140)
        initial = get_simbrief_username(getattr(config, "SIMBRIEF_USERNAME", ""))
        if initial.lower() in {"deinusername", "yourusername"}:
            initial = ""
        self.user_edit.setText(initial)
        self.btn_load = QPushButton("OFP LADEN")
        self.btn_load.setObjectName("ActionOrange")
        self.btn_load.setMaximumWidth(120)
        self.btn_load.clicked.connect(self._load_simbrief)
        self.sb_status = QLabel("OFP laden → Clearance Card füllt sich")
        self.sb_status.setObjectName("Hint")
        self.sb_status.setWordWrap(True)
        head.addWidget(brand, 0)
        head.addWidget(self.user_edit, 0)
        head.addWidget(self.btn_load, 0)
        head.addWidget(self.sb_status, 1)
        lay.addLayout(head)

        # --- Clearance Card (kompakt) ---
        lay.addWidget(self._build_clearance_card())

        # --- Hauptbereich Splitter ---
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)

        # Links: Phasen
        left = QFrame()
        left.setObjectName("Panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(6, 6, 6, 6)
        ll.setSpacing(4)
        plab = QLabel("PHASE")
        plab.setObjectName("Section")
        ll.addWidget(plab)
        self.phase_list = QListWidget()
        for p in PHASES:
            QListWidgetItem(p.label, self.phase_list)
        self.phase_list.currentRowChanged.connect(self._on_phase_changed)
        ll.addWidget(self.phase_list, 1)
        split.addWidget(left)

        # Mitte: Sprüche (scroll)
        mid = QFrame()
        mid.setObjectName("Panel")
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(6, 6, 6, 6)
        ml.setSpacing(4)
        self.phase_title = QLabel("—")
        self.phase_title.setObjectName("Brand")
        ml.addWidget(self.phase_title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        self.phrase_box = QVBoxLayout(host)
        self.phrase_box.setContentsMargins(0, 0, 4, 0)
        self.phrase_box.setSpacing(4)
        self.phrase_box.addStretch(1)
        scroll.setWidget(host)
        ml.addWidget(scroll, 1)
        split.addWidget(mid)

        # Rechts: YOU SAY + Extras
        right = QFrame()
        right.setObjectName("Panel")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 6, 6, 6)
        rl.setSpacing(4)

        ylab = QLabel("YOU SAY — ablesen")
        ylab.setObjectName("Section")
        rl.addWidget(ylab)
        self.out_you = QTextEdit()
        self.out_you.setObjectName("Out")
        self.out_you.setReadOnly(True)
        self.out_you.setMinimumHeight(70)
        self.out_you.setMaximumHeight(110)
        rl.addWidget(self.out_you)

        alab = QLabel("ATC MAY SAY")
        alab.setObjectName("Section")
        rl.addWidget(alab)
        self.out_atc = QTextEdit()
        self.out_atc.setObjectName("OutAtc")
        self.out_atc.setReadOnly(True)
        self.out_atc.setMinimumHeight(56)
        self.out_atc.setMaximumHeight(90)
        rl.addWidget(self.out_atc)

        self.tip = QLabel("")
        self.tip.setObjectName("Hint")
        self.tip.setWordWrap(True)
        rl.addWidget(self.tip)

        brow = QHBoxLayout()
        btn_copy = QPushButton("KOPIEREN")
        btn_copy.setObjectName("ActionGreen")
        btn_copy.clicked.connect(self._copy)
        btn_refill = QPushButton("OFP → FELDER")
        btn_refill.setObjectName("Action")
        btn_refill.clicked.connect(self._apply_ofp_fields)
        brow.addWidget(btn_copy, 1)
        brow.addWidget(btn_refill, 1)
        rl.addLayout(brow)

        elab = QLabel("WEITERE PLATZHALTER (scroll)")
        elab.setObjectName("Section")
        rl.addWidget(elab)

        extra_scroll = QScrollArea()
        extra_scroll.setWidgetResizable(True)
        extra_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        extra_host = QWidget()
        eg = QGridLayout(extra_host)
        eg.setContentsMargins(0, 0, 4, 0)
        eg.setHorizontalSpacing(6)
        eg.setVerticalSpacing(3)
        for i, key in enumerate(EXTRA_KEYS):
            lab = QLabel(key)
            lab.setObjectName("Hint")
            edit = QLineEdit()
            edit.textChanged.connect(self._on_field_changed)
            self.fields[key] = edit
            row, col = divmod(i, 2)
            eg.addWidget(lab, row * 2, col)
            eg.addWidget(edit, row * 2 + 1, col)
        eg.setRowStretch((len(EXTRA_KEYS) + 1) // 2 * 2, 1)
        extra_scroll.setWidget(extra_host)
        rl.addWidget(extra_scroll, 1)

        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 3)
        split.setSizes([200, 380, 420])
        lay.addWidget(split, 1)

        # Card-Felder als fields registrieren (nach Card-Build)
        for key, edit in self.card_edits.items():
            self.fields[key] = edit

    def _build_clearance_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("ClearanceCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(8, 6, 8, 6)
        cl.setSpacing(4)

        top = QHBoxLayout()
        title = QLabel("CLEARANCE CARD")
        title.setObjectName("CardTitle")
        btn_phase = QPushButton("SAY AGAIN / CONFIRM")
        btn_phase.setObjectName("QuickRed")
        btn_phase.setMaximumWidth(160)
        btn_phase.clicked.connect(self._goto_confirm_phase)
        top.addWidget(title, 0)
        top.addStretch(1)
        top.addWidget(btn_phase, 0)
        cl.addLayout(top)

        grid = QGridLayout()
        grid.setSpacing(4)
        card_keys = (
            ("CALLSIGN", "CALLSIGN"),
            ("SID", "SID"),
            ("RWY", "RWY"),
            ("ALT", "ALT"),
            ("FREQ", "FREQ"),
            ("SQUAWK", "SQUAWK"),
        )
        for col, (key, lab_txt) in enumerate(card_keys):
            lab = QLabel(lab_txt)
            lab.setObjectName("CardLab")
            edit = QLineEdit()
            edit.setObjectName("CardEdit")
            edit.setPlaceholderText("—")
            edit.textChanged.connect(lambda _t=None, k=key: self._on_card_changed(k))
            self.card_edits[key] = edit
            grid.addWidget(lab, 0, col)
            grid.addWidget(edit, 1, col)
        cl.addLayout(grid)

        note_row = QHBoxLayout()
        nl = QLabel("ATC NOTIZ")
        nl.setObjectName("CardLab")
        self.atc_note = QLineEdit()
        self.atc_note.setObjectName("CardEdit")
        self.atc_note.setPlaceholderText("z. B. Squawk 1000 · via A B C · hold short …")
        note_row.addWidget(nl, 0)
        note_row.addWidget(self.atc_note, 1)
        cl.addLayout(note_row)

        quick = QHBoxLayout()
        quick.setSpacing(4)
        for label, phrase_title, style in (
            ("SAY AGAIN", "Say again", "QuickRed"),
            ("SLOWLY", "Say again slowly", "QuickRed"),
            ("CONF SQ", "Confirm squawk", "QuickAmber"),
            ("CONF RWY", "Confirm runway", "QuickAmber"),
            ("CONF SID", "Confirm SID", "QuickAmber"),
            ("FULL CLR", "Request full clearance again", "QuickRed"),
            ("PROGRESSIVE", "Request progressive taxi", "QuickAmber"),
        ):
            b = QPushButton(label)
            b.setObjectName(style)
            b.clicked.connect(lambda _=False, t=phrase_title: self._quick_phrase(t))
            quick.addWidget(b, 1)
        cl.addLayout(quick)
        return card

    def _phase_key(self) -> str:
        if 0 <= self._phase_idx < len(PHASES):
            return PHASES[self._phase_idx].key
        return "clearance"

    def _values(self) -> dict[str, str]:
        return {k: e.text().strip() for k, e in self.fields.items()}

    def _set_status(self, text: str, *, ok: bool | None = None) -> None:
        self.sb_status.setText(text)
        if ok is True:
            self.sb_status.setObjectName("StatusOk")
        elif ok is False:
            self.sb_status.setObjectName("StatusErr")
        else:
            self.sb_status.setObjectName("Hint")
        self.sb_status.style().unpolish(self.sb_status)
        self.sb_status.style().polish(self.sb_status)

    def _mark_filled(self, edit: QLineEdit, filled: bool) -> None:
        edit.setObjectName("CardEdit" if edit in self.card_edits.values() else ("Filled" if filled else ""))
        if edit in self.card_edits.values():
            edit.setObjectName("CardEdit")
        else:
            edit.setObjectName("Filled" if filled else "")
        edit.style().unpolish(edit)
        edit.style().polish(edit)

    def _load_simbrief(self) -> None:
        user = self.user_edit.text().strip()
        if not user:
            self._set_status("Username / Pilot-ID eingeben", ok=False)
            return
        set_simbrief_username(user)
        self.btn_load.setEnabled(False)
        self._set_status("SimBrief lädt…", ok=None)
        self._worker = SimBriefWorker(user, self)
        self._worker.finished_ok.connect(self._on_ofp)
        self._worker.finished_err.connect(self._on_ofp_err)
        self._worker.finished.connect(lambda: self.btn_load.setEnabled(True))
        self._worker.start()

    def _on_ofp(self, ofp: object) -> None:
        assert isinstance(ofp, SimBriefOfp)
        self._ofp = ofp
        self._apply_ofp_fields()
        idx = next((i for i, p in enumerate(PHASES) if p.key == "clearance"), 0)
        self.phase_list.setCurrentRow(idx)
        self._set_status(
            f"OK {ofp.callsign or ofp.flight_number} {ofp.origin}→{ofp.destination} "
            f"SID {ofp.sid or '—'} RWY {ofp.dep_rwy or '—'} · Squawk in Card eintragen",
            ok=True,
        )

    def _on_ofp_err(self, msg: str) -> None:
        self._set_status(msg, ok=False)

    def _apply_ofp_fields(self) -> None:
        if self._ofp is None or not self._ofp.raw_ok:
            self._set_status("Kein OFP geladen", ok=False)
            return
        fields = self._ofp.to_phrase_fields(phase_key=self._phase_key())
        self._syncing = True
        for key, val in fields.items():
            edit = self.fields.get(key)
            if edit is None or not val:
                continue
            edit.setText(val)
            if key not in CARD_KEYS:
                self._mark_filled(edit, True)
        self._syncing = False
        self._refresh_output()

    def _on_card_changed(self, _key: str) -> None:
        if self._syncing:
            return
        self._refresh_output()

    def _on_field_changed(self) -> None:
        if self._syncing:
            return
        self._refresh_output()

    def _on_phase_changed(self, idx: int) -> None:
        self._load_phase(idx)
        keep_squawk = self.fields.get("SQUAWK").text() if "SQUAWK" in self.fields else ""
        if self._ofp is not None and self._ofp.raw_ok:
            fields = self._ofp.to_phrase_fields(phase_key=self._phase_key())
            self._syncing = True
            for key in ("FREQ", "RWY", "ALT", "APPR", "WPT", "SID", "STAR", "STATION", "DEP", "ARR"):
                val = fields.get(key) or ""
                if val and key in self.fields:
                    self.fields[key].setText(val)
                    if key not in CARD_KEYS:
                        self._mark_filled(self.fields[key], True)
            if keep_squawk and "SQUAWK" in self.fields:
                self.fields["SQUAWK"].setText(keep_squawk)
            self._syncing = False
            self._refresh_output()

    def _load_phase(self, idx: int) -> None:
        if idx < 0 or idx >= len(PHASES):
            return
        self._phase_idx = idx
        phase = PHASES[idx]
        self.phase_title.setText(phase.label)
        while self.phrase_box.count():
            item = self.phrase_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._phrase_buttons.clear()
        for ph in phase.phrases:
            btn = QPushButton(ph.title)
            btn.setObjectName("PhraseBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.clicked.connect(lambda _=False, p=ph, b=btn: self._select_phrase(p, b))
            self.phrase_box.addWidget(btn)
            self._phrase_buttons.append(btn)
        self.phrase_box.addStretch(1)
        if phase.phrases:
            self._select_phrase(phase.phrases[0], self._phrase_buttons[0])

    def _select_phrase(self, phrase: Phrase, btn: QPushButton) -> None:
        self._phrase = phrase
        for b in self._phrase_buttons:
            b.setChecked(b is btn)
        self._refresh_output()

    def _refresh_output(self) -> None:
        if self._phrase is None:
            return
        vals = self._values()
        self.out_you.setPlainText(fill_phrase(self._phrase.you_say, vals))
        self.out_atc.setPlainText(
            fill_phrase(self._phrase.atc_may, vals) if self._phrase.atc_may else "—"
        )
        self.tip.setText(self._phrase.tip or "")

    def _goto_confirm_phase(self) -> None:
        idx = next(
            (i for i, p in enumerate(PHASES) if p.key == "confirm_forgot"),
            0,
        )
        self.phase_list.setCurrentRow(idx)

    def _quick_phrase(self, title: str) -> None:
        self._goto_confirm_phase()
        phase = next((p for p in PHASES if p.key == "confirm_forgot"), None)
        if phase is None:
            return
        for i, ph in enumerate(phase.phrases):
            if ph.title.lower() == title.lower() and i < len(self._phrase_buttons):
                self._select_phrase(ph, self._phrase_buttons[i])
                return

    def _copy(self) -> None:
        text = self.out_you.toPlainText().strip()
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        QMessageBox.information(self, "Kopiert", text)


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    win = PhraseologyTestWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
