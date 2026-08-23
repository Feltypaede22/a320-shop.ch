"""Throttle — Arduino Mega (nur Flashen)."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

from app.i18n.translator import tr
from app.services.pcb_manager import PcbManager
from app.ui.widgets.mega_flash_panel import MegaFlashPanel


class ThrottleTab(QWidget):
    def __init__(
        self,
        pcb_manager: PcbManager,
        *,
        on_before_flash: Callable[[], None] | None = None,
        on_after_flash: Callable[[], None] | None = None,
        on_flash_end: Callable[[], None] | None = None,
        on_before_live_connect: Callable[[], None] | None = None,
        on_flash_success: Callable[[str], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)

        self._flash = MegaFlashPanel(
            on_before_flash=on_before_flash,
            on_after_flash=on_after_flash,
            on_flash_end=on_flash_end,
            on_flash_success=on_flash_success,
            parent=self,
        )
        self._hall_title = QLabel()
        self._hall_title.setObjectName("cardTitle")
        self._hall_hint = QLabel()
        self._hall_hint.setWordWrap(True)
        self._hall_hint.setStyleSheet("color: #8aa0b5;")

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(20, 20, 20, 20)
        content_layout.setSpacing(14)
        content_layout.addWidget(self._flash)
        content_layout.addWidget(self._hall_title)
        content_layout.addWidget(self._hall_hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)

        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._hall_title.setText(tr("throttle.hall_title"))
        self._hall_hint.setText(tr("throttle.hall_hint"))
        self._flash.retranslate_ui()

    def on_tab_shown(self) -> None:
        self._flash.on_tab_shown()

    def on_tab_hidden(self) -> None:
        self._flash.on_tab_hidden()

    def shutdown(self) -> None:
        self._flash.shutdown()

    def release_serial_for_bridge(self) -> None:
        return
