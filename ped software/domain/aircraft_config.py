from __future__ import annotations

from pathlib import Path
import time


class AircraftConfigService:
    """Kompakter Adapter für den externen LVAR-Editor."""

    def __init__(self, debug=None, i18n=None) -> None:
        self._debug = debug
        self._i18n = i18n
        self._root = Path(__file__).resolve().parents[1]
        self._aircraft_dir = self._root / "config" / "aircraft"
        self._aircraft_dir.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, Path] = {}
        self._last_index_at = 0.0

    def _refresh_index(self) -> None:
        now = time.monotonic()
        if now - self._last_index_at < 1.0 and self._index:
            return
        index: dict[str, Path] = {}
        candidates: list[Path] = []
        for direct in (self._aircraft_dir, self._root / "config", self._root):
            if not direct.exists():
                continue
            for path in direct.rglob("*.ini"):
                low = str(path).lower()
                if any(skip in low for skip in ("venv_fenix", ".cursor", ".git")):
                    continue
                candidates.append(path)
        for path in sorted(set(candidates)):
            key = path.stem.strip() or path.name
            if key in index:
                key = f"{key} — {path.parent.name}"
            index[key] = path
        if not index:
            default = self._aircraft_dir / "default.ini"
            if not default.exists():
                default.write_text(
                    "[GENERAL]\nButtonScheme=default\nPotModifier=1.0\n",
                    encoding="utf-8",
                )
            index["default"] = default
        self._index = index
        self._last_index_at = now

    def get_available_aircraft(self) -> list[str]:
        self._refresh_index()
        return list(self._index.keys())

    def load_active_aircraft(self) -> str:
        return self.get_available_aircraft()[0]

    def get_display_name(self, code: str) -> str:
        cleaned = str(code or "").strip()
        if not cleaned:
            return "default"
        self._refresh_index()
        if cleaned in self._index:
            return cleaned
        p = Path(cleaned)
        if p.exists():
            return p.stem
        return cleaned

    def get_aircraft_code(self, display: str) -> str:
        cleaned = str(display or "").strip() or "default"
        self._refresh_index()
        if cleaned in self._index:
            return str(self._index[cleaned])
        p = Path(cleaned)
        if p.exists():
            return str(p)
        return cleaned

    def resolve_aircraft_ini(self, code: str) -> str:
        cleaned = str(code or "").strip() or "default"
        as_path = Path(cleaned)
        if as_path.exists():
            return str(as_path)
        self._refresh_index()
        if cleaned in self._index:
            return str(self._index[cleaned])
        target = self._aircraft_dir / f"{cleaned}.ini"
        if not target.exists():
            target.write_text("[GENERAL]\nButtonScheme=default\nPotModifier=1.0\n", encoding="utf-8")
        return str(target)

