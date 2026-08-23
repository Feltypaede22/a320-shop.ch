"""Einfaches i18n fuer SkyPanel (DE / EN)."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, Signal


class Translator(QObject):
    language_changed = Signal()

    _instance: Translator | None = None

    def __init__(self) -> None:
        super().__init__()
        self._language = "de"
        self._catalogs: dict[str, dict[str, str]] = {}
        self._load_catalogs()

    @classmethod
    def instance(cls) -> Translator:
        if cls._instance is None:
            cls._instance = Translator()
        return cls._instance

    @property
    def language(self) -> str:
        return self._language

    def set_language(self, language: str) -> None:
        normalized = self._normalize(language)
        if normalized == self._language:
            return
        self._language = normalized
        self.language_changed.emit()

    def apply_language(self, language: str) -> None:
        """Sprache setzen und UI immer neu aufbauen (z. B. aus Einstellungen)."""
        normalized = self._normalize(language)
        self._language = normalized
        self.language_changed.emit()

    @staticmethod
    def _normalize(language: str) -> str:
        return "en" if str(language).lower().startswith("en") else "de"

    def tr(self, key: str, **kwargs: object) -> str:
        catalog = self._catalogs.get(self._language, {})
        text = catalog.get(key, self._catalogs.get("de", {}).get(key, key))
        if kwargs:
            try:
                return text.format(**kwargs)
            except (KeyError, ValueError):
                return text
        return text

    def _load_catalogs(self) -> None:
        locales_dir = Path(__file__).resolve().parent / "locales"
        for path in locales_dir.glob("*.json"):
            language = path.stem
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                self._catalogs[language] = {str(k): str(v) for k, v in data.items()}


def tr(key: str, **kwargs: object) -> str:
    return Translator.instance().tr(key, **kwargs)
