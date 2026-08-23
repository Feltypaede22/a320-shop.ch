"""Sidebar-Navigation: Gruppen, Badges, Shortcuts, letzter Reiter."""

from __future__ import annotations

from dataclasses import dataclass
import time

from PySide6.QtCore import QObject, QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from app.i18n.translator import tr
from app.services.settings_manager import SettingsManager


@dataclass(frozen=True)
class NavEntry:
    key: str
    page_index: int
    group_key: str | None = None


PAGE_VERBINDUNG = 1
PAGE_MCDU = 6
PAGE_LIVE_LOG = 7
PAGE_SOUND = 8
PAGE_SERIAL_DIAG = 9
PAGE_HARDWARE_DIAG = 10
PAGE_OHP_DIAG = 11
PAGE_ATC_COMMANDS = 13
PAGE_LVAR_EDITOR = 14

# Reihenfolge wie in der Hauptnavigation gewünscht.
NAV_ENTRIES: tuple[NavEntry, ...] = (
    NavEntry("nav.fenix_connect", PAGE_VERBINDUNG, "nav.group.system"),
    NavEntry("nav.sound", PAGE_SOUND, "nav.group.sim"),
    NavEntry("nav.atc_commands", PAGE_ATC_COMMANDS, "nav.group.sim"),
    NavEntry("nav.mcdu", PAGE_MCDU, "nav.group.hardware"),
    NavEntry("nav.live_log", PAGE_LIVE_LOG, "nav.group.system"),
    NavEntry("nav.serial_diag", PAGE_SERIAL_DIAG, "nav.group.system"),
    NavEntry("nav.hw_diag", PAGE_HARDWARE_DIAG, "nav.group.hardware"),
    NavEntry("nav.ohp_diag", PAGE_OHP_DIAG, "nav.group.hardware"),
    NavEntry("nav.lvar_editor", PAGE_LVAR_EDITOR, "nav.group.hardware"),
)
NAV_INPUT_ACCEPT_WINDOW_SECONDS = 1.5
NAV_STARTUP_LOCK_MS = 3000


class NavigationController(QObject):
    def __init__(
        self,
        settings: SettingsManager,
        sidebar_layout: QVBoxLayout,
        *,
        on_navigate,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._layout = sidebar_layout
        self._on_navigate = on_navigate
        self._buttons: dict[int, QPushButton] = {}
        self._badges: dict[int, QLabel] = {}
        self._current_index = -1
        self._warning_pages: set[int] = set()
        self._last_user_input_at = 0.0
        self._armed_button_index: int | None = None
        self._last_button_press_at = 0.0
        self._nav_locked = True

    @property
    def buttons(self) -> list[QPushButton]:
        return list(self._buttons.values())

    def build(self, host: QWidget) -> None:
        host.installEventFilter(self)
        last_group: str | None = None
        for entry in NAV_ENTRIES:
            if entry.group_key and entry.group_key != last_group:
                group_label = QLabel()
                group_label.setObjectName("navGroupLabel")
                group_label.setProperty("navGroupKey", entry.group_key)
                group_label.setStyleSheet(
                    "color: #6e7681; font-size: 11px; font-weight: 600; "
                    "text-transform: uppercase; margin-top: 10px; margin-bottom: 2px;"
                )
                self._layout.addWidget(group_label)
                last_group = entry.group_key

            row = QWidget()
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(0)

            button = QPushButton()
            button.setProperty("navKey", entry.key)
            button.setProperty("navIndex", entry.page_index)
            button.setObjectName("navButton")
            button.setProperty("active", False)
            button.setAutoDefault(False)
            button.setDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.installEventFilter(self)
            button.clicked.connect(
                lambda _checked=False, idx=entry.page_index, key=entry.key: self._on_button_nav(idx, key)
            )
            self._buttons[entry.page_index] = button

            badge = QLabel("")
            badge.setObjectName("navBadge")
            badge.setStyleSheet("color: #f0ad4e; font-size: 11px; padding-left: 8px;")
            badge.hide()
            self._badges[entry.page_index] = badge

            row_layout.addWidget(button)
            row_layout.addWidget(badge)
            self._layout.addWidget(row)

        for slot, entry in enumerate(NAV_ENTRIES, start=1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{slot}"), host)
            shortcut.activated.connect(
                lambda idx=entry.page_index, slot_num=slot: self._on_shortcut_nav(idx, slot_num)
            )

        self._set_navigation_enabled(False)
        # Navigation SOFORT freigeben (kein Startup-Lock).
        self._unlock_navigation_after_startup()

    def _set_navigation_enabled(self, enabled: bool) -> None:
        for button in self._buttons.values():
            button.setEnabled(enabled)

    def _set_navigation_enabled_immediate(self, enabled: bool) -> None:
        """Navigation sofort aktivieren ohne Verzögerung."""
        self._nav_locked = not enabled
        for button in self._buttons.values():
            button.setEnabled(enabled)

    def _unlock_navigation_after_startup(self) -> None:
        self._nav_locked = False
        self._set_navigation_enabled(True)
        try:
            from app.services.app_runtime import debug_event

            debug_event("ui.navigation.unlocked", delay_ms=NAV_STARTUP_LOCK_MS)
        except Exception:
            pass

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.spontaneous()
            and event.type() == QEvent.Type.MouseButtonPress
            and isinstance(watched, QPushButton)
            and watched.objectName() == "navButton"
        ):
            nav_index = watched.property("navIndex")
            try:
                self._armed_button_index = int(nav_index)
            except (TypeError, ValueError):
                self._armed_button_index = None
            self._last_button_press_at = time.monotonic()
        if event.spontaneous() and event.type() in {
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.KeyPress,
            QEvent.Type.ShortcutOverride,
        }:
            self._last_user_input_at = time.monotonic()
        return super().eventFilter(watched, event)

    def _has_recent_user_input(self) -> bool:
        return (time.monotonic() - self._last_user_input_at) <= NAV_INPUT_ACCEPT_WINDOW_SECONDS

    def _on_button_nav(self, index: int, key: str) -> None:
        #region debug-point main-crash-audit-button-nav
        try:
            from app.services.app_runtime import debug_event

            debug_event("ui.navigation.button_nav", index=int(index), key=str(key))
        except Exception:
            pass
        #endregion debug-point main-crash-audit-button-nav
        if self._nav_locked:
            try:
                from app.services.app_runtime import debug_event

                debug_event("ui.navigation.button_nav.ignored", index=int(index), key=str(key), reason="startup_lock")
            except Exception:
                pass
            return
        armed = (
            self._armed_button_index == int(index)
            and (time.monotonic() - self._last_button_press_at) <= NAV_INPUT_ACCEPT_WINDOW_SECONDS
        )
        self._armed_button_index = None
        if not armed:
            try:
                from app.services.app_runtime import debug_event

                debug_event("ui.navigation.button_nav.ignored", index=int(index), key=str(key))
            except Exception:
                pass
            return
        self.show_page(index)

    def _on_shortcut_nav(self, index: int, slot_num: int) -> None:
        #region debug-point main-crash-audit-shortcut-nav
        try:
            from app.services.app_runtime import debug_event

            debug_event("ui.navigation.shortcut_nav", index=int(index), slot=int(slot_num))
        except Exception:
            pass
        #endregion debug-point main-crash-audit-shortcut-nav
        if self._nav_locked:
            try:
                from app.services.app_runtime import debug_event

                debug_event("ui.navigation.shortcut_nav.ignored", index=int(index), slot=int(slot_num), reason="startup_lock")
            except Exception:
                pass
            return
        if not self._has_recent_user_input():
            try:
                from app.services.app_runtime import debug_event

                debug_event("ui.navigation.shortcut_nav.ignored", index=int(index), slot=int(slot_num))
            except Exception:
                pass
            return
        self.show_page(index)

    def retranslate(self) -> None:
        for child_index in range(self._layout.count()):
            item = self._layout.itemAt(child_index)
            widget = item.widget() if item else None
            if isinstance(widget, QLabel) and widget.property("navGroupKey"):
                widget.setText(tr(str(widget.property("navGroupKey"))))
        for entry in NAV_ENTRIES:
            button = self._buttons.get(entry.page_index)
            if button:
                button.setText(tr(entry.key))
        self._update_badges()

    def initial_page_index(self) -> int:
        return PAGE_VERBINDUNG

    def show_page(self, index: int) -> None:
        #region debug-point main-crash-audit-show-page-source
        try:
            from app.services.app_runtime import debug_event

            sender = self.sender()
            debug_event(
                "ui.navigation.show_page",
                index=int(index),
                current=int(self._current_index),
                sender_type=type(sender).__name__ if sender is not None else "",
                sender_name=sender.objectName() if sender is not None and hasattr(sender, "objectName") else "",
            )
        except Exception:
            pass
        #endregion debug-point main-crash-audit-show-page-source
        self._on_navigate(index)

    def set_active(self, index: int) -> None:
        #region debug-point main-crash-audit-set-active
        try:
            from app.services.app_runtime import debug_event

            debug_event("ui.navigation.set_active", index=int(index), previous=int(self._current_index))
        except Exception:
            pass
        #endregion debug-point main-crash-audit-set-active
        self._current_index = index
        if index in self._buttons:
            self._settings.set_last_nav_index(index)
        for page_index, button in self._buttons.items():
            button.setProperty("active", page_index == index)
            button.style().unpolish(button)
            button.style().polish(button)

    def set_page_warning(self, page_index: int, message: str | None) -> None:
        badge = self._badges.get(page_index)
        if badge is None:
            return
        if message:
            self._warning_pages.add(page_index)
            badge.setText(f"⚠ {message}")
            badge.show()
        else:
            self._warning_pages.discard(page_index)
            badge.hide()

    def _update_badges(self) -> None:
        for page_index in list(self._warning_pages):
            badge = self._badges.get(page_index)
            if badge and badge.isVisible():
                text = badge.text()
                if text.startswith("⚠ "):
                    badge.setText(f"⚠ {text[2:]}")

    def warning_count(self) -> int:
        return len(self._warning_pages)
