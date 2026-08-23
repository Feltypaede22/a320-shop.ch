"""Tab: MSFS Add-on / Livery Download → ~/flusi_downloads."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from modules.addon_download import AddonDownloadWorker, default_download_dir


class AddonsTab(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._worker: AddonDownloadWorker | None = None
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("ADD-ONS / LIVERIES")
        title.setObjectName("Brand")
        root.addWidget(title)

        hint = QLabel(
            f"ZIP-URL laden → entpacken nach {default_download_dir()}  ·  "
            "Ohne Pi testen:  python pc_sync.py --local --demo"
        )
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(hint)

        panel = QFrame()
        panel.setObjectName("ControlPanel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(8)

        pt = QLabel("DOWNLOAD")
        pt.setObjectName("PanelTitle")
        pl.addWidget(pt)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://…/addon.zip")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self.start_download)
        row.addWidget(self.url_edit, 1)

        self.btn_start = QPushButton("Start Download")
        self.btn_start.setObjectName("ActionBlue")
        self.btn_start.setMinimumHeight(40)
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.clicked.connect(self.start_download)
        row.addWidget(self.btn_start, 0)
        pl.addLayout(row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        pl.addWidget(self.progress)

        root.addWidget(panel, 0)

        log_label = QLabel("LOG")
        log_label.setObjectName("SectionTitle")
        root.addWidget(log_label)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setObjectName("AddonLog")
        self.log.setPlaceholderText("Download-Status erscheint hier …")
        root.addWidget(self.log, 1)

        self._append(f"Bereit. Ziel: {default_download_dir()}")

    def _append(self, msg: str) -> None:
        self.log.append(msg)
        self.log.ensureCursorVisible()

    def start_download(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            self._append("[FEHLER] Bitte eine Download-URL eingeben.")
            return
        if self._worker is not None and self._worker.isRunning():
            self._append("[INFO] Download läuft bereits …")
            return

        self.btn_start.setEnabled(False)
        self.progress.setValue(0)
        self._append("—" * 40)
        self._append("Starte Download-Worker …")

        worker = AddonDownloadWorker(url, default_download_dir())
        worker.log.connect(self._append)
        worker.progress.connect(self.progress.setValue)
        worker.finished_ok.connect(self._on_ok)
        worker.failed.connect(self._on_fail)
        worker.finished.connect(self._on_thread_finished)
        self._worker = worker
        worker.start()

    def _on_ok(self, path: str) -> None:
        self.progress.setValue(100)
        self._append(f"[OK] Entpackt: {path}")
        self._append("PC-Sync kann den Ordner jetzt in die Community holen.")

    def _on_fail(self, err: str) -> None:
        self._append(f"[FEHLER] {err}")

    def _on_thread_finished(self) -> None:
        self.btn_start.setEnabled(True)
        self._worker = None
