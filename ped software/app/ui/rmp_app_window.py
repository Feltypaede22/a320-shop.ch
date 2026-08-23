"""Eigenständiges Fenix RMP Fenster mit Sidebar (CPT / F/O)."""
from __future__ import annotations

import os
import time

from collections.abc import Callable

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction, QCloseEvent, QContextMenuEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.rmp_companion import (
    clear_gui_running,
    clear_open_request,
    mark_gui_running,
    read_fenix_control_status,
    read_open_request,
    write_rmp_status,
)
from app.services.rmp_fenix_bridge import RmpBridgeState, RmpFenixBridge
from app.services.rmp_lvars import DEFAULT_RMP_SLOT, RMP_PROFILES
from app.services.settings_manager import SettingsManager
from app.services.sim_session import SimSession
from app.services.tcas_fenix_bridge import TcasBridgeState, TcasFenixBridge
from app.ui.widgets.rmp_panel_canvas import RmpPanelCanvas
from app.ui.widgets.tcas_panel_canvas import TcasPanelCanvas


class RmpAppWindow(QWidget):
    _RMP_SLOTS = ("captain", "fo")
    _TCAS_SLOT = "tcas"
    _SIDEBAR_KEYS = ("captain", "fo", "tcas")

    def __init__(
        self,
        bridge: RmpFenixBridge,
        settings: SettingsManager,
        *,
        tcas_bridge: TcasFenixBridge | None = None,
        fenix_status: Callable[[], tuple[bool, bool]] | None = None,
        sim_session: SimSession | None = None,
        embedded: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._embedded = embedded
        self._bridge = bridge
        self._tcas_bridge = tcas_bridge or TcasFenixBridge(settings=settings, parent=self)
        self._settings = settings
        self._fenix_status = fenix_status
        self._sim_session = sim_session
        self._locked = False
        self._always_on_top = settings.rmp_always_on_top
        self._drag_pos = None
        self._nav_buttons: list[QPushButton] = []
        self._panels: dict[str, RmpPanelCanvas] = {}
        self._current_view = DEFAULT_RMP_SLOT

        self.setWindowTitle(tr("rmp.app_title"))
        self.setMinimumSize(980, 680)
        self.resize(980, 680)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background-color: #1a1f26;")

        sidebar = self._build_sidebar()
        self._stack = QStackedWidget()
        for slot in self._RMP_SLOTS:
            panel = RmpPanelCanvas()
            panel.channel_clicked.connect(self._on_channel)
            panel.xfer_clicked.connect(self._bridge.xfer)
            panel.power_toggled.connect(self._bridge.set_power)
            panel.encoder_nudge.connect(self._bridge.nudge_encoder)
            self._panels[slot] = panel
            self._stack.addWidget(panel)

        self._tcas_panel = TcasPanelCanvas()
        self._tcas_panel.button_clicked.connect(self._tcas_bridge.press_button)
        self._stack.addWidget(self._tcas_panel)

        self._slot_title = QLabel()
        self._slot_title.setObjectName("cardTitle")
        self._status_banner = self._build_status_banner()
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5; font-size: 11px;")

        content = QVBoxLayout()
        content.setContentsMargins(12, 12, 12, 0)
        content.setSpacing(8)
        content.addWidget(self._status_banner)
        content.addWidget(self._slot_title)
        content.addWidget(self._stack, stretch=1)
        content.addWidget(self._hint)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(sidebar)
        body.addLayout(content, stretch=1)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(body, stretch=1)
        root.addWidget(self._build_status_footer())

        self._bridge.state_changed.connect(self._on_rmp_state)
        self._tcas_bridge.state_changed.connect(self._on_tcas_state)
        if self._sim_session is not None:
            self._sim_session.state_changed.connect(self._on_sim_session_state)

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

        self._apply_window_flags(show_after=False)
        self.retranslate_ui()
        self._show_slot(DEFAULT_RMP_SLOT)
        if not self._embedded:
            mark_gui_running(os.getpid())
        self._apply_status()

    def _build_status_banner(self) -> QFrame:
        banner = QFrame()
        banner.setObjectName("card")
        banner.setStyleSheet(
            "QFrame#card { background-color: #151d27; border: 1px solid #243040; "
            "border-radius: 10px; padding: 4px; }"
        )
        layout = QHBoxLayout(banner)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(16)

        self._msfs_title = QLabel()
        self._msfs_title.setStyleSheet("color: #8aa0b5; font-size: 11px; font-weight: 600;")
        self._msfs_dot = QLabel("●")
        self._msfs_dot.setFixedWidth(16)
        self._msfs_label = QLabel()
        self._msfs_label.setObjectName("rmpStatus")
        self._msfs_label.setWordWrap(True)

        self._fenix_title = QLabel()
        self._fenix_title.setStyleSheet("color: #8aa0b5; font-size: 11px; font-weight: 600;")
        self._fenix_dot = QLabel("●")
        self._fenix_dot.setFixedWidth(16)
        self._fenix_label = QLabel()
        self._fenix_label.setObjectName("rmpStatus")
        self._fenix_label.setWordWrap(True)

        msfs_box = QVBoxLayout()
        msfs_box.setSpacing(4)
        msfs_box.addWidget(self._msfs_title)
        msfs_row = QHBoxLayout()
        msfs_row.addWidget(self._msfs_dot)
        msfs_row.addWidget(self._msfs_label, stretch=1)
        msfs_box.addLayout(msfs_row)

        fenix_box = QVBoxLayout()
        fenix_box.setSpacing(4)
        fenix_box.addWidget(self._fenix_title)
        fenix_row = QHBoxLayout()
        fenix_row.addWidget(self._fenix_dot)
        fenix_row.addWidget(self._fenix_label, stretch=1)
        fenix_box.addLayout(fenix_row)

        self._detail_label = QLabel()
        self._detail_label.setObjectName("rmpStatus")
        self._detail_label.setWordWrap(True)
        self._detail_label.setStyleSheet("color: #8aa0b5; font-size: 11px;")

        layout.addLayout(msfs_box, stretch=1)
        layout.addLayout(fenix_box, stretch=1)
        layout.addWidget(self._detail_label, stretch=2)
        return banner

    def _build_status_footer(self) -> QWidget:
        footer = QWidget()
        footer.setMinimumHeight(34)
        footer.setStyleSheet(
            "background-color: #111820; border-top: 1px solid #243040; padding: 6px;"
        )
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(12, 6, 12, 6)
        self._footer_label = QLabel()
        self._footer_label.setObjectName("rmpStatus")
        self._footer_label.setStyleSheet("color: #8aa0b5; font-size: 11px;")
        layout.addWidget(self._footer_label)
        layout.addStretch()
        return footer

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(200)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 18, 14, 18)
        layout.setSpacing(8)

        title = QLabel()
        title.setObjectName("appTitle")
        title.setText(tr("rmp.sidebar_title"))
        layout.addWidget(title)
        layout.addSpacing(12)

        for slot in self._SIDEBAR_KEYS:
            button = QPushButton()
            button.setObjectName("navButton")
            button.setProperty("navKey", slot)
            button.setProperty("active", False)
            button.clicked.connect(
                lambda _checked=False, s=slot: self._show_slot(s)
            )
            self._nav_buttons.append(button)
            layout.addWidget(button)

        layout.addStretch()
        return sidebar

    def _show_slot(self, slot: str) -> None:
        if slot == self._TCAS_SLOT:
            self._current_view = slot
            self._stack.setCurrentWidget(self._tcas_panel)
            self._slot_title.setText(tr("nav.tcas"))
            self._tcas_panel.apply_state(self._tcas_bridge.state)
        else:
            if slot not in self._panels:
                slot = DEFAULT_RMP_SLOT
            self._current_view = slot
            self._bridge.set_slot(slot)
            self._stack.setCurrentWidget(self._panels[slot])
            self._slot_title.setText(tr(RMP_PROFILES[slot].title_key))
            self._panels[slot].apply_state(self._bridge.state)

        for button in self._nav_buttons:
            active = button.property("navKey") == self._current_view
            button.setProperty("active", active)
            button.style().unpolish(button)
            button.style().polish(button)
        self._apply_status()

    def show_tcas(self) -> None:
        self._show_slot(self._TCAS_SLOT)

    def show_rmp(self, slot: str | None = None) -> None:
        self._show_slot(slot or self._bridge.slot)

    @property
    def _panel(self) -> RmpPanelCanvas:
        slot = self._bridge.slot
        return self._panels.get(slot, self._panels[DEFAULT_RMP_SLOT])

    def _on_channel(self, key: str) -> None:
        self._bridge.pulse_channel(key)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("rmp.app_title"))
        labels = {
            "captain": tr(RMP_PROFILES["captain"].title_key),
            "fo": tr(RMP_PROFILES["fo"].title_key),
            "tcas": tr("nav.tcas"),
        }
        for key, button in zip(self._SIDEBAR_KEYS, self._nav_buttons, strict=True):
            button.setText(labels[key])
        if self._current_view == self._TCAS_SLOT:
            self._slot_title.setText(tr("nav.tcas"))
        else:
            self._slot_title.setText(tr(RMP_PROFILES[self._bridge.slot].title_key))
        self._msfs_title.setText(tr("rmp.status_msfs"))
        self._fenix_title.setText(tr("rmp.status_fenix"))
        for panel in self._panels.values():
            panel.retranslate_ui()
        self._tcas_panel.retranslate_ui()
        self._hint.setText(tr("rmp.app_hint"))
        self._apply_status()

    def shutdown(self) -> None:
        self._status_timer.stop()
        self._tcas_bridge.stop()
        self._bridge.stop()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not self._bridge.is_running and not self._tcas_bridge.is_running:
                break
            time.sleep(0.05)
        if not self._embedded:
            clear_gui_running()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._bridge.is_running:
            self._bridge.start()
        if not self._tcas_bridge.is_running:
            self._tcas_bridge.start()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._embedded:
            event.ignore()
            self.hide()
            return
        self.shutdown()
        super().closeEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        top_action = QAction(tr("rmp.menu_always_on_top"), self)
        top_action.setCheckable(True)
        top_action.setChecked(self._always_on_top)
        top_action.triggered.connect(self._toggle_always_on_top)
        lock_action = QAction(tr("rmp.menu_lock"), self)
        lock_action.setCheckable(True)
        lock_action.setChecked(self._locked)
        lock_action.triggered.connect(self._toggle_lock)
        menu.addAction(top_action)
        menu.addAction(lock_action)
        menu.exec(event.globalPos())

    def mousePressEvent(self, event) -> None:
        if self._locked or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if event.position().y() > 40:
            super().mousePressEvent(event)
            return
        self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._locked or self._drag_pos is None:
            super().mouseMoveEvent(event)
            return
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def _toggle_always_on_top(self, checked: bool) -> None:
        self._always_on_top = checked
        self._settings.set_rmp_always_on_top(checked)
        self._apply_window_flags()

    def _toggle_lock(self, checked: bool) -> None:
        self._locked = checked
        self._apply_window_flags()

    def _apply_window_flags(self, *, show_after: bool = True) -> None:
        flags = Qt.WindowType.Window
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self._locked:
            flags |= Qt.WindowType.FramelessWindowHint
        else:
            flags |= Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowMinimizeButtonHint
        self.setWindowFlags(flags)
        if show_after and self.isVisible():
            self.show()

    def _poll_open_request(self) -> None:
        if self._embedded:
            return
        slot = read_open_request()
        if not slot:
            return
        clear_open_request()
        if slot == self._TCAS_SLOT:
            self.show_tcas()
        elif slot in self._RMP_SLOTS:
            self.show_rmp(slot)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_rmp_state(self, state: RmpBridgeState) -> None:
        panel = self._panels.get(state.slot)
        if panel is not None:
            panel.apply_state(state)
        if self._current_view != self._TCAS_SLOT:
            self._apply_status(state)

    def _on_tcas_state(self, state: TcasBridgeState) -> None:
        self._tcas_panel.apply_state(state)
        if self._current_view == self._TCAS_SLOT:
            self._apply_status(state)

    def _on_sim_session_state(self, _connected: bool, _message: str) -> None:
        self._apply_status()

    def _refresh_status(self) -> None:
        self._poll_open_request()
        self._apply_status()

    def _msfs_connected(self, state: RmpBridgeState | TcasBridgeState) -> bool:
        if state.running and state.msfs_connected:
            return True
        if self._sim_session is not None and self._sim_session.is_connected:
            return True
        return False

    def _apply_status(self, state: RmpBridgeState | TcasBridgeState | None = None) -> None:
        if state is None:
            state = (
                self._tcas_bridge.state
                if self._current_view == self._TCAS_SLOT
                else self._bridge.state
            )
        msfs_ok = self._msfs_connected(state)
        if self._current_view == self._TCAS_SLOT:
            tcas_state = state if isinstance(state, TcasBridgeState) else self._tcas_bridge.state
            lvars_ready = msfs_ok and tcas_state.squawk_text.strip() != ""
        else:
            rmp_state = state if isinstance(state, RmpBridgeState) else self._bridge.state
            lvars_ready = msfs_ok and (
                rmp_state.message.startswith("Verbunden")
                or (
                    (rmp_state.active_text or "").strip("- ") != ""
                    and not (rmp_state.active_text or "").startswith("---")
                )
            )
            state = rmp_state

        if msfs_ok:
            self._set_status_row(
                self._msfs_dot,
                self._msfs_label,
                ok=True,
                text=tr("rmp.msfs_connected"),
            )
        elif state.running:
            self._set_status_row(
                self._msfs_dot,
                self._msfs_label,
                ok=False,
                warn=True,
                text=state.message or tr("rmp.connecting"),
            )
        elif self._sim_session is not None and self._sim_session.message:
            self._set_status_row(
                self._msfs_dot,
                self._msfs_label,
                ok=False,
                warn=True,
                text=self._sim_session.message,
            )
        else:
            self._set_status_row(
                self._msfs_dot,
                self._msfs_label,
                ok=False,
                text=tr("rmp.stopped"),
            )

        companion = read_fenix_control_status(max_age_sec=45.0)
        fenix_ok = False
        fenix_msfs = False
        if self._fenix_status is not None:
            fenix_ok, fenix_msfs = self._fenix_status()
        elif companion:
            fenix_ok = bool(companion.get("fenix_connect"))
            fenix_msfs = bool(companion.get("msfs_connected"))

        if fenix_ok:
            self._set_status_row(
                self._fenix_dot,
                self._fenix_label,
                ok=True,
                text=(
                    tr("rmp.fenix_connected")
                    if fenix_msfs
                    else tr("rmp.fenix_serial_only")
                ),
            )
        elif msfs_ok:
            self._set_status_row(
                self._fenix_dot,
                self._fenix_label,
                ok=True,
                text=tr("rmp.sim_only"),
            )
        elif companion:
            self._set_status_row(
                self._fenix_dot,
                self._fenix_label,
                ok=False,
                warn=True,
                text=tr("rmp.fenix_offline"),
            )
        else:
            self._set_status_row(
                self._fenix_dot,
                self._fenix_label,
                ok=False,
                text=tr("rmp.fenix_optional"),
            )

        if lvars_ready:
            if self._current_view == self._TCAS_SLOT:
                detail = tr("tcas.detail_ready")
            else:
                detail = tr(
                    "rmp.detail_ready",
                    slot=tr(state.slot_title or RMP_PROFILES[state.slot].title_key),
                )
        elif msfs_ok:
            detail = state.message or tr("rmp.detail_loading")
        else:
            detail = tr("rmp.detail_waiting_msfs")
        self._detail_label.setText(detail)
        self._footer_label.setText(detail)

        write_rmp_status(
            msfs_connected=msfs_ok,
            lvars_ready=lvars_ready,
            message=state.message,
            slot=getattr(state, "slot", self._current_view),
        )

    def _set_status_row(
        self,
        dot: QLabel,
        label: QLabel,
        *,
        ok: bool,
        text: str,
        warn: bool = False,
    ) -> None:
        if ok:
            dot.setStyleSheet("color: #3dd68c; font-size: 16px; font-weight: 700;")
            label.setProperty("ok", True)
            label.setStyleSheet("color: #3dd68c; font-size: 12px; font-weight: 600;")
        elif warn:
            dot.setStyleSheet("color: #f5b942; font-size: 16px; font-weight: 700;")
            label.setProperty("ok", False)
            label.setStyleSheet("color: #f5b942; font-size: 12px; font-weight: 600;")
        else:
            dot.setStyleSheet("color: #7b8794; font-size: 16px; font-weight: 700;")
            label.setProperty("ok", False)
            label.setStyleSheet("color: #7b8794; font-size: 12px; font-weight: 600;")
        label.setText(text)
        label.style().unpolish(label)
        label.style().polish(label)
