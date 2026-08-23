"""Main window for the standalone MSFS Tuner."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.hardware import HardwareInfo, detect_hardware, score_cpu, score_gpu
from core.msfs_config import MsfsInstall, apply_profile, discover_usercfg_paths
from core.nvidia_profile import (
    apply_nvidia_msfs_profile,
    detect_nvidia_gpu,
    nvidia_settings_preview,
)
from core.profiles import PROFILES, format_profile_settings, recommend_profile


STYLE = """
QMainWindow, QWidget {
    background: #f3f1ec;
    color: #1c2430;
    font-family: "Segoe UI", "Candara", sans-serif;
}
QLabel#title {
    font-size: 26px;
    font-weight: 700;
    color: #0f3d4c;
}
QLabel#subtitle {
    font-size: 13px;
    color: #5a6675;
}
QFrame#card {
    background: #fffdf8;
    border: 1px solid #d7d0c4;
    border-radius: 10px;
}
QLabel#section {
    font-size: 14px;
    font-weight: 600;
    color: #0f3d4c;
}
QTextEdit {
    background: #faf8f3;
    border: 1px solid #d7d0c4;
    border-radius: 8px;
    padding: 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 12px;
}
QComboBox {
    background: white;
    border: 1px solid #c9c1b4;
    border-radius: 8px;
    padding: 8px 10px;
    min-height: 20px;
}
QPushButton {
    background: #0f3d4c;
    color: white;
    border: none;
    border-radius: 8px;
    padding: 10px 16px;
    font-weight: 600;
}
QPushButton:hover { background: #155a6e; }
QPushButton:disabled { background: #9aa7b2; }
QPushButton#secondary {
    background: #e8e2d6;
    color: #1c2430;
}
QPushButton#secondary:hover { background: #ddd5c5; }
QPushButton#danger {
    background: #8a3b2b;
}
QPushButton#danger:hover { background: #a34734; }
QLabel#badge {
    background: #dceee9;
    color: #0f3d4c;
    border-radius: 6px;
    padding: 6px 10px;
    font-weight: 600;
}
"""


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("MSFS Tuner")
        self.resize(920, 920)
        self.setStyleSheet(STYLE)

        self._hw: HardwareInfo | None = None
        self._installs: list[MsfsInstall] = []

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        title = QLabel("MSFS Tuner")
        title.setObjectName("title")
        subtitle = QLabel(
            "Eigenständige PySide6-App für MSFS 2024: Hardware erkennen und "
            "UserCfg.opt-Einstellungen übernehmen (Ultra-Optik, weniger CPU)."
        )
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Hardware card
        hw_card = QFrame()
        hw_card.setObjectName("card")
        hw_layout = QVBoxLayout(hw_card)
        hw_layout.setContentsMargins(16, 14, 16, 14)
        hw_title_row = QHBoxLayout()
        hw_section = QLabel("Dein PC")
        hw_section.setObjectName("section")
        self.recommend_badge = QLabel("Empfehlung: –")
        self.recommend_badge.setObjectName("badge")
        hw_title_row.addWidget(hw_section)
        hw_title_row.addStretch(1)
        hw_title_row.addWidget(self.recommend_badge)
        hw_layout.addLayout(hw_title_row)

        self.hw_view = QTextEdit()
        self.hw_view.setReadOnly(True)
        self.hw_view.setFixedHeight(130)
        hw_layout.addWidget(self.hw_view)

        hw_btn_row = QHBoxLayout()
        self.btn_scan = QPushButton("Hardware scannen")
        self.btn_scan.setObjectName("secondary")
        self.btn_scan.clicked.connect(self.scan_hardware)
        hw_btn_row.addWidget(self.btn_scan)
        hw_btn_row.addStretch(1)
        hw_layout.addLayout(hw_btn_row)
        layout.addWidget(hw_card)

        # Profile / apply card
        apply_card = QFrame()
        apply_card.setObjectName("card")
        apply_layout = QVBoxLayout(apply_card)
        apply_layout.setContentsMargins(16, 14, 16, 14)

        apply_section = QLabel("Profil auf MSFS anwenden")
        apply_section.setObjectName("section")
        apply_layout.addWidget(apply_section)

        self.install_combo = QComboBox()
        self.profile_combo = QComboBox()
        for profile in PROFILES.values():
            self.profile_combo.addItem(profile.title, profile.key)
        self.profile_combo.currentIndexChanged.connect(self._update_profile_desc)

        apply_layout.addWidget(QLabel("MSFS-Installation / Config"))
        apply_layout.addWidget(self.install_combo)
        apply_layout.addWidget(QLabel("Profil"))
        apply_layout.addWidget(self.profile_combo)

        self.profile_desc = QLabel("")
        self.profile_desc.setWordWrap(True)
        self.profile_desc.setObjectName("subtitle")
        apply_layout.addWidget(self.profile_desc)

        apply_layout.addWidget(QLabel("Diese Einstellungen werden gesetzt"))
        self.settings_view = QTextEdit()
        self.settings_view.setReadOnly(True)
        self.settings_view.setMinimumHeight(220)
        apply_layout.addWidget(self.settings_view)

        apply_layout.addWidget(QLabel("Log"))
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(90)
        apply_layout.addWidget(self.log_view)

        btn_row = QHBoxLayout()
        self.btn_refresh_msfs = QPushButton("MSFS-Configs suchen")
        self.btn_refresh_msfs.setObjectName("secondary")
        self.btn_refresh_msfs.clicked.connect(self.refresh_msfs)
        self.btn_apply = QPushButton("MSFS-Einstellungen übernehmen")
        self.btn_apply.setObjectName("danger")
        self.btn_apply.clicked.connect(self.apply_selected)
        btn_row.addWidget(self.btn_refresh_msfs)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_apply)
        apply_layout.addLayout(btn_row)
        layout.addWidget(apply_card)

        # NVIDIA card
        nv_card = QFrame()
        nv_card.setObjectName("card")
        nv_layout = QVBoxLayout(nv_card)
        nv_layout.setContentsMargins(16, 14, 16, 14)
        nv_title_row = QHBoxLayout()
        nv_section = QLabel("NVIDIA-Treiberprofil (MSFS)")
        nv_section.setObjectName("section")
        self.nvidia_badge = QLabel("GPU: –")
        self.nvidia_badge.setObjectName("badge")
        nv_title_row.addWidget(nv_section)
        nv_title_row.addStretch(1)
        nv_title_row.addWidget(self.nvidia_badge)
        nv_layout.addLayout(nv_title_row)

        self.nvidia_view = QTextEdit()
        self.nvidia_view.setReadOnly(True)
        self.nvidia_view.setFixedHeight(160)
        self.nvidia_view.setPlainText(nvidia_settings_preview())
        nv_layout.addWidget(self.nvidia_view)

        nv_btn_row = QHBoxLayout()
        self.btn_nvidia = QPushButton("NVIDIA für MSFS setzen (RTX best)")
        self.btn_nvidia.clicked.connect(self.apply_nvidia)
        nv_btn_row.addStretch(1)
        nv_btn_row.addWidget(self.btn_nvidia)
        nv_layout.addLayout(nv_btn_row)
        layout.addWidget(nv_card)

        tip = QLabel(
            "Tipp: MSFS 2024 vorher schließen. MSFS-Config ändert nur {Graphics} "
            "(nicht GraphicsVR). NVIDIA-Profil gilt für FlightSimulator2024.exe. "
            "Backup der UserCfg.opt wird automatisch angelegt."
        )
        tip.setObjectName("subtitle")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addStretch(1)

        self._update_profile_desc()
        self.scan_hardware()
        self.refresh_msfs()
        self.refresh_nvidia()

    def _log(self, text: str) -> None:
        self.log_view.append(text)

    def _update_profile_desc(self) -> None:
        key = self.profile_combo.currentData()
        profile = PROFILES.get(key)
        if not profile:
            self.profile_desc.setText("")
            self.settings_view.clear()
            return
        self.profile_desc.setText(profile.description)
        self.settings_view.setPlainText(format_profile_settings(profile))

    def _select_profile(self, key: str) -> None:
        idx = self.profile_combo.findData(key)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)

    def scan_hardware(self) -> None:
        self.hw_view.setPlainText("Scanne Hardware …")
        self._hw = detect_hardware()
        gpu_s = score_gpu(self._hw.gpu_name, self._hw.gpu_vram_gb)
        cpu_s = score_cpu(self._hw.cpu_cores_logical, self._hw.ram_gb)
        rec = recommend_profile(self._hw)
        lines = self._hw.summary_lines + [
            "",
            f"Score GPU: {gpu_s}/100",
            f"Score CPU/RAM: {cpu_s}/100",
        ]
        self.hw_view.setPlainText("\n".join(lines))
        title = PROFILES[rec].title
        self.recommend_badge.setText(f"Empfehlung: {title}")
        self._select_profile(rec)
        self._log(f"Hardware erkannt → Empfehlung: {title}")

    def refresh_msfs(self) -> None:
        self._installs = discover_usercfg_paths()
        self.install_combo.clear()
        if not self._installs:
            self.install_combo.addItem("Keine UserCfg.opt gefunden", None)
            self.btn_apply.setEnabled(False)
            self._log("Keine MSFS UserCfg.opt gefunden.")
            return
        for inst in self._installs:
            self.install_combo.addItem(f"{inst.label} — {inst.config_path}", str(inst.config_path))
        self.btn_apply.setEnabled(True)
        self._log(f"{len(self._installs)} Config(s) gefunden.")

    def refresh_nvidia(self) -> None:
        found, info = detect_nvidia_gpu()
        self.nvidia_badge.setText(f"GPU: {info}" if found else "GPU: nicht gefunden")
        self.btn_nvidia.setEnabled(found)
        self.nvidia_view.setPlainText(nvidia_settings_preview() + (f"\n\nErkannt: {info}" if found else ""))

    def apply_nvidia(self) -> None:
        reply = QMessageBox.question(
            self,
            "NVIDIA-Profil setzen?",
            (
                "Für FlightSimulator2024.exe wird ein RTX-optimiertes NVIDIA-Profil "
                "geschrieben:\n"
                "• Prefer maximum performance\n"
                "• High quality Texture Filtering\n"
                "• Low Latency an\n"
                "• AA/AF Application-controlled (DLSS bleibt in MSFS)\n"
                "• VSync Force off (kein Treiber-FPS-Cap)\n\n"
                "Windows kann dafür eine Admin-/UAC-Abfrage zeigen.\nFortfahren?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        result = apply_nvidia_msfs_profile()
        for line in result.details:
            self._log(line)
        if result.ok:
            self._log(result.message)
            QMessageBox.information(self, "NVIDIA", result.message)
        else:
            self._log("NVIDIA Fehler: " + result.message)
            QMessageBox.critical(self, "NVIDIA Fehler", result.message)

    def apply_selected(self) -> None:
        path_str = self.install_combo.currentData()
        key = self.profile_combo.currentData()
        if not path_str or key not in PROFILES:
            QMessageBox.warning(self, "MSFS Tuner", "Keine gültige Config/Profil-Auswahl.")
            return

        profile = PROFILES[key]
        reply = QMessageBox.question(
            self,
            "Einstellungen übernehmen?",
            (
                f"Profil „{profile.title}“ wird in:\n{path_str}\n\n"
                "geschrieben. MSFS sollte geschlossen sein.\nFortfahren?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        from pathlib import Path

        try:
            backup, updated, missing = apply_profile(Path(path_str), profile)
        except OSError as exc:
            QMessageBox.critical(self, "Fehler", str(exc))
            return

        self._log(f"Backup: {backup}")
        self._log(f"Aktualisiert ({len(updated)}): {', '.join(updated) or '—'}")
        if missing:
            self._log(
                f"Nicht in Config vorhanden ({len(missing)}), übersprungen: "
                + ", ".join(missing)
            )
        QMessageBox.information(
            self,
            "Fertig",
            (
                f"{len(updated)} Einstellung(en) übernommen.\n"
                f"{len(missing)} Key(s) waren in der Datei nicht vorhanden.\n\n"
                f"Backup:\n{backup}"
            ),
        )
