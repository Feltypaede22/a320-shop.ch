from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.pcb_manager import PcbManager
from app.ui.tabs.flash_tab import FlashTab
from app.ui.tabs.pro_micro_flash_tab import ProMicroFlashTab
from app.ui.tabs.throttle_tab import ThrottleTab


class FirmwareFlashTab(QWidget):
    """Gemeinsame Flash-Seite fuer Pico, Pro Micro und Throttle."""

    SUBTAB_PICO = 0
    SUBTAB_PRO_MICRO = 1
    SUBTAB_THROTTLE = 2

    def __init__(
        self,
        pcb_manager: PcbManager,
        *,
        on_before_flash: Callable[[], None] | None = None,
        on_after_flash: Callable[[], None] | None = None,
        on_flash_end: Callable[[], None] | None = None,
        on_flash_success: Callable[[str], None] | None = None,
        on_throttle_flash_success: Callable[[str], None] | None = None,
        on_before_live_connect: Callable[[], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)

        self._flash = FlashTab(
            on_before_flash=on_before_flash,
            on_after_flash=on_after_flash,
            on_flash_end=on_flash_end,
        )
        self._pro_micro_flash = ProMicroFlashTab(
            pcb_manager=pcb_manager,
            on_before_flash=on_before_flash,
            on_after_flash=on_after_flash,
            on_flash_end=on_flash_end,
            on_flash_success=on_flash_success,
        )
        self._throttle = ThrottleTab(
            pcb_manager,
            on_before_flash=on_before_flash,
            on_after_flash=on_after_flash,
            on_flash_end=on_flash_end,
            on_before_live_connect=on_before_live_connect,
            on_flash_success=on_throttle_flash_success,
        )

        self._stack = QStackedWidget()
        self._stack.addWidget(self._flash)
        self._stack.addWidget(self._pro_micro_flash)
        self._stack.addWidget(self._throttle)

        self._btn_pico = QPushButton()
        self._btn_pro_micro = QPushButton()
        self._btn_throttle = QPushButton()
        self._sub_buttons = (
            self._btn_pico,
            self._btn_pro_micro,
            self._btn_throttle,
        )

        self._sub_group = QButtonGroup(self)
        self._sub_group.setExclusive(True)

        sub_nav = QHBoxLayout()
        sub_nav.setSpacing(8)
        for index, button in enumerate(self._sub_buttons):
            button.setObjectName("zoneTabButton")
            button.setCheckable(True)
            button.setMinimumWidth(120)
            button.setMinimumHeight(36)
            self._sub_group.addButton(button, index)
            button.clicked.connect(
                lambda _checked=False, idx=index: self._switch_sub_tab(idx)
            )
            sub_nav.addWidget(button)
        sub_nav.addStretch()
        self._btn_pico.setChecked(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(sub_nav)
        layout.addWidget(self._stack, stretch=1)

        self.retranslate_ui()

    @property
    def flash_tab(self) -> FlashTab:
        return self._flash

    @property
    def pro_micro_flash_tab(self) -> ProMicroFlashTab:
        return self._pro_micro_flash

    @property
    def throttle_tab(self) -> ThrottleTab:
        return self._throttle

    def set_sub_tab(self, index: int) -> None:
        self._switch_sub_tab(index)

    def _switch_sub_tab(self, index: int) -> None:
        if index < 0 or index >= self._stack.count():
            return
        previous = self._stack.currentIndex()
        if previous == index:
            self._on_sub_tab_shown(index)
            return
        self._on_sub_tab_hidden(previous)
        self._stack.setCurrentIndex(index)
        button = self._sub_group.button(index)
        if button is not None:
            button.setChecked(True)
        self._on_sub_tab_shown(index)

    def _on_sub_tab_shown(self, index: int) -> None:
        if index == self.SUBTAB_PICO:
            self._flash.refresh_devices()
        elif index == self.SUBTAB_PRO_MICRO:
            self._pro_micro_flash.on_tab_shown()
        elif index == self.SUBTAB_THROTTLE:
            self._throttle.on_tab_shown()

    def _on_sub_tab_hidden(self, index: int) -> None:
        if index == self.SUBTAB_PRO_MICRO:
            self._pro_micro_flash.on_tab_hidden()
        elif index == self.SUBTAB_THROTTLE:
            self._throttle.on_tab_hidden()

    def on_tab_shown(self) -> None:
        self._on_sub_tab_shown(self._stack.currentIndex())

    def on_tab_hidden(self) -> None:
        self._on_sub_tab_hidden(self._stack.currentIndex())

    def retranslate_ui(self) -> None:
        self._btn_pico.setText(tr("firmware_flash.tab_pico"))
        self._btn_pro_micro.setText(tr("firmware_flash.tab_pro_micro"))
        self._btn_throttle.setText(tr("firmware_flash.tab_throttle"))
        self._flash.retranslate_ui()
        self._pro_micro_flash.retranslate_ui()
        self._throttle.retranslate_ui()

    def shutdown(self) -> None:
        self._pro_micro_flash.shutdown()
        self._throttle.shutdown()
        self._flash.shutdown()
