"""Leeres PySide6-Fenster mit Test-Button."""
import os
import shutil
import subprocess
import sys
import webbrowser

from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton, QWidget, QVBoxLayout


def open_chrome() -> None:
    url = "https://www.google.com"
    chrome = shutil.which("chrome") or shutil.which("google-chrome")
    if not chrome:
        for path in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ):
            if os.path.isfile(path):
                chrome = path
                break
    if chrome:
        subprocess.Popen([chrome, url])
    else:
        webbrowser.open(url)


def main() -> int:
    app = QApplication(sys.argv)
    window = QMainWindow()
    window.setWindowTitle("Leeres Fenster")
    window.resize(800, 600)

    central = QWidget()
    layout = QVBoxLayout(central)
    btn = QPushButton("Test – Chrome öffnen")
    btn.clicked.connect(open_chrome)
    layout.addWidget(btn)
    window.setCentralWidget(central)

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
