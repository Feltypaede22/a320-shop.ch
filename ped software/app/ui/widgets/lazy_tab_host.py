"""Platzhalter-Widget — Tab-Inhalt erst beim ersten Öffnen erstellen."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget


class LazyTabHost(QWidget):
    loaded = Signal(object)

    def __init__(
        self,
        factory: Callable[[], QWidget],
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._factory = factory
        self._widget: QWidget | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

    @property
    def is_loaded(self) -> bool:
        return self._widget is not None

    @property
    def widget(self) -> QWidget | None:
        return self._widget

    def ensure_loaded(self) -> QWidget:
        if self._widget is None:
            self._widget = self._factory()
            self.layout().addWidget(self._widget)
            self.loaded.emit(self._widget)
        return self._widget
