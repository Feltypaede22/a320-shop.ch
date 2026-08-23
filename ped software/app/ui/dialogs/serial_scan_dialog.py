"""Dialog: Serial Scan — COM-Ports finden und in Fenix Connect speichern."""
from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.i18n.translator import tr
from app.models.mapping import ProjectConfig
from app.services.pcb_manager import PcbManager, SerialScanRow, SerialScanSaveItem


class _SerialScanWorker(QThread):
    finished_scan = Signal(list)
    status = Signal(str)

    def __init__(
        self,
        manager: PcbManager,
        *,
        bridge_running: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._manager = manager
        self._bridge_running = bridge_running

    def run(self) -> None:
        self.status.emit(tr("serial_scan.scanning"))
        rows = self._manager.discover_serial_ports(
            probe=True,
            bridge_running=self._bridge_running,
        )
        self.finished_scan.emit(rows)


class SerialScanDialog(QDialog):
    def __init__(
        self,
        pcb_manager: PcbManager,
        *,
        mappings: dict[str, ProjectConfig] | None = None,
        bridge_running: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._manager = pcb_manager
        self._mappings = mappings or {}
        self._bridge_running = bridge_running
        self._rows: list[SerialScanRow] = []
        self._worker: _SerialScanWorker | None = None

        self.setModal(True)
        self.resize(920, 520)

        self._status = QLabel()
        self._status.setStyleSheet("color: #8aa0b5;")

        self._table = QTableWidget(0, 6)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)

        self._btn_rescan = QPushButton()
        self._btn_rescan.clicked.connect(self._start_scan)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        self._btn_save = buttons.button(QDialogButtonBox.StandardButton.Save)
        self._btn_cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)

        top = QHBoxLayout()
        top.addWidget(self._status, stretch=1)
        top.addWidget(self._btn_rescan)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addLayout(top)
        layout.addWidget(self._table, stretch=1)
        layout.addWidget(buttons)

        self.retranslate_ui()
        self._start_scan()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("serial_scan.title"))
        self._btn_rescan.setText(tr("serial_scan.rescan"))
        if self._btn_save is not None:
            self._btn_save.setText(tr("serial_scan.save"))
        if self._btn_cancel is not None:
            self._btn_cancel.setText(tr("serial_scan.cancel"))
        headers = tr("serial_scan.headers").split("|")
        if len(headers) == 6:
            self._table.setHorizontalHeaderLabels(headers)
        if not self._worker or not self._worker.isRunning():
            if self._rows:
                self._status.setText(tr("serial_scan.found", count=len(self._rows)))
            else:
                self._status.setText(tr("serial_scan.hint"))

    def _mapping_sources(self) -> dict[str, str]:
        return {
            key: cfg.source_file
            for key, cfg in self._mappings.items()
            if getattr(cfg, "source_file", "")
        }

    def _start_scan(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._btn_rescan.setEnabled(False)
        if self._btn_save is not None:
            self._btn_save.setEnabled(False)
        self._status.setText(tr("serial_scan.scanning"))
        self._worker = _SerialScanWorker(
            self._manager,
            bridge_running=self._bridge_running,
            parent=self,
        )
        self._worker.status.connect(self._status.setText)
        self._worker.finished_scan.connect(self._on_scan_finished)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.start()

    def _on_scan_finished(self, rows: list) -> None:
        self._worker = None
        self._rows = list(rows)
        self._populate_table()
        self._btn_rescan.setEnabled(True)
        if self._btn_save is not None:
            self._btn_save.setEnabled(True)
        if self._rows:
            self._status.setText(tr("serial_scan.found", count=len(self._rows)))
        else:
            self._status.setText(tr("serial_scan.empty"))

    def _populate_table(self) -> None:
        self._table.setRowCount(len(self._rows))
        boards = self._manager.boards

        for row_idx, scan_row in enumerate(self._rows):
            check_item = QTableWidgetItem()
            check_item.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            )
            precheck = bool(scan_row.suggested_board_id or scan_row.panel)
            check_item.setCheckState(
                Qt.CheckState.Checked if precheck else Qt.CheckState.Unchecked
            )
            self._table.setItem(row_idx, 0, check_item)
            self._table.setItem(row_idx, 1, QTableWidgetItem(scan_row.port))
            self._table.setItem(row_idx, 2, QTableWidgetItem(scan_row.description))
            self._table.setItem(row_idx, 3, QTableWidgetItem(scan_row.usb_serial or "—"))

            panel_text = scan_row.panel or "—"
            if scan_row.hardware_sn:
                panel_text += f" ({scan_row.hardware_sn})"
            if scan_row.status == "busy":
                panel_text += f" [{tr('serial_scan.busy')}]"
            elif scan_row.status == "no_reply":
                panel_text += f" [{tr('serial_scan.no_reply')}]"
            self._table.setItem(row_idx, 4, QTableWidgetItem(panel_text))

            combo = QComboBox()
            combo.addItem("—", "")
            for board in boards:
                label = f"{board.name} ({board.module_name})"
                if board.serial_port and board.serial_port != scan_row.port:
                    label += f" → {board.serial_port}"
                combo.addItem(label, board.id)

            if scan_row.panel and not any(
                board.module_name == scan_row.panel for board in boards
            ):
                combo.addItem(
                    tr("serial_scan.create_new", panel=scan_row.panel),
                    f"__new__:{scan_row.panel}",
                )

            target = scan_row.suggested_board_id or scan_row.assigned_board_id
            if target:
                idx = combo.findData(target)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            elif scan_row.panel:
                idx = combo.findData(f"__new__:{scan_row.panel}")
                if idx >= 0:
                    combo.setCurrentIndex(idx)

            self._table.setCellWidget(row_idx, 5, combo)

        self._table.resizeColumnsToContents()

    def _save(self) -> None:
        items: list[SerialScanSaveItem] = []
        for row_idx, scan_row in enumerate(self._rows):
            check = self._table.item(row_idx, 0)
            if check is None or check.checkState() != Qt.CheckState.Checked:
                continue
            combo = self._table.cellWidget(row_idx, 5)
            if not isinstance(combo, QComboBox):
                continue
            data = combo.currentData()
            create_new = False
            board_id = ""
            panel_name = scan_row.panel
            if isinstance(data, str) and data.startswith("__new__:"):
                create_new = True
                panel_name = data.split(":", 1)[1]
            elif isinstance(data, str) and data:
                board_id = data
            if not board_id and not create_new:
                continue
            items.append(
                SerialScanSaveItem(
                    port=scan_row.port,
                    usb_serial=scan_row.usb_serial,
                    controller=scan_row.controller,
                    panel_name=panel_name,
                    board_id=board_id,
                    create_new=create_new,
                )
            )

        if not items:
            self._status.setText(tr("serial_scan.nothing_selected"))
            return

        results = self._manager.apply_serial_scan(
            items,
            mapping_sources=self._mapping_sources(),
        )
        self._results = results
        self.accept()

    @property
    def results(self) -> list[tuple[bool, str]]:
        return getattr(self, "_results", [])
