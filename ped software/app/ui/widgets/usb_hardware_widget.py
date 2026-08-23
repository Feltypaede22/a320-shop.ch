"""USB-Hardware-Hilfen: Merktafel, Duplikat-Warnung, Ghost-COM."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.pcb_manager import PcbManager
from app.services.settings_manager import SettingsManager
from app.services.usb_port_diagnostics import (
    collect_duplicate_usb_warnings,
    count_ghost_pro_micro_com_entries,
    ghost_com_hint_message,
    open_windows_device_manager,
)


class UsbHardwareWidget(QWidget):
    def __init__(
        self,
        settings: SettingsManager,
        pcb_manager: PcbManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._pcb_manager = pcb_manager
        self._note_fields: dict[str, QLineEdit] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self._title = QLabel()
        self._title.setStyleSheet("font-size: 16px; font-weight: 700;")
        root.addWidget(self._title)

        self._tips = QLabel()
        self._tips.setWordWrap(True)
        self._tips.setStyleSheet("color: #8b949e;")
        root.addWidget(self._tips)

        self._warnings = QLabel()
        self._warnings.setWordWrap(True)
        self._warnings.setStyleSheet("color: #f0ad4e;")
        self._warnings.hide()
        root.addWidget(self._warnings)

        ghost_row = QHBoxLayout()
        self._ghost_label = QLabel()
        self._ghost_label.setWordWrap(True)
        self._ghost_btn = QPushButton()
        self._ghost_btn.setObjectName("secondaryButton")
        self._ghost_btn.clicked.connect(open_windows_device_manager)
        ghost_row.addWidget(self._ghost_label, stretch=1)
        ghost_row.addWidget(self._ghost_btn)
        root.addLayout(ghost_row)

        action_row = QHBoxLayout()
        self._export_btn = QPushButton()
        self._export_btn.setObjectName("secondaryButton")
        self._export_btn.clicked.connect(self._export_diagnosis)
        self._scan_btn = QPushButton()
        self._scan_btn.setObjectName("secondaryButton")
        self._scan_btn.clicked.connect(self._rescan)
        action_row.addWidget(self._export_btn)
        action_row.addWidget(self._scan_btn)
        root.addLayout(action_row)

        self._memo_title = QLabel()
        self._memo_title.setStyleSheet("font-weight: 600; margin-top: 8px;")
        root.addWidget(self._memo_title)

        memo_card = QFrame()
        memo_card.setObjectName("card")
        memo_layout = QVBoxLayout(memo_card)
        memo_layout.setContentsMargins(12, 12, 12, 12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._memo_grid_host = QWidget()
        self._memo_grid = QGridLayout(self._memo_grid_host)
        self._memo_grid.setColumnStretch(1, 1)
        scroll.setWidget(self._memo_grid_host)
        memo_layout.addWidget(scroll)
        root.addWidget(memo_card, stretch=1)

        self._save_btn = QPushButton()
        self._save_btn.clicked.connect(self._save_notes)
        root.addWidget(self._save_btn)

        self._pcb_manager.boards_changed.connect(self._refresh_warnings)
        self.retranslate_ui()
        self._rebuild_memo_grid()
        self._refresh_warnings()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("usb_hw.title"))
        self._tips.setText(tr("usb_hw.tips"))
        self._memo_title.setText(tr("usb_hw.memo_title"))
        self._save_btn.setText(tr("usb_hw.save_memo"))
        self._ghost_btn.setText(tr("usb_hw.open_devmgmt"))
        self._export_btn.setText(tr("usb_hw.export_diagnosis"))
        self._scan_btn.setText(tr("usb_hw.rescan"))
        self._refresh_warnings()

    def refresh(self) -> None:
        self._rebuild_memo_grid()
        self._refresh_warnings()

    def _rebuild_memo_grid(self) -> None:
        while self._memo_grid.count():
            item = self._memo_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._note_fields.clear()

        notes = self._settings.usb_slot_notes()
        modules = sorted(
            {
                *(b.module_name for b in self._pcb_manager.boards if b.module_name),
                *notes.keys(),
            }
        )
        if not modules:
            empty = QLabel(tr("usb_hw.memo_empty"))
            empty.setStyleSheet("color: #8b949e;")
            self._memo_grid.addWidget(empty, 0, 0, 1, 2)
            return

        for row, module in enumerate(modules):
            label = QLabel(module)
            field = QLineEdit()
            field.setPlaceholderText(tr("usb_hw.memo_placeholder"))
            field.setText(notes.get(module, ""))
            self._note_fields[module] = field
            self._memo_grid.addWidget(label, row, 0)
            self._memo_grid.addWidget(field, row, 1)

    def _save_notes(self) -> None:
        for module, field in self._note_fields.items():
            self._settings.set_usb_slot_note(module, field.text())
        self._refresh_warnings()

    def _refresh_warnings(self) -> None:
        warnings = collect_duplicate_usb_warnings(self._pcb_manager.boards)
        if warnings:
            self._warnings.setText("\n".join(f"⚠ {w.message}" for w in warnings))
            self._warnings.show()
        else:
            self._warnings.hide()

        ghost_count = count_ghost_pro_micro_com_entries()
        ghost_msg = ghost_com_hint_message(ghost_count)
        if ghost_msg:
            self._ghost_label.setText(ghost_msg)
            self._ghost_label.setStyleSheet("color: #f0ad4e;")
        elif ghost_count > 0:
            self._ghost_label.setText(tr("usb_hw.ghost_minor", count=ghost_count))
            self._ghost_label.setStyleSheet("color: #8b949e;")
        else:
            self._ghost_label.setText(tr("usb_hw.ghost_ok"))
            self._ghost_label.setStyleSheet("color: #8b949e;")

    def _export_diagnosis(self) -> None:
        from datetime import datetime, timezone

        from app.services.app_runtime import project_root
        from app.services.usb_diagnosis_export import export_usb_diagnosis

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        target = project_root() / "logs" / f"usb_diagnosis_{stamp}.txt"
        export_usb_diagnosis(
            self._pcb_manager.boards,
            target,
            slot_notes=self._settings.usb_slot_notes(),
        )
        QMessageBox.information(
            self,
            tr("usb_hw.export_diagnosis"),
            tr("usb_hw.export_done", path=str(target)),
        )

    def _rescan(self) -> None:
        self._pcb_manager.invalidate_probe_cache()
        self._pcb_manager.request_refresh(auto_identify=True)
