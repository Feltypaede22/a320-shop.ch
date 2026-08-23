"""Kleines Git-Backup-Fenster fuer den Ordner «Neuer Ordner».

Ein Button: kompletten Ordner nach
https://github.com/ibiza1993/crew-ansage--backup.git
committen und pushen.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

REPO_URL = "https://github.com/ibiza1993/crew-ansage--backup.git"
# Dieser Ordner (Eltern von CrewAnsagen/) wird gesichert
ROOT = Path(__file__).resolve().parent


def _git_exe() -> str:
    for cand in (
        r"C:\Program Files\Git\cmd\git.exe",
        r"C:\Program Files\Git\bin\git.exe",
        r"C:\Program Files (x86)\Git\cmd\git.exe",
    ):
        if Path(cand).is_file():
            return cand
    return "git"


GIT = _git_exe()


class _BackupWorker(QThread):
    log = Signal(str)
    finished_ok = Signal(str)
    finished_err = Signal(str)

    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:
            self.finished_err.emit(str(exc))

    def _run(self) -> None:
        root = ROOT
        self.log.emit(f"Ordner: {root}")
        self.log.emit(f"git: {GIT}")

        def git(*args: str, check: bool = True) -> str:
            cmd = [GIT, *args]
            self.log.emit("> " + " ".join(cmd))
            proc = subprocess.run(
                cmd,
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            if out:
                self.log.emit(out[:2000])
            if check and proc.returncode != 0:
                raise RuntimeError(out or f"git exit {proc.returncode}")
            return out

        if not (root / ".git").is_dir():
            git("init")
            git("branch", "-M", "main", check=False)

        # Remote setzen / aktualisieren
        remotes = git("remote", check=False)
        if "origin" not in remotes:
            git("remote", "add", "origin", REPO_URL)
        else:
            git("remote", "set-url", "origin", REPO_URL)

        # Sinnvolle ignores falls noch keine .gitignore
        ignore = root / ".gitignore"
        if not ignore.is_file():
            ignore.write_text(
                "\n".join(
                    [
                        "__pycache__/",
                        "*.pyc",
                        ".venv/",
                        "venv/",
                        "*.lock",
                        "CrewAnsagen/crew_ansagen.lock",
                        "CrewAnsagen/crew_ansagen_crash_last.log",
                        ".env",
                        "*.exe",
                        "dist/",
                        "build/",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            self.log.emit(".gitignore angelegt")

        git("add", "-A")
        status = git("status", "--porcelain", check=False)
        if not status.strip():
            self.log.emit("Keine lokalen Aenderungen — push trotzdem …")
        else:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            # Commit kann scheitern wenn nichts gestaged — dann nur push
            try:
                git("commit", "-m", f"Backup {stamp}")
            except RuntimeError as exc:
                if "nothing to commit" not in str(exc).lower():
                    # ggf. user.name fehlt — nur lokal fuer dieses Repo
                    git("config", "user.email", "backup@local", check=False)
                    git("config", "user.name", "Crew Backup", check=False)
                    git("commit", "-m", f"Backup {stamp}", check=False)

        # Push
        push = subprocess.run(
            [GIT, "push", "-u", "origin", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        pout = ((push.stdout or "") + (push.stderr or "")).strip()
        if pout:
            self.log.emit(pout[:3000])
        if push.returncode != 0:
            raise RuntimeError(pout or "git push fehlgeschlagen")
        self.finished_ok.emit(REPO_URL)


class BackupWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Git Backup")
        self.resize(420, 280)
        self.setStyleSheet(
            "QMainWindow, QWidget { background: #0a1420; color: #e0e8f0; }"
            "QPushButton {"
            "  background: #1c5fa8; color: #f2f6fa; border: none;"
            "  border-radius: 6px; padding: 12px 18px; font-weight: bold;"
            "}"
            "QPushButton:hover { background: #2470c2; }"
            "QPushButton:disabled { background: #1a2a3a; color: #6a7a8a; }"
            "QTextEdit {"
            "  background: #0d1721; color: #9ec5e3; border: 1px solid #1e3a52;"
            "  border-radius: 4px; font-family: Consolas, monospace; font-size: 11px;"
            "}"
        )
        w = QWidget()
        self.setCentralWidget(w)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        self._lbl = QLabel("Backup → crew-ansage--backup.git")
        self._lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._lbl)
        self._btn = QPushButton("Jetzt Backup speichern")
        self._btn.clicked.connect(self._on_backup)
        lay.addWidget(self._btn)
        self._log = QTextEdit()
        self._log.setReadOnly(True)
        lay.addWidget(self._log, 1)
        self._worker: _BackupWorker | None = None

    def _on_backup(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._btn.setEnabled(False)
        self._log.clear()
        self._log.append("Starte Backup …")
        self._worker = _BackupWorker(self)
        self._worker.log.connect(self._log.append)
        self._worker.finished_ok.connect(self._on_ok)
        self._worker.finished_err.connect(self._on_err)
        self._worker.start()

    def _on_ok(self, url: str) -> None:
        self._btn.setEnabled(True)
        self._log.append(f"\nFertig: {url}")
        QMessageBox.information(self, "Backup", f"Backup erfolgreich.\n{url}")

    def _on_err(self, msg: str) -> None:
        self._btn.setEnabled(True)
        self._log.append(f"\nFehler: {msg}")
        QMessageBox.warning(self, "Backup fehlgeschlagen", msg[:800])


def main() -> int:
    # Unterstuetzt Start aus Repo-Root
    os.chdir(ROOT)
    app = QApplication(sys.argv)
    app.setApplicationName("Crew Git Backup")
    win = BackupWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
