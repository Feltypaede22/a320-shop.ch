"""Gerätetabelle für eine Fenix-Connect-Zone (MIP / OHP / PED)."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app.i18n.translator import tr
from app.ui.widgets.device_table import DeviceTable


class FenixConnectZonePanel(QWidget):
    def __init__(
        self,
        hint_key: str,
        *,
        show_name_column: bool = True,
        show_hint: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._hint_key = hint_key
        self._show_name_column = bool(show_name_column)
        self._show_hint = bool(show_hint)
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")
        self._table = DeviceTable([""] * 7)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(self._hint)
        layout.addWidget(self._table)
        self._board_ids: list[str] = []
        self.retranslate_ui()

    @property
    def table(self) -> DeviceTable:
        return self._table

    @property
    def board_ids(self) -> list[str]:
        return self._board_ids

    def set_rows(self, rows: list[list[str]], board_ids: list[str]) -> None:
        self._board_ids = board_ids
        self._table.set_rows(rows)

    def retranslate_ui(self) -> None:
        if self._show_hint:
            self._hint.setText(tr(self._hint_key))
            self._hint.show()
        else:
            self._hint.setText("")
            self._hint.hide()
        self._table.setHorizontalHeaderLabels(
            [
                tr("pcbs.col.name"),
                tr("pcbs.col.mapping"),
                tr("pcbs.col.seat"),
                tr("pcbs.col.port"),
                tr("pcbs.col.usb_id"),
                tr("pcbs.col.usb"),
                tr("pcbs.col.active"),
            ]
        )
        self._table.setColumnHidden(0, not self._show_name_column)

    def selected_board_id(self) -> str | None:
        selection_model = self._table.selectionModel()
        if not selection_model or not selection_model.hasSelection():
            return None
        row = selection_model.currentIndex().row()
        if row < 0 or row >= len(self._board_ids):
            return None
        return self._board_ids[row]
