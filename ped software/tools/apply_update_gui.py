"""Crew Announcement GUI-Updater — Optik wie Inno-Welcome, robuste Installation."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# Vor PySide: giftige Qt-Pfade der Haupt-App entfernen (Import allein reicht nicht).
for _key in list(os.environ.keys()):
    _up = _key.upper()
    if _up.startswith(("QT_", "QML", "PYSIDE", "SHIBOKEN")) or _up in {
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONEXECUTABLE",
        "PYTHONNOUSERSITE",
        "TCL_LIBRARY",
        "TK_LIBRARY",
    }:
        os.environ.pop(_key, None)

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

APP_TITLE = "SkyPanel"
ACCENT = "#3d9be8"
TEXT = "#e8eef5"
MUTED = "#c5d4e2"
OK = "#3ecf8e"
ERR = "#ff8a8a"
CREATE_NO_WINDOW = 0x08000000
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
WIN_W, WIN_H = 840, 520


def _resource_path(*parts: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)


def _app_icon() -> QIcon:
    for candidate in (
        _resource_path("assets", "app.ico"),
        Path(sys.executable).resolve().parent / "assets" / "app.ico",
    ):
        if candidate.is_file():
            return QIcon(str(candidate))
    pm = QPixmap(64, 64)
    pm.fill(QColor(ACCENT))
    return QIcon(pm)


def _welcome_pixmap() -> QPixmap | None:
    """Genau das Inno-Welcome-Hintergrundbild."""
    for candidate in (
        _resource_path("assets", "welcome.bmp"),
        _resource_path("assets", "welcome-de.bmp"),
        _resource_path("installer", "welcome-de.bmp"),
        Path(__file__).resolve().parent.parent / "installer" / "welcome-de.bmp",
        Path(sys.executable).resolve().parent / "assets" / "welcome.bmp",
    ):
        if candidate.is_file():
            pm = QPixmap(str(candidate))
            if not pm.isNull():
                return pm
    # Fallback A320
    for candidate in (
        _resource_path("assets", "a320.png"),
        Path(sys.executable).resolve().parent / "resources" / "images" / "a320.png",
    ):
        if candidate.is_file():
            pm = QPixmap(str(candidate))
            if not pm.isNull():
                return pm
    return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x100000, False, int(pid))
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    except Exception:
        return False


def _wait_for_pid(pid: int, timeout_s: float = 60.0) -> None:
    if pid <= 0:
        time.sleep(0.6)
        return
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            time.sleep(0.4)
            return
        time.sleep(0.2)


def _run_hidden(cmd: list[str], *, timeout: float | None = None) -> int:
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    try:
        proc = subprocess.run(
            cmd,
            startupinfo=si,
            creationflags=CREATE_NO_WINDOW,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        return int(proc.returncode)
    except Exception:
        return 1


def _app_procs_running() -> bool:
    for image in ("SkyPanel.exe",):
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"],
                capture_output=True,
                text=True,
                timeout=8.0,
                creationflags=CREATE_NO_WINDOW,
            )
            text = (out.stdout or "").lower()
            if image.lower() in text and "pid" in text.replace(" ", ""):
                return True
            # Englisch/Deutsch: Zeile mit Image-Namen und Zahlen
            for line in text.splitlines():
                if image.lower() in line and any(ch.isdigit() for ch in line):
                    return True
        except Exception:
            continue
    return False


def _kill_app_processes() -> None:
    for _ in range(8):
        for image in (
            "SkyPanel.exe",
            "SkyPanel_Setup.exe",
        ):
            _run_hidden(["taskkill", "/F", "/IM", image, "/T"], timeout=12.0)
        if not _app_procs_running():
            break
        time.sleep(0.45)
    time.sleep(1.2)


def _find_payload_root(staging: Path) -> Path:
    markers = ("SkyPanel.exe", "version.json", "skypanel.py")
    if any((staging / m).exists() for m in markers):
        return staging
    for child in staging.iterdir():
        if child.is_dir() and any((child / m).exists() for m in markers):
            return child
    raise FileNotFoundError("Kein App-Inhalt im Update-Paket gefunden.")


def _copy_retry(src: Path, dst: Path, tries: int = 12) -> bool:
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    for i in range(tries):
        try:
            tmp = dst.with_suffix(dst.suffix + ".updtmp")
            if tmp.exists():
                try:
                    tmp.unlink()
                except Exception:
                    pass
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            return True
        except Exception:
            _kill_app_processes()
            time.sleep(0.4 + i * 0.2)
    return False


def _read_version(root: Path) -> str:
    for p in (root / "version.json", root / "_internal" / "version.json"):
        try:
            if not p.is_file():
                continue
            # utf-8-sig: PowerShell Set-Content -Encoding UTF8 schreibt oft BOM
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            ver = str(data.get("version") or "").strip()
            if ver:
                return ver
        except Exception as exc:
            _log(f"read_version fail {p}: {exc!r}")
            continue
    return ""


def _write_version_files(dst: Path, src: Path) -> bool:
    """Beide version.json schreiben (neben EXE + _internal)."""
    ok = False
    src_ver = src / "version.json"
    if src_ver.is_file():
        ok = _copy_retry(src_ver, dst / "version.json") or ok
        ok = _copy_retry(src_ver, dst / "_internal" / "version.json") or ok
    src_int = src / "_internal" / "version.json"
    if src_int.is_file():
        ok = _copy_retry(src_int, dst / "_internal" / "version.json") or ok
        if not (dst / "version.json").is_file():
            ok = _copy_retry(src_int, dst / "version.json") or ok
    return ok


def _exe_same(src: Path, dst: Path) -> bool:
    a = src / "SkyPanel.exe"
    b = dst / "SkyPanel.exe"
    try:
        return a.is_file() and b.is_file() and a.stat().st_size == b.stat().st_size
    except Exception:
        return False


def _install_verified(src: Path, dst: Path, expect_ver: str) -> bool:
    """Erfolg nur wenn Paket-Version und EXE wirklich angekommen sind."""
    if not expect_ver:
        return False
    got = _read_version(dst)
    if got != expect_ver:
        _log(f"verify FAIL version got={got!r} expect={expect_ver!r}")
        return False
    if not _exe_same(src, dst):
        _log("verify FAIL exe size mismatch or missing")
        return False
    # Locale-Texte muessen mit dem Paket uebereinstimmen
    src_de = src / "_internal" / "app" / "i18n" / "locales" / "de.json"
    dst_de = dst / "_internal" / "app" / "i18n" / "locales" / "de.json"
    try:
        if src_de.is_file():
            if not dst_de.is_file() or src_de.stat().st_size != dst_de.stat().st_size:
                _log("verify FAIL locales de.json missing or size mismatch")
                return False
    except Exception as exc:
        _log(f"verify locales check error: {exc!r}")
    _log(f"verify OK ver={got} exe_size={(dst / 'SkyPanel.exe').stat().st_size}")
    return True


def _copy_locales(src: Path, dst: Path) -> int:
    """i18n-Texte immer mitkopieren (sonst bleiben alte Dialog-Texte)."""
    copied = 0
    src_dirs = [
        src / "_internal" / "app" / "i18n" / "locales",
        src / "app" / "i18n" / "locales",
    ]
    dst_dirs = [
        dst / "_internal" / "app" / "i18n" / "locales",
        dst / "app" / "i18n" / "locales",
    ]
    for src_dir in src_dirs:
        if not src_dir.is_dir():
            continue
        for src_file in src_dir.glob("*.json"):
            for dst_dir in dst_dirs:
                if _copy_retry(src_file, dst_dir / src_file.name):
                    copied += 1
    _log(f"locales copied={copied}")
    return copied


def _ensure_critical(src: Path, dst: Path) -> bool:
    """EXE + version.json + Locale-Texte hart nachziehen."""
    ok_exe = _copy_retry(src / "SkyPanel.exe", dst / "SkyPanel.exe")
    ok_ver = _write_version_files(dst, src)
    _copy_locales(src, dst)
    return bool(ok_exe and ok_ver)


def _swap_internal(src: Path, dst: Path) -> bool:
    """_internal per Umbenennen ersetzen — umgeht viele Datei-Locks."""
    src_int = src / "_internal"
    dst_int = dst / "_internal"
    if not src_int.is_dir():
        return False
    bak = dst / f"_internal.bak_{int(time.time())}"
    try:
        if bak.exists():
            shutil.rmtree(bak, ignore_errors=True)
        if dst_int.exists():
            try:
                dst_int.rename(bak)
            except Exception as exc:
                _log(f"internal rename failed: {exc!r}")
                return False
        # Robocopy in neuen Ordner (stimt/resources im Ziel bleiben im bak)
        dst_int.mkdir(parents=True, exist_ok=True)
        rc = _robocopy_once(src_int, dst_int, mt=4, extra_xd=None)
        if rc >= 8:
            _log(f"internal robocopy failed rc={rc}, restore bak")
            if dst_int.exists():
                shutil.rmtree(dst_int, ignore_errors=True)
            if bak.exists():
                try:
                    bak.rename(dst_int)
                except Exception:
                    pass
            return False
        # Stimmen aus Backup zurueckholen falls Paket ohne resources kam
        bak_res = bak / "resources"
        dst_res = dst_int / "resources"
        if bak_res.is_dir() and not dst_res.is_dir():
            try:
                shutil.move(str(bak_res), str(dst_res))
                _log("restored resources from bak")
            except Exception as exc:
                _log(f"resources restore failed: {exc!r}")
        shutil.rmtree(bak, ignore_errors=True)
        return True
    except Exception as exc:
        _log(f"swap_internal error: {exc!r}")
        return False


def _robocopy_once(
    src: Path,
    dst: Path,
    *,
    mt: int = 1,
    extra_xd: list[str] | None = None,
) -> int:
    xd = ["updates"]
    if extra_xd:
        xd.extend(extra_xd)
    cmd = [
        "robocopy",
        str(src),
        str(dst),
        "/E",
        f"/MT:{max(1, mt)}",
        "/R:10",
        "/W:3",
        "/NFL",
        "/NDL",
        "/NJH",
        "/NJS",
        "/NC",
        "/NS",
        "/XD",
        *xd,
        "/XF",
        "SkyPanelUpdater.exe",
        "*.log",
        "*.tmp",
        "*.lock",
        "*.updtmp",
        "acp_sidecar_debug.log",
    ]
    rc = _run_hidden(cmd, timeout=900.0)
    _log(f"robocopy rc={rc} mt={mt} src={src} dst={dst}")
    return rc


def _fast_install(src: Path, dst: Path, status_cb=None) -> None:
    """Installiert das Paket. Erfolg nur bei passender version.json + EXE."""
    expect_ver = _read_version(src)
    if not expect_ver:
        raise RuntimeError("Update-Paket enthaelt keine version.json")
    if not (src / "SkyPanel.exe").is_file():
        raise RuntimeError("Update-Paket enthaelt keine SkyPanel.exe")

    dst.mkdir(parents=True, exist_ok=True)
    last_rc = 0
    _log(f"fast_install expect_ver={expect_ver}")

    if status_cb:
        status_cb(f"Update {expect_ver}: Kern-Dateien…")
    _kill_app_processes()
    _ensure_critical(src, dst)

    # _internal komplett tauschen (Code/Libs), Stimmen aus Backup behalten
    if status_cb:
        status_cb(f"Update {expect_ver}: Programmdaten…")
    _kill_app_processes()
    swapped = _swap_internal(src, dst)
    _log(f"swap_internal={swapped}")

    for attempt in range(1, 5):
        if status_cb:
            status_cb(f"Update {expect_ver}: Dateien ({attempt}/4)…")
        _kill_app_processes()
        # Nach Swap: restliche Top-Level-Dateien (EXE liegt schon / wird erneut gesetzt)
        last_rc = _robocopy_once(
            src,
            dst,
            mt=1 if attempt >= 3 else 4,
            extra_xd=["_internal"] if swapped else None,
        )
        _ensure_critical(src, dst)
        if _install_verified(src, dst, expect_ver):
            _log(f"install OK ver={expect_ver} rc={last_rc} swapped={swapped}")
            return
        time.sleep(1.2)

    if status_cb:
        status_cb("Kritische Dateien werden erneut geschrieben…")
    _kill_app_processes()
    _ensure_critical(src, dst)

    if _install_verified(src, dst, expect_ver):
        _log(f"install OK after force-critical ver={expect_ver}")
        return

    got = _read_version(dst)
    raise RuntimeError(
        f"Update unvollstaendig (Paket {expect_ver}, installiert {got or '—'}, "
        f"Robocopy {last_rc}). Bitte Antivirus pausieren und erneut versuchen."
    )


def _clear_app_locks(app_dir: Path) -> None:
    """Lock-Dateien entfernen, sonst startet die App nach dem Update nicht."""
    for name in (
        "skypanel.lock",
        "skypanel_integration.lock",
        "panel_hub.lock",
        "fenix_main.lock",
    ):
        for path in (app_dir / name, app_dir / "_internal" / name):
            try:
                if path.is_file():
                    path.unlink()
                    _log(f"removed lock {path}")
            except Exception as exc:
                _log(f"lock remove failed {path}: {exc!r}")


def _refresh_desktop_exe(app_dir: Path) -> None:
    """Alte Desktop-EXE ersetzen und aktuelle SkyPanel.exe auf den Desktop legen."""
    src = app_dir / "SkyPanel.exe"
    if not src.is_file():
        _log("desktop refresh skipped — SkyPanel.exe fehlt")
        return
    desktop = Path.home() / "Desktop"
    if not desktop.is_dir():
        _log("desktop refresh skipped — kein Desktop-Ordner")
        return
    target = desktop / "SkyPanel.exe"
    try:
        if target.is_file():
            target.unlink(missing_ok=True)
            _log(f"removed old desktop exe {target}")
    except Exception as exc:
        _log(f"desktop remove old failed: {exc!r}")
    try:
        shutil.copy2(src, target)
        _log(f"copied SkyPanel.exe to desktop {target}")
    except Exception as exc:
        _log(f"desktop copy failed: {exc!r}")


def _start_app(app_dir: Path) -> None:
    # Nochmals alles beenden + Locks weg — sonst "laeuft bereits" ohne Fenster
    _kill_app_processes()
    time.sleep(1.0)
    _clear_app_locks(app_dir)
    time.sleep(0.4)
    _refresh_desktop_exe(app_dir)
    for name in ("SkyPanel.exe",):
        exe = app_dir / name
        if exe.is_file():
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 1  # SW_SHOWNORMAL
            _log(f"starting {exe}")
            subprocess.Popen(
                [str(exe)],
                cwd=str(app_dir),
                close_fds=True,
                startupinfo=si,
                creationflags=DETACHED | NEW_GROUP | 0x01000000,
            )
            return


class ApplyWorker(QThread):
    status = Signal(str)
    progress = Signal(int)
    failed = Signal(str)
    finished_ok = Signal(str)

    def __init__(self, package: Path, app_dir: Path, pid: int) -> None:
        super().__init__()
        self.package = package
        self.app_dir = app_dir
        self.pid = pid

    def run(self) -> None:
        staging: Path | None = None
        try:
            self.status.emit("Warte auf Beenden der Anwendung…")
            self.progress.emit(6)
            _wait_for_pid(self.pid)
            self.status.emit("Alte Prozesse werden beendet…")
            self.progress.emit(12)
            _kill_app_processes()

            staging_root = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()))
            staging = Path(
                tempfile.mkdtemp(prefix="SkyPanel_upd_", dir=str(staging_root))
            )
            if str(staging).lower().startswith(str(self.app_dir).lower()):
                raise RuntimeError("Staging liegt unter dem App-Ordner.")

            self.status.emit("Update-Paket wird entpackt…")
            self.progress.emit(28)
            if self.package.suffix.lower() != ".zip":
                raise ValueError("Nur ZIP-Updates werden unterstützt.")
            with zipfile.ZipFile(self.package, "r") as zf:
                zf.extractall(staging)

            src = _find_payload_root(staging)
            self.progress.emit(48)
            _fast_install(
                src,
                self.app_dir,
                status_cb=lambda m: self.status.emit(m),
            )
            self.progress.emit(90)

            new_upd = src / "SkyPanelUpdater.exe"
            if new_upd.is_file():
                tools = self.app_dir / "tools"
                tools.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(new_upd, tools / "SkyPanelUpdater.exe")
                except Exception:
                    pass
                try:
                    shutil.copy2(
                        new_upd, self.app_dir / "SkyPanelUpdater.exe.new"
                    )
                except Exception:
                    pass

            try:
                self.package.unlink(missing_ok=True)
            except Exception:
                pass
            # Alte Update-ZIPs im Install-Ordner entfernen (sonst wächst updates\ auf C:)
            try:
                updates_dir = self.app_dir / "updates"
                if updates_dir.is_dir():
                    for old in updates_dir.glob("SkyPanel-*.zip"):
                        try:
                            old.unlink(missing_ok=True)
                        except Exception:
                            pass
            except Exception:
                pass

            ver = _read_version(self.app_dir) or "?"
            self.status.emit(f"Version {ver} — App wird gestartet…")
            self.progress.emit(96)
            _start_app(self.app_dir)
            self.progress.emit(100)
            self.finished_ok.emit(ver)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)


class UpdaterWindow(QWidget):
    def __init__(self, package: Path, app_dir: Path, pid: int) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} Update")
        self.setWindowIcon(_app_icon())
        self.setFixedSize(WIN_W, WIN_H)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self._bg = _welcome_pixmap()
        self._package = package
        self._app_dir = app_dir
        self._pid = pid
        self._worker: ApplyWorker | None = None

        self.setStyleSheet(
            f"""
            QWidget {{ color: {TEXT}; font-family: 'Segoe UI', sans-serif; background: transparent; }}
            QLabel#headline {{ font-size: 22px; font-weight: 700; color: white; }}
            QLabel#sub {{ font-size: 13px; color: {MUTED}; }}
            QLabel#status {{ font-size: 13px; color: white; font-weight: 600; }}
            QFrame#panel {{
                background: rgba(8, 14, 22, 215);
                border: 1px solid rgba(61, 155, 232, 100);
                border-radius: 12px;
            }}
            QProgressBar {{
                border: 1px solid rgba(255,255,255,45);
                border-radius: 7px;
                background: rgba(0,0,0,140);
                text-align: center;
                color: white;
                min-height: 20px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1f6fad, stop:1 {ACCENT});
                border-radius: 6px;
            }}
            QPushButton {{
                background: #123040;
                color: #e8eef5;
                border: 1px solid #5a7a94;
                border-radius: 8px;
                padding: 10px 22px;
                min-width: 130px;
                min-height: 36px;
                font-family: 'Segoe UI';
                font-size: 13px;
                font-weight: 600;
            }}
            QPushButton:disabled {{
                color: #8a9aab;
                background: #0e1a24;
                border-color: #2a3a4a;
            }}
            QPushButton:hover {{ background: #1e4660; }}
            QPushButton#primary {{
                background: {ACCENT};
                border-color: {ACCENT};
                color: white;
                font-weight: 700;
            }}
            QPushButton#primary:hover {{ background: #5eb0f0; }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 36, 28)
        root.setSpacing(0)
        root.addStretch(3)

        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumHeight(210)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(20, 16, 20, 16)
        pl.setSpacing(10)

        title = QLabel("Update wird installiert")
        title.setObjectName("headline")
        pl.addWidget(title)

        self._status = QLabel("Update-Assistent wird vorbereitet…")
        self._status.setObjectName("status")
        self._status.setWordWrap(True)
        pl.addWidget(self._status)

        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setFormat("%p%")
        pl.addWidget(self._bar)

        self._detail = QLabel(package.name)
        self._detail.setObjectName("sub")
        self._detail.setWordWrap(True)
        pl.addWidget(self._detail)

        row = QHBoxLayout()
        row.setSpacing(12)
        row.addStretch()
        self._btn_retry = QPushButton("Erneut")
        self._btn_retry.setObjectName("primary")
        self._btn_retry.setVisible(False)
        self._btn_retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_retry.clicked.connect(self._start)
        self._btn_close = QPushButton("Schliessen")
        self._btn_close.setEnabled(False)
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.clicked.connect(self.close)
        row.addWidget(self._btn_retry)
        row.addWidget(self._btn_close)
        pl.addLayout(row)

        root.addWidget(panel)

        # Sofort sichtbar — Arbeit erst nach Show
        QTimer.singleShot(400, self._start)

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().showEvent(event)
        self.raise_()
        self.activateWindow()

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._bg is not None and not self._bg.isNull():
            scaled = self._bg.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (scaled.width() - self.width()) // 2
            y = (scaled.height() - self.height()) // 2
            p.drawPixmap(-x, -y, scaled)
        else:
            p.fillRect(self.rect(), QColor("#0a121c"))
        # Leichter Overlay unten fuer Lesbarkeit der Panel-Zone
        p.fillRect(0, int(self.height() * 0.55), self.width(), int(self.height() * 0.45), QColor(6, 12, 20, 90))
        super().paintEvent(event)

    def _start(self) -> None:
        self._btn_retry.setVisible(False)
        self._btn_close.setEnabled(False)
        self._bar.setValue(0)
        self._status.setStyleSheet("color: white; font-size: 13px; font-weight: 600;")
        self._status.setText("Update startet…")
        self.raise_()
        self.activateWindow()
        self._worker = ApplyWorker(self._package, self._app_dir, self._pid)
        self._worker.status.connect(self._status.setText)
        self._worker.progress.connect(self._bar.setValue)
        self._worker.failed.connect(self._on_fail)
        self._worker.finished_ok.connect(self._on_ok)
        self._worker.start()

    def _on_ok(self, ver: str) -> None:
        self._status.setText(f"Update auf {ver} erfolgreich.")
        self._status.setStyleSheet(f"color: {OK}; font-size: 13px; font-weight: 700;")
        self._btn_close.setEnabled(True)
        QTimer.singleShot(1100, self.close)

    def _on_fail(self, err: str) -> None:
        self._status.setText("Update fehlgeschlagen")
        self._status.setStyleSheet(f"color: {ERR}; font-size: 13px; font-weight: 700;")
        self._detail.setText(err)
        self._btn_retry.setVisible(True)
        self._btn_close.setEnabled(True)
        self.raise_()
        self.activateWindow()


def _parse_args(argv: list[str]) -> tuple[Path, Path, int]:
    if len(argv) < 3:
        raise SystemExit(
            "Usage: SkyPanelUpdater.exe <package.zip> <app_dir> <pid> [backup]"
        )
    package = Path(argv[1]).expanduser().resolve()
    app_dir = Path(argv[2]).expanduser().resolve()
    pid = int(argv[3]) if len(argv) > 3 and str(argv[3]).isdigit() else 0
    if not package.is_file():
        raise SystemExit(f"Paket fehlt: {package}")
    if not app_dir.is_dir():
        raise SystemExit(f"App-Ordner fehlt: {app_dir}")
    return package, app_dir, pid


def _log(msg: str) -> None:
    try:
        log = Path(os.environ.get("TEMP", ".")) / "SkyPanel_updater.log"
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def main() -> int:
    _log(f"start argv={sys.argv!r}")
    # Eigenen Qt-Plugin-Pfad erzwingen (Parent-Env kann giftig sein)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        plugin_dir = Path(meipass) / "PySide6" / "plugins"
        if plugin_dir.is_dir():
            os.environ["QT_PLUGIN_PATH"] = str(plugin_dir)
            _log(f"QT_PLUGIN_PATH={plugin_dir}")

    package, app_dir, pid = _parse_args(sys.argv)
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setFont(QFont("Segoe UI", 10))
    win = UpdaterWindow(package, app_dir, pid)
    screen = app.primaryScreen()
    win.show()
    win.showNormal()
    if screen is not None:
        geo = screen.availableGeometry()
        win.move(
            geo.center().x() - win.width() // 2,
            geo.center().y() - win.height() // 2,
        )
    win.raise_()
    win.activateWindow()
    app.processEvents()
    _log(f"window shown visible={win.isVisible()} size={win.width()}x{win.height()}")
    return app.exec()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        _log(f"FATAL {exc!r}")
        try:
            import traceback

            _log(traceback.format_exc())
        except Exception:
            pass
        raise
