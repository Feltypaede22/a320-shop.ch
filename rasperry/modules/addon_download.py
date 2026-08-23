"""
MSFS Add-on Download-Worker (Pi): ZIP per HTTP → ~/flusi_downloads entpacken.

Läuft in QThread — GUI bleibt responsiv.
"""

from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from PySide6.QtCore import QThread, Signal


def default_download_dir() -> Path:
    return Path.home() / "flusi_downloads"


class AddonDownloadWorker(QThread):
    """Background: Download ZIP → entpacken → ZIP löschen."""

    log = Signal(str)
    progress = Signal(int)  # 0–100
    finished_ok = Signal(str)  # Zielordner
    failed = Signal(str)

    def __init__(self, url: str, dest_dir: Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self.url = (url or "").strip()
        self.dest_dir = Path(dest_dir) if dest_dir else default_download_dir()
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 — an GUI melden
            self.failed.emit(str(exc))

    def _run(self) -> None:
        if not self.url.startswith(("http://", "https://")):
            self.failed.emit("Ungültige URL — http:// oder https:// erforderlich.")
            return

        self.dest_dir.mkdir(parents=True, exist_ok=True)
        self.log.emit(f"Zielordner: {self.dest_dir}")
        self.log.emit(f"Download: {self.url}")

        tmp_zip: Path | None = None
        try:
            tmp_zip = self._download_zip()
            if self._cancel:
                self.failed.emit("Abgebrochen.")
                return
            extracted = self._extract_zip(tmp_zip)
            self.log.emit("Temporäre ZIP wird gelöscht …")
            tmp_zip.unlink(missing_ok=True)
            tmp_zip = None
            self.progress.emit(100)
            self.log.emit(f"Fertig — entpackt nach: {extracted}")
            self.finished_ok.emit(str(extracted))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if tmp_zip is not None and tmp_zip.exists():
                try:
                    tmp_zip.unlink()
                except OSError:
                    pass

    def _download_zip(self) -> Path:
        self.log.emit("Verbindung …")
        with requests.get(self.url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            name = self._filename_from_response(resp)
            fd, tmp_name = tempfile.mkstemp(suffix=".zip", prefix="msfs_addon_")
            os.close(fd)
            tmp_path = Path(tmp_name)

            downloaded = 0
            chunk = 256 * 1024
            self.log.emit(f"Speichere temporär: {tmp_path.name}")
            with tmp_path.open("wb") as out:
                for block in resp.iter_content(chunk_size=chunk):
                    if self._cancel:
                        break
                    if not block:
                        continue
                    out.write(block)
                    downloaded += len(block)
                    if total > 0:
                        pct = min(99, int(downloaded * 100 / total))
                        self.progress.emit(pct)
                        if downloaded == len(block) or downloaded % (2 * 1024 * 1024) < chunk:
                            mb = downloaded / (1024 * 1024)
                            total_mb = total / (1024 * 1024)
                            self.log.emit(f"Download: {mb:.1f} / {total_mb:.1f} MB ({pct}%)")
                    else:
                        mb = downloaded / (1024 * 1024)
                        if int(mb) % 5 == 0:
                            self.log.emit(f"Download: {mb:.1f} MB …")

            if self._cancel:
                tmp_path.unlink(missing_ok=True)
                raise RuntimeError("Download abgebrochen.")

            # Sinnvollen Namen merken (für Log); Datei bleibt tmp
            self.log.emit(f"Download fertig ({downloaded / (1024 * 1024):.1f} MB) — {name}")
            self.progress.emit(100 if total else 50)
            return tmp_path

    def _filename_from_response(self, resp: requests.Response) -> str:
        cd = resp.headers.get("Content-Disposition") or ""
        if "filename=" in cd:
            part = cd.split("filename=", 1)[1].strip().strip('"').strip("'")
            if part:
                return Path(unquote(part)).name
        path = unquote(urlparse(self.url).path)
        name = Path(path).name
        if name.lower().endswith(".zip"):
            return name
        return "addon.zip"

    def _extract_zip(self, zip_path: Path) -> Path:
        self.log.emit("Entpacken …")
        self.progress.emit(85)
        if not zipfile.is_zipfile(zip_path):
            raise RuntimeError("Datei ist kein gültiges ZIP-Archiv.")

        with zipfile.ZipFile(zip_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise RuntimeError(f"ZIP beschädigt (erste fehlerhafte Datei: {bad})")
            members = zf.namelist()
            self.log.emit(f"{len(members)} Dateien im Archiv")
            zf.extractall(self.dest_dir)

        self.progress.emit(95)
        top_dirs = {
            Path(m).parts[0]
            for m in members
            if m and Path(m).parts
        }
        if len(top_dirs) == 1:
            only = next(iter(top_dirs))
            target = self.dest_dir / only
            if target.is_dir():
                return target
        return self.dest_dir
