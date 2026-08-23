"""Tab: SWR Sound-Pack — .occ-Dateien nach Flugphase."""
from __future__ import annotations
from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSlider, QVBoxLayout, QWidget
from app.i18n.translator import tr
from app.services.settings_manager import SettingsManager
from app.services.swr_library import scan_runway_variants
from app.services.swr_sound_service import SwrSoundService

class SwrTab(QWidget):
    def __init__(self, settings: "\"'SettingsManager'\"", service: "\"'SwrSoundService'\"", parent=None) -> "\"'None'\"":
        super().__init__(parent); self._settings = settings; self._service = service; self._title = QLabel(); self._title.setObjectName("cardTitle"); self._title.setStyleSheet("font-size: 16px; font-weight: bold; color: #e0e8f0;"); self._airport_label = QLabel()
        
        self._stand_label = QLabel()
        
        self._phase_label = QLabel(); self._runway_label = QLabel(); self._gsx_debug_label = QLabel()
        
        self._gsx_debug_label.setWordWrap(True); self._gsx_debug_label.setStyleSheet("font-size: 11px; color: #8fb3d9; background: transparent;"); self._status_label = QLabel()
        
        self._status_label.setWordWrap(True); self._status_label.setStyleSheet("font-size: 11px; color: #cdd9e5; background: #0f1a24; border: 1px solid #1e3a52; border-radius: 4px; padding: 6px;"); self._status_log = QPlainTextEdit(); self._status_log.setReadOnly(True)
        
        self._status_log.setMaximumBlockCount(600); self._status_log.setStyleSheet("QPlainTextEdit {  background: #0d1721;  color: #ccd9e8;  font-family: 'Consolas', 'Courier New', monospace;  font-size: 11px;  border: 1px solid #1e3a52;  border-radius: 4px;  padding: 4px;}"); self._status_log.setPlaceholderText("Ansagen-Log: warte auf Ereignisse ..."); self._voice_combo = QComboBox()
        
        self._voice_combo.currentIndexChanged.connect(self._on_voice_changed)
        
        self._runway_combo = QComboBox()
        
        self._runway_combo.currentIndexChanged.connect(self._on_runway_changed); self._btn_start = QPushButton()
        
        self._btn_start.clicked.connect(self._start)
        
        self._btn_stop = QPushButton(); self._btn_stop.clicked.connect(self._stop); self._auto_start_checkbox = QCheckBox()
        
        self._auto_start_checkbox.setChecked(bool(self._settings.swr_auto_start))
        
        self._auto_start_checkbox.toggled.connect(self._on_auto_start_toggled)
        
        self._volume_slider = QSlider(Qt.Orientation.Horizontal); self._volume_slider.setRange(0, 100); self._volume_slider.setSingleStep(1); self._volume_slider.setPageStep(5)
        
        self._volume_slider.valueChanged.connect(self._on_volume_changed)
        
        self._volume_value = QLabel(); self._volume_value.setStyleSheet("color: #9ec5e3; font-size: 12px; min-width: 44px;"); voice_row = QGridLayout(); self._lbl_voice = QLabel()
        
        self._lbl_runway = QLabel(); self._lbl_volume = QLabel("Ansagen Lautstärke"); voice_row.addWidget(self._lbl_voice, 0, 0); voice_row.addWidget(self._voice_combo, 0, 1)
        
        voice_row.addWidget(self._lbl_runway, 1, 0); voice_row.addWidget(self._runway_combo, 1, 1); vol_row = QHBoxLayout()
        
        vol_row.setContentsMargins(0, 0, 0, 0); vol_row.setSpacing(8); vol_row.addWidget(self._volume_slider, 1)
        
        vol_row.addWidget(self._volume_value); voice_row.addWidget(self._lbl_volume, 2, 0); voice_row.addLayout(vol_row, 2, 1); voice_row.setColumnStretch(1, 1); toolbar = QHBoxLayout()
        
        toolbar.addWidget(self._title); toolbar.addStretch(); toolbar.addWidget(self._auto_start_checkbox)
        toolbar.addWidget(self._btn_start)
        
        toolbar.addWidget(self._btn_stop); layout = QVBoxLayout(self); layout.setContentsMargins(16, 16, 16, 16); layout.setSpacing(10); layout.addLayout(toolbar); layout.addWidget(self._airport_label)
        
        layout.addWidget(self._stand_label); layout.addWidget(self._phase_label)
        layout.addWidget(self._runway_label); layout.addWidget(self._gsx_debug_label)
        
        layout.addWidget(self._status_label); layout.addWidget(self._status_log); layout.addLayout(voice_row); layout.addStretch()
        
        self._service.phase_changed.connect(self._on_phase)
        
        self._service.runway_changed.connect(self._on_runway)
        
        self._service.airport_changed.connect(self._on_airport); self._service.stand_changed.connect(self._on_stand); self._service.gsx_debug_changed.connect(self._on_gsx_debug)
        
        self._service.voice_packs_changed.connect(self._populate_voice_packs)
        
        self._service.running_changed.connect(self._on_running)
        
        self._service.library_changed.connect(self._on_library_changed); self._service.runway_options_changed.connect(self._on_runway_options_changed); self._service.status_changed.connect(self._on_status_changed)
        
        self.retranslate_ui(); self._sync_volume_ui()
    
    def retranslate_ui(self) -> "\"'None'\"":
        self._title.setText(tr("swr.title")); self._btn_start.setText(tr("swr.start")); self._btn_stop.setText(tr("swr.stop")); self._auto_start_checkbox.setText(tr("swr.auto_start"))
        
        self._lbl_voice.setText(tr("swr.voice_label"))
        
        self._lbl_runway.setText(tr("swr.runway_label")); self._lbl_volume.setText("Ansagen Lautstärke"); self._on_airport(self._service.current_airport)
        
        self._on_stand(self._service.current_stand)
        
        self._phase_label.setText(tr("swr.phase_none")); self._runway_label.setText(tr("swr.runway_none"))
        
        phase = self._service.current_phase_label
        if phase:
            self._on_phase(phase)
        
        runway = self._service.current_runway
        if runway:
            self._on_runway(runway)
        self._on_gsx_debug(self._service.current_gsx_debug)
        
        self._on_running(self._service.is_running); self._sync_volume_ui(); self._on_status_changed("")
    
    def _start(self) -> "\"'None'\"":
        if not self._service.is_running:
            self._service.start()
            return None
    
    def _stop(self) -> "\"'None'\"":
        if self._service.is_running:
            self._service.stop()
            return None
    
    def _populate_voice_packs(self, packs: "\"'list'\"") -> "\"'None'\"":
        selected = self._settings.swr_voice_pack or "swr"; self._voice_combo.blockSignals(True); self._voice_combo.clear()
        for pack_id, label in packs:
            self._voice_combo.addItem(str(label), pack_id)
        idx = self._voice_combo.findData(selected)
        if idx >= 0:
            self._voice_combo.setCurrentIndex(idx)
        
        self._voice_combo.blockSignals(False)
        
        self._populate_runway_combo()
    
    def _populate_runway_combo(self) -> "\"'None'\"":
        try:
            selected = str(self._settings.swr_runway_override or "auto").strip() or "auto"
            runways = self._service.runway_options
            if not runways:
                runways = scan_runway_variants(self._service.file_library)
                while 1:
                    self._runway_combo.blockSignals(True)
                    self._runway_combo.clear()
                    self._runway_combo.addItem(tr("swr.runway_auto"), "auto")
                    for runway in runways:
                        self._runway_combo.addItem(runway, runway)
                    idx = self._runway_combo.findData(selected)
                    self._runway_combo.setCurrentIndex(0)
                    self._runway_combo.blockSignals(False)
        except:
            pass
    
    def _on_voice_changed(self, _index: "\"'int'\"") -> "\"'None'\"":
        voice_id = self._voice_combo.currentData()
        if voice_id is None:
            return None
        self._service.set_voice_pack(str(voice_id))
    
    def _on_runway_changed(self, _index: "\"'int'\"") -> "\"'None'\"":
        runway = self._runway_combo.currentData()
        if runway is None:
            return None
        self._service.set_runway_override(str(runway))
    
    def _on_airport(self, airport: "\"'str'\"") -> "\"'None'\"":
        if airport:
            self._airport_label.setText(tr("swr.airport_active").format(airport=airport))
        else:
            self._airport_label.setText(tr("swr.airport_none"))
        self._populate_runway_combo()
    
    def _on_stand(self, stand: "\"'str'\"") -> "\"'None'\"":
        if stand:
            self._stand_label.setText(tr("swr.stand_active").format(stand=stand))
            return None
        self._stand_label.setText(tr("swr.stand_none"))
    
    def _on_phase(self, phase: "\"'str'\"") -> "\"'None'\"":
        if phase:
            self._phase_label.setText(tr("swr.phase_active").format(phase=phase))
            return None
        self._phase_label.setText(tr("swr.phase_waiting"))
    
    def _on_runway(self, runway: "\"'str'\"") -> "\"'None'\"":
        if runway:
            self._runway_label.setText(tr("swr.runway_active").format(runway=runway))
            return None
        self._runway_label.setText(tr("swr.runway_none"))
    
    def _on_running(self, running: "\"'bool'\"") -> "\"'None'\"":
        self._btn_start.setEnabled(not running); self._btn_stop.setEnabled(running)
    
    def _on_gsx_debug(self, text: "\"'str'\"") -> "\"'None'\"":
        self._gsx_debug_label.setText(text or "GSX LIVE | warte auf Gate-LVars ...")
    
    def _on_status_changed(self, text: "\"'str'\"") -> "\"'None'\"":
        message = text or "Ansagen-Log: warte auf Ereignisse ..."; self._status_label.setText(message)
        if not self._settings.swr_status_log_enabled:
            return None
        ts = datetime.now().strftime("%H:%M:%S"); self._status_log.appendPlainText(f"[{ts}] {message}"); bar = self._status_log.verticalScrollBar()
        
        bar.setValue(bar.maximum())
    
    def _sync_volume_ui(self) -> "\"'None'\"":
        try:
            pct = int(round(max(0.0, min(1.0, self._service.cab_volume())) * 100.0))
            while 1:
                self._volume_slider.blockSignals(True)
                self._volume_slider.setValue(pct)
                self._volume_slider.blockSignals(False)
                self._volume_value.setText(f"{pct}%")
        except:
            pass
    
    def _on_volume_changed(self, value: "\"'int'\"") -> "\"'None'\"":
        level = max(0.0, min(1.0, float(value) / 100.0)); self._service.set_cab_volume_level(level); self._volume_value.setText(f"{int(value)}%")
    
    def _on_auto_start_toggled(self, checked: "\"'bool'\"") -> "\"'None'\"":
        self._settings.set_swr_auto_start(bool(checked))
        if checked:
            self._on_status_changed("Auto-Start für Ansagen: EIN")
            return None
        self._on_status_changed("Auto-Start für Ansagen: AUS")
    
    def _on_library_changed(self, _library: "\"'dict[str, list[str]]'\"") -> "\"'None'\"":
        self._populate_runway_combo()
    
    def _on_runway_options_changed(self, _runways: "\"'list[str]'\"") -> "\"'None'\"":
        self._populate_runway_combo()
    
    def on_tab_shown(self) -> "\"'None'\"":
        from PySide6.QtCore import QTimer; QTimer.singleShot(0, self._service.reload_library); self._service.begin_monitor(); self._sync_volume_ui(); self._on_airport(self._service.current_airport); self._on_stand(self._service.current_stand)
        
        phase = self._service.current_phase_label
        if phase:
            self._on_phase(phase)
        
        runway = self._service.current_runway
        if runway:
            self._on_runway(runway)
        
        self._on_gsx_debug(self._service.current_gsx_debug)
    
    def on_tab_hidden(self) -> "\"'None'\"":
        if not self._service.is_running:
            self._service.end_monitor()
            return None
