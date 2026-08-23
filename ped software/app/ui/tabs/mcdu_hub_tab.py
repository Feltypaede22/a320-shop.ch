from __future__ import annotations

from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.settings_manager import SettingsManager
from app.services.winwing_fcu_device import WinwingFcuDevice
from app.services.winwing_hid_device import WinwingHidDevice
from app.ui.tabs.autopilot_tab import AutopilotTab
from app.ui.tabs.efis_tab import EfisTab
from app.ui.tabs.mcdu_tab import McduTab


class McduHubTab(QWidget):
    """MCDU-Bereich mit Unterreitern MCDU | Autopilot | EFIS."""

    def __init__(
        self,
        settings: SettingsManager,
        fcu_device: WinwingFcuDevice,
        *,
        mcdu_device: WinwingHidDevice | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._mcdu = McduTab(settings, device=mcdu_device)
        self._autopilot = AutopilotTab(fcu_device)
        self._efis = EfisTab(fcu_device)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._mcdu)
        self._stack.addWidget(self._autopilot)
        self._stack.addWidget(self._efis)

        self._btn_mcdu = QPushButton()
        self._btn_autopilot = QPushButton()
        self._btn_efis = QPushButton()
        self._sub_buttons = (self._btn_mcdu, self._btn_autopilot, self._btn_efis)

        self._sub_group = QButtonGroup(self)
        self._sub_group.setExclusive(True)
        sub_nav = QHBoxLayout()
        sub_nav.setSpacing(8)
        for index, button in enumerate(self._sub_buttons):
            button.setObjectName("zoneTabButton")
            button.setCheckable(True)
            button.setMinimumWidth(100)
            button.setMinimumHeight(36)
            self._sub_group.addButton(button, index)
            button.clicked.connect(lambda _checked, idx=index: self._switch_sub_tab(idx))
            sub_nav.addWidget(button)
        sub_nav.addStretch()
        self._btn_mcdu.setChecked(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(sub_nav)
        layout.addWidget(self._stack, stretch=1)

        self.retranslate_ui()

    @property
    def mcdu(self) -> McduTab:
        return self._mcdu

    @property
    def autopilot(self) -> AutopilotTab:
        return self._autopilot

    @property
    def efis(self) -> EfisTab:
        return self._efis

    def _switch_sub_tab(self, index: int) -> None:
        if index < 0 or index >= self._stack.count():
            return
        self._stack.setCurrentIndex(index)
        self._on_sub_tab_shown(index)

    def _on_sub_tab_shown(self, index: int) -> None:
        if index == 0:
            self._mcdu.refresh_devices()
        elif index == 1:
            self._autopilot.refresh_devices()
        elif index == 2:
            self._efis._refresh_status()

    def on_tab_shown(self) -> None:
        self._on_sub_tab_shown(self._stack.currentIndex())

    def retranslate_ui(self) -> None:
        self._btn_mcdu.setText(tr("nav.mcdu"))
        self._btn_autopilot.setText(tr("nav.autopilot"))
        self._btn_efis.setText(tr("nav.efis"))
        self._mcdu.retranslate_ui()
        self._autopilot.retranslate_ui()
        self._efis.retranslate_ui()
