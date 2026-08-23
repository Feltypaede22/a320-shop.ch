"""Tab: Prozesse & Auslastung."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import config
from modules.processes import ProcessSnapshot


class ProcessesTab(QWidget):
    kill_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected_pid: int | None = None
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 8)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("PROZESSE & AUSLASTUNG")
        title.setObjectName("Brand")
        title.setStyleSheet("font-size: 18px;")
        self.count_label = QLabel("Prozesse: —")
        self.count_label.setObjectName("ClockUtc")
        header.addWidget(title, 1)
        header.addWidget(self.count_label, 0)
        layout.addLayout(header)

        hint = QLabel("Top-Prozesse nach CPU · Aktualisierung im Hintergrund")
        hint.setObjectName("Subtitle")
        layout.addWidget(hint)

        card = QFrame()
        card.setObjectName("InfoCard")
        card_l = QVBoxLayout(card)
        card_l.setContentsMargins(8, 8, 8, 8)

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("ProcessTable")
        self.table.setHorizontalHeaderLabels(["PID", "Name", "CPU %", "RAM %"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.itemSelectionChanged.connect(self._on_selection)
        card_l.addWidget(self.table)
        layout.addWidget(card, 1)

        actions = QHBoxLayout()
        self.status_label = QLabel("Bereit")
        self.status_label.setObjectName("Footer")
        self.btn_kill = QPushButton("AUSGEWÄHLTEN PROZESS BEENDEN")
        self.btn_kill.setObjectName("BtnOff")
        self.btn_kill.setMinimumHeight(52)
        self.btn_kill.setEnabled(False)
        if config.HIDE_CURSOR:
            self.btn_kill.setCursor(Qt.BlankCursor)
        self.btn_kill.clicked.connect(self._on_kill_clicked)
        actions.addWidget(self.status_label, 1)
        actions.addWidget(self.btn_kill, 0)
        layout.addLayout(actions)

    def _on_selection(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self._selected_pid = None
            self.btn_kill.setEnabled(False)
            return
        item = self.table.item(rows[0].row(), 0)
        if item is None:
            self._selected_pid = None
            self.btn_kill.setEnabled(False)
            return
        try:
            self._selected_pid = int(item.text())
            self.btn_kill.setEnabled(True)
        except ValueError:
            self._selected_pid = None
            self.btn_kill.setEnabled(False)

    def _on_kill_clicked(self) -> None:
        if self._selected_pid is None:
            return
        name_item = None
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0) and self.table.item(row, 0).text() == str(self._selected_pid):
                name_item = self.table.item(row, 1)
                break
        name = name_item.text() if name_item else str(self._selected_pid)
        reply = QMessageBox.question(
            self,
            "Prozess beenden",
            f"Prozess wirklich beenden?\n\n{name}  (PID {self._selected_pid})",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.kill_requested.emit(self._selected_pid)

    def update_snapshot(self, snapshot: ProcessSnapshot) -> None:
        selected = self._selected_pid
        self.count_label.setText(f"Prozesse gesamt: {snapshot.total}")
        self.table.setRowCount(len(snapshot.rows))
        restore_row = -1
        for i, row in enumerate(snapshot.rows):
            values = (
                str(row.pid),
                row.name,
                f"{row.cpu_percent:.1f}",
                f"{row.memory_percent:.1f}",
            )
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col in (0, 2, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, col, item)
            if selected is not None and row.pid == selected:
                restore_row = i

        if restore_row >= 0:
            self.table.selectRow(restore_row)
        else:
            self._selected_pid = None
            self.btn_kill.setEnabled(False)

    def set_status(self, message: str) -> None:
        self.status_label.setText(message)
