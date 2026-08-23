"""Auto-Dimming / Nachtmodus für das Tür-Display (Burn-In / Strom)."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QWidget


class NightOverlay(QWidget):
    """Halbtransparentes schwarzes Overlay über dem Hauptfenster."""

    touched = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("NightOverlay")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setStyleSheet("background-color: rgba(0, 0, 0, 165);")
        self.hide()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.touched.emit()
        super().mousePressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        super().resizeEvent(event)


class NightModeManager(QObject):
    """
    Alle 60 s Uhrzeit prüfen.
    23:00–06:00 + Flug inaktiv → Nachtmodus (Overlay).
    Touch weckt 30 s Vollhelligkeit.
    """

    night_changed = Signal(bool)

    def __init__(
        self,
        window: QWidget,
        is_flight_active: Callable[[], bool],
        night_start_hour: int = 23,
        night_end_hour: int = 6,
        wake_seconds: int = 30,
        check_interval_ms: int = 60_000,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._window = window
        self._is_flight_active = is_flight_active
        self._night_start = night_start_hour
        self._night_end = night_end_hour
        self._wake_ms = max(5, wake_seconds) * 1000
        self._active = False
        self._wake_hold = False

        self._overlay = NightOverlay(window)
        self._overlay.touched.connect(self.wake_temporarily)
        self._overlay.hide()

        self._check_timer = QTimer(self)
        self._check_timer.setInterval(check_interval_ms)
        self._check_timer.timeout.connect(self.evaluate)

        self._wake_timer = QTimer(self)
        self._wake_timer.setSingleShot(True)
        self._wake_timer.timeout.connect(self._end_wake)

    def start(self) -> None:
        self._check_timer.start()
        QTimer.singleShot(800, self.evaluate)

    def stop(self) -> None:
        self._check_timer.stop()
        self._wake_timer.stop()
        self._set_night(False)

    def note_activity(self) -> None:
        """Touch/Maus außerhalb des Overlays – weckt ebenfalls."""
        if self._should_be_night() or self._active:
            self.wake_temporarily()

    def wake_temporarily(self) -> None:
        self._wake_hold = True
        self._set_night(False)
        self._wake_timer.start(self._wake_ms)

    def evaluate(self) -> None:
        if self._wake_hold:
            return
        self._set_night(self._should_be_night())

    def _end_wake(self) -> None:
        self._wake_hold = False
        self.evaluate()

    def _should_be_night(self) -> bool:
        hour = datetime.now().hour
        in_window = hour >= self._night_start or hour < self._night_end
        if not in_window:
            return False
        try:
            if self._is_flight_active():
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    def _set_night(self, enabled: bool) -> None:
        if enabled == self._active:
            if enabled:
                self._overlay.raise_()
                self._overlay.setGeometry(self._window.rect())
            return
        self._active = enabled
        if enabled:
            self._overlay.setGeometry(self._window.rect())
            self._overlay.show()
            self._overlay.raise_()
            self._dim_backlight(True)
        else:
            self._overlay.hide()
            self._dim_backlight(False)
        self.night_changed.emit(enabled)

    @staticmethod
    def _dim_backlight(dim: bool) -> None:
        """Optional: Pi-Backlight absenken (Fallback: no-op auf Windows)."""
        path = "/sys/class/backlight"
        try:
            from pathlib import Path

            roots = list(Path(path).glob("*"))
            if not roots:
                return
            bl = roots[0]
            max_path = bl / "max_brightness"
            cur_path = bl / "brightness"
            if not max_path.exists() or not cur_path.exists():
                return
            max_v = int(max_path.read_text().strip())
            target = max(1, max_v // 8) if dim else max_v
            cur_path.write_text(str(target), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
