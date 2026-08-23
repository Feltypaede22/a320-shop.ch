from __future__ import annotations

from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex
from PySide6.QtWidgets import QTableView, QHeaderView

class DeviceTableModel(QAbstractTableModel):
    def __init__(self, columns: list[str], parent=None):
        super().__init__(parent)
        self._columns = columns
        self._data: list[list[str]] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._data)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self._columns)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._data)):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._data[index.row()][index.column()]
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self._columns[section]
        return None

    def set_data(self, new_data: list[list[str]]):
        self.beginResetModel()
        self._data = new_data
        self.endResetModel()

class DeviceTable(QTableView):
    def __init__(self, columns: list[str], parent=None) -> None:
        super().__init__(parent)
        self._model = DeviceTableModel(columns, self)
        self.setModel(self._model)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(True)

    def setHorizontalHeaderLabels(self, labels: list[str]) -> None:
        self._model.beginResetModel()
        self._model._columns = labels
        self._model.endResetModel()

    def set_rows(self, rows: list[list[str]]) -> None:
        try:
            from app.services.app_runtime import debug_event
            debug_event("ui.device_table.set_rows.enter", rows_len=len(rows), cols=self._model.columnCount())
        except Exception:
            pass
        #endregion debug-point main-crash-audit-device-table
        
        self.setUpdatesEnabled(False)
        self._model.set_data(rows)
        self.setUpdatesEnabled(True)
        
        #region debug-point main-crash-audit-device-table
        try:
            from app.services.app_runtime import debug_event
            debug_event("ui.device_table.set_rows.exit", rows_len=len(rows), cols=self._model.columnCount())
        except Exception:
            pass
        #endregion debug-point main-crash-audit-device-table
