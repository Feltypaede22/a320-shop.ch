"""Modal: Update verfuegbar — Changelog, Fortschritt, Installieren."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from app.i18n.translator import tr
from app.services.app_paths import runtime_root
from app.services.app_updater import (
    DownloadCancelled,
    UpdateInfo,
    download_update,
    ignore_until_days,
    launch_installer,
)
from app.services.app_version import app_version
from app.services.settings_manager import SettingsManager


class _DownloadWorker(QObject):
    progress = Signal(int, int)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, info: UpdateInfo) -> None:
        super().__init__()
        self._info = info
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            path = download_update(
                self._info,
                on_progress=lambda d, t: self.progress.emit(int(d), int(t)),
                should_cancel=lambda: bool(self._cancel),
            )
            if self._cancel:
                try:
                    Path(path).unlink(missing_ok=True)
                except Exception:
                    pass
                self.failed.emit("cancelled")
                return
            self.finished_ok.emit(path)
        except DownloadCancelled:
            self.failed.emit("cancelled")
        except Exception as exc:
            self.failed.emit(str(exc))


class UpdateDialog(QDialog):
    def __init__(
        self,
        settings: SettingsManager,
        info: UpdateInfo,
        parent=None,
        *,
        lock_filename: str = "skypanel.lock",
        ignore_settings_fn=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._info = info
        self._lock_filename = lock_filename
        self._ignore_settings_fn = ignore_settings_fn
        self._worker: _DownloadWorker | None = None
        self._thread: QThread | None = None
        self._downloading = False

        self.setWindowTitle(tr("update.dialog.title"))
        self.setMinimumWidth(520)
        root = QVBoxLayout(self)
        root.setSpacing(10)

        self._lbl = QLabel()
        self._lbl.setWordWrap(True)
        self._lbl.setStyleSheet("font-size: 14px; font-weight: 600;")
        root.addWidget(self._lbl)

        self._badge = QLabel()
        self._badge.setStyleSheet("color: #9ec5e3; font-size: 12px;")
        root.addWidget(self._badge)

        self._notes = QPlainTextEdit()
        self._notes.setReadOnly(True)
        self._notes.setMaximumHeight(180)
        root.addWidget(self._notes)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setFormat("%p%")
        self._progress.setVisible(False)
        root.addWidget(self._progress)

        self._status = QLabel("")
        self._status.setStyleSheet("color: #8aa0b4; font-size: 11px;")
        root.addWidget(self._status)

        row = QHBoxLayout()
        self._btn_ignore = QPushButton()
        self._btn_ignore.clicked.connect(self._on_ignore)
        self._btn_cancel = QPushButton()
        self._btn_cancel.clicked.connect(self._on_cancel)
        self._btn_install = QPushButton()
        self._btn_install.setDefault(True)
        self._btn_install.clicked.connect(self._on_install)
        row.addWidget(self._btn_ignore)
        row.addStretch()
        row.addWidget(self._btn_cancel)
        row.addWidget(self._btn_install)
        root.addLayout(row)

        self._retranslate()

    def _retranslate(self) -> None:
        cur = self._info.current_version or app_version()
        self._lbl.setText(tr("update.dialog.headline", old=cur, new=self._info.version))
        flags = []
        if self._info.breaking or self._info.mandatory:
            flags.append(tr("update.badge.mandatory"))
        else:
            flags.append(tr("update.badge.optional"))
        flags.append(
            tr("update.channel.beta")
            if self._info.channel == "beta"
            else tr("update.channel.stable")
        )
        self._badge.setText(" · ".join(flags))
        self._notes.setPlainText(
            (self._info.changelog or "").strip() or tr("update.dialog.no_changelog")
        )
        self._btn_ignore.setText(tr("update.dialog.ignore"))
        self._btn_ignore.setEnabled(not (self._info.mandatory or self._info.breaking))
        self._btn_cancel.setText(tr("update.dialog.cancel"))
        self._btn_install.setText(tr("update.dialog.install"))

    def _on_ignore(self) -> None:
        if self._ignore_settings_fn is not None:
            self._ignore_settings_fn(self._settings, self._info, days=7)
        else:
            ignore_until_days(self._settings, self._info, days=7)
        self.reject()

    def _on_cancel(self) -> None:
        if self._downloading and self._worker is not None:
            self._worker.cancel()
            self._status.setText(tr("update.dialog.cancelling"))
            return
        self.reject()

    def reject(self) -> None:
        if self._downloading and self._worker is not None:
            self._worker.cancel()
            self._status.setText(tr("update.dialog.cancelling"))
            return
        super().reject()

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._downloading and self._worker is not None:
            self._worker.cancel()
            self._status.setText(tr("update.dialog.cancelling"))
            event.ignore()
            return
        super().closeEvent(event)

    def _on_install(self) -> None:
        if self._downloading:
            return
        if not self._info.download_url:
            QMessageBox.warning(self, tr("update.dialog.title"), tr("update.error.no_url"))
            return
        self._downloading = True
        self._progress.setVisible(True)
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._btn_install.setEnabled(False)
        self._btn_ignore.setEnabled(False)
        self._status.setText(tr("update.dialog.downloading"))

        self._thread = QThread(self)
        self._worker = _DownloadWorker(self._info)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_downloaded)
        self._worker.failed.connect(self._on_failed)
        self._thread.start()

    def _on_progress(self, done: int, total: int) -> None:
        if total > 0:
            pct = min(100, int(done * 100 / total))
            self._progress.setRange(0, 100)
            self._progress.setValue(pct)
            self._progress.setFormat(f"{pct}%")
            self._status.setText(tr("update.dialog.downloading_percent", percent=pct))
        else:
            self._progress.setRange(0, 0)

    def _on_downloaded(self, path: object) -> None:
        self._cleanup_thread()
        try:
            launch_installer(Path(str(path)))
            self._status.setText(tr("update.dialog.restarting"))
            app = QApplication.instance()
            if app is not None:
                app.processEvents()

            def _hard_exit() -> None:
                try:
                    if app is not None:
                        app.closeAllWindows()
                        app.processEvents()
                except Exception:
                    pass
                try:
                    lock = runtime_root() / self._lock_filename
                    if lock.is_file():
                        lock.unlink()
                except Exception:
                    pass
                try:
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    subprocess.Popen(
                        ["taskkill", "/F", "/PID", str(os.getpid()), "/T"],
                        creationflags=flags,
                    )
                except Exception:
                    os._exit(0)

            QTimer.singleShot(4500, _hard_exit)
        except Exception as exc:
            self._downloading = False
            self._btn_install.setEnabled(True)
            self._btn_ignore.setEnabled(not (self._info.mandatory or self._info.breaking))
            QMessageBox.critical(
                self, tr("update.dialog.title"), tr("update.error.install", err=str(exc))
            )

    def _on_failed(self, err: str) -> None:
        self._cleanup_thread()
        self._downloading = False
        self._btn_install.setEnabled(True)
        self._btn_ignore.setEnabled(not (self._info.mandatory or self._info.breaking))
        self._progress.setVisible(False)
        if err == "cancelled":
            self._status.setText(tr("update.dialog.cancelled"))
            self.reject()
            return
        QMessageBox.warning(
            self, tr("update.dialog.title"), tr("update.error.download", err=err)
        )

    def _cleanup_thread(self) -> None:
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait(2000)
            self._thread = None
        self._worker = None
