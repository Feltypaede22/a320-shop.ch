"""Tab: ACP — Encoder-Ziele je ACP-Profil."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.settings_manager import SettingsManager
from app.services.volume_targets import (
    ACP_ENCODER_HARDWARE_LABELS,
    ACP_ENCODER_IDS,
    DEFAULT_ENCODER_TARGETS,
    VOLUME_TARGET_GROUPS,
    VOLUME_TARGETS,
    resolve_target,
)
from app.services.windows_app_volume import (
    get_app_volume_status,
    invalidate_process_cache,
    pycaw_available,
    reset_pycaw_cache,
)
from app.services.windows_audio_routing import list_audio_devices, route_windows_audio


def _target_combo_label(target_id: str, *, with_status: bool = False) -> str:
    key = f"sound.target.{target_id}"
    text = tr(key)
    if text == key:
        target = VOLUME_TARGETS.get(target_id)
        text = target.label if target else target_id
    if not with_status:
        return text

    target = VOLUME_TARGETS.get(target_id)
    if target is None or target.kind != "windows_app":
        return text

    status = get_app_volume_status(
        target.app_patterns,
        process_patterns=target.process_patterns,
    )
    if status.running:
        suffix = tr("sound.status.running")
        if status.volume is not None:
            suffix += f" · {int(round(status.volume * 100))}%"
        return f"{text} — {suffix}"
    return f"{text} — {tr('sound.status.stopped')}"


def _group_combo_label(group_key: str) -> str:
    key = f"sound.group.{group_key}"
    text = tr(key)
    return text if text != key else group_key


def populate_volume_combo(combo: QComboBox, *, with_status: bool = True) -> None:
    selected = combo.currentData()
    combo.blockSignals(True)
    combo.clear()
    for group_key, target_ids in VOLUME_TARGET_GROUPS:
        combo.addItem(_group_combo_label(group_key))
        header_index = combo.count() - 1
        combo.setItemData(header_index, None)
        model = combo.model()
        if isinstance(model, QStandardItemModel):
            item = model.item(header_index)
            if item is not None:
                item.setEnabled(False)
        for target_id in target_ids:
            combo.addItem(_target_combo_label(target_id, with_status=with_status), target_id)
    if selected is not None:
        idx = combo.findData(selected)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    combo.blockSignals(False)


def populate_volume_combo_for_encoder(
    combo: QComboBox,
    enc_id: str,
    *,
    with_status: bool = True,
) -> None:
    """Restrict Live-ATC targets to INT only (ENC6)."""
    selected = combo.currentData()
    combo.blockSignals(True)
    combo.clear()
    allow_live_targets = str(enc_id or "").strip().upper() == "ENC6"
    blocked_targets = {"live_atc", "chatter"} if not allow_live_targets else set()
    for group_key, target_ids in VOLUME_TARGET_GROUPS:
        filtered = tuple(t for t in target_ids if t not in blocked_targets)
        if not filtered:
            continue
        combo.addItem(_group_combo_label(group_key))
        header_index = combo.count() - 1
        combo.setItemData(header_index, None)
        model = combo.model()
        if isinstance(model, QStandardItemModel):
            item = model.item(header_index)
            if item is not None:
                item.setEnabled(False)
        for target_id in filtered:
            combo.addItem(_target_combo_label(target_id, with_status=with_status), target_id)
    if selected is not None:
        idx = combo.findData(selected)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    combo.blockSignals(False)


def refresh_volume_combo_status(combo: QComboBox) -> None:
    selected = combo.currentData()
    combo.blockSignals(True)
    for index in range(combo.count()):
        target_id = combo.itemData(index)
        if not target_id:
            continue
        combo.setItemText(index, _target_combo_label(str(target_id), with_status=True))
    if selected is not None:
        idx = combo.findData(selected)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    combo.blockSignals(False)


class SoundSettingsTab(QWidget):
    @dataclass
    class _AcpPageUi:
        tab_id: str
        widget: QWidget
        subtabs: QTabWidget
        source_label: QLabel
        source_combo: QComboBox
        hdr_encoder: QLabel
        hdr_hardware: QLabel
        hdr_target: QLabel
        hdr_lock: QLabel
        hdr_active: QLabel
        health: QLabel
        profile_combo: QComboBox
        windows_priority: QCheckBox
        dual_ratio: QDoubleSpinBox
        quick_test_btn: QPushButton
        quick_test_status: QLabel
        export_btn: QPushButton
        calib_encoder: QComboBox
        calib_min: QDoubleSpinBox
        calib_max: QDoubleSpinBox
        calib_center: QDoubleSpinBox
        rows: dict[str, tuple[QComboBox, QCheckBox, QLabel]]

    def __init__(self, settings: SettingsManager, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._pages: dict[str, SoundSettingsTab._AcpPageUi] = {}

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        self._title.setStyleSheet("font-size: 16px; font-weight: bold; color: #e0e8f0;")

        self._btn_reset = QPushButton()
        self._btn_reset.clicked.connect(self._reset_defaults)
        self._tabs = QTabWidget()

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(5000)
        self._status_timer.timeout.connect(self._refresh_live_status)
        self._combo_status_refresh_pending = False
        self._audio_devices_loaded_once = False

        toolbar = QHBoxLayout()
        toolbar.addWidget(self._title)
        toolbar.addStretch()
        toolbar.addWidget(self._btn_reset)

        header = QGridLayout()
        self._hdr_encoder = QLabel()
        self._hdr_hardware = QLabel()
        self._hdr_target = QLabel()
        self._hdr_active = QLabel()
        for col, widget in enumerate(
            (self._hdr_encoder, self._hdr_hardware, self._hdr_target, self._hdr_active)
        ):
            widget.setStyleSheet("color: #6e7681; font-weight: 600;")
            header.addWidget(widget, 0, col)

        grid_host = QWidget()
        self._grid = QGridLayout(grid_host)
        self._grid.setColumnStretch(2, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(grid_host)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addLayout(toolbar)
        layout.addWidget(self._tabs, stretch=1)

        self._build_pages()
        self._init_audio_routing_devices()
        self._build_audio_routing_tab()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("sound.title"))
        self._btn_reset.setText(tr("sound.reset_defaults"))
        tab_titles = {
            "acp_tab_a": tr("sound.subtab.acp_captain"),
            "acp_tab_b": tr("sound.subtab.acp_fo"),
        }
        for idx, tab_id in enumerate(("acp_tab_a", "acp_tab_b")):
            page = self._pages[tab_id]
            self._tabs.setTabText(idx, tab_titles.get(tab_id, tab_id))
            page.hdr_encoder.setText(tr("sound.col.encoder"))
            page.hdr_hardware.setText(tr("sound.col.hardware"))
            page.hdr_target.setText(tr("sound.col.target"))
            page.hdr_active.setText(tr("sound.col.active"))
            for enc_id, (combo, _lock, _active) in page.rows.items():
                selected = combo.currentData()
                populate_volume_combo_for_encoder(combo, enc_id, with_status=False)
                if selected is not None:
                    idx2 = combo.findData(selected)
                    if idx2 >= 0:
                        combo.setCurrentIndex(idx2)
            self._sync_page_from_settings(tab_id)
        self._retranslate_audio_routing_tab()

    def on_tab_shown(self) -> None:
        self._combo_status_refresh_pending = True
        self._status_timer.start()
        QTimer.singleShot(0, self._deferred_on_tab_shown)

    def on_tab_hidden(self) -> None:
        self._status_timer.stop()

    def _deferred_on_tab_shown(self) -> None:
        reset_pycaw_cache()
        current_widget = self._tabs.currentWidget()
        current_tab = "acp_tab_a"
        for tab_id, page in self._pages.items():
            if page.widget is current_widget:
                current_tab = tab_id
                break
        self._sync_page_from_settings(current_tab)
        if not self._audio_devices_loaded_once:
            self._refresh_audio_routing_device_lists()
            self._audio_devices_loaded_once = True

    def _refresh_live_status(self) -> None:
        invalidate_process_cache()
        for tab_id, page in self._pages.items():
            source = self._source_for_tab(tab_id)
            mapping = self._settings.acp_encoder_volume_targets(source)
            for enc_id, (_combo, _lock, active) in page.rows.items():
                target_id = mapping.get(enc_id, DEFAULT_ENCODER_TARGETS.get(enc_id, "none"))
                self._update_active_label(enc_id, target_id, active)
            self._refresh_overlay_for_tab(tab_id)
        if self._combo_status_refresh_pending:
            for page in self._pages.values():
                for combo, _lock, _active in page.rows.values():
                    refresh_volume_combo_status(combo)
            self._combo_status_refresh_pending = False

    def _build_pages(self) -> None:
        for tab_id in ("acp_tab_a", "acp_tab_b"):
            page_widget = QWidget()
            page_layout = QVBoxLayout(page_widget)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(8)

            source_label = QLabel()
            source_combo = QComboBox()
            source_combo.addItem("", "ACP")
            source_combo.addItem("", "ACP-FO")
            source_label.hide()
            source_combo.hide()

            subtabs = QTabWidget()
            subtabs.tabBar().hide()
            routing_tab = QWidget()
            routing_layout = QVBoxLayout(routing_tab)
            routing_layout.setContentsMargins(0, 0, 0, 0)
            routing_layout.setSpacing(8)
            tools_tab = QWidget()
            tools_layout = QVBoxLayout(tools_tab)
            tools_layout.setContentsMargins(0, 0, 0, 0)
            tools_layout.setSpacing(8)
            subtabs.addTab(routing_tab, "Encoder Routing")
            page_layout.addWidget(subtabs, stretch=1)

            health = QLabel("RAW:- | dir:0 | target:- | lvar:- | last:-")
            health.setStyleSheet("color: #8fb3d9; font-size: 11px;")

            controls = QHBoxLayout()
            controls.setSpacing(8)
            profile_combo = QComboBox()
            profile_combo.addItem("Stabil", "stable")
            profile_combo.addItem("Schnell", "fast")
            profile_combo.currentIndexChanged.connect(
                lambda _idx, key=tab_id, box=profile_combo: self._on_profile_changed(key, box)
            )
            windows_priority = QCheckBox("Windows-Audio Priorität")
            windows_priority.toggled.connect(
                lambda checked, key=tab_id: self._on_windows_priority_changed(key, checked)
            )
            dual_ratio = QDoubleSpinBox()
            dual_ratio.setRange(0.0, 1.0)
            dual_ratio.setSingleStep(0.05)
            dual_ratio.setDecimals(2)
            dual_ratio.valueChanged.connect(
                lambda val, key=tab_id: self._on_dual_ratio_changed(key, val)
            )
            quick_test_btn = QPushButton("Quick-Test 20s")
            quick_test_btn.clicked.connect(lambda _checked=False, key=tab_id: self._start_quick_test(key))
            export_btn = QPushButton("Recorder export")
            export_btn.clicked.connect(lambda _checked=False, key=tab_id: self._export_recorder(key))
            quick_test_status = QLabel("Quick-Test: idle")
            quick_test_status.setStyleSheet("color: #8aa0b5;")
            controls.addWidget(QLabel("Profil:"))
            controls.addWidget(profile_combo)
            controls.addWidget(windows_priority)
            controls.addWidget(QLabel("CAB Dual-Write:"))
            controls.addWidget(dual_ratio)
            controls.addWidget(quick_test_btn)
            controls.addWidget(export_btn)
            controls.addWidget(quick_test_status)
            controls.addStretch()

            calib_row = QHBoxLayout()
            calib_encoder = QComboBox()
            for enc_id in ACP_ENCODER_IDS:
                calib_encoder.addItem(enc_id, enc_id)
            calib_encoder.currentIndexChanged.connect(
                lambda _idx, key=tab_id: self._on_calib_encoder_changed(key)
            )
            calib_min = QDoubleSpinBox()
            calib_max = QDoubleSpinBox()
            calib_center = QDoubleSpinBox()
            for box in (calib_min, calib_max, calib_center):
                box.setRange(0.0, 1.0)
                box.setDecimals(3)
                box.setSingleStep(0.01)
            calib_min.valueChanged.connect(lambda _v, key=tab_id: self._save_calibration(key))
            calib_max.valueChanged.connect(lambda _v, key=tab_id: self._save_calibration(key))
            calib_center.valueChanged.connect(lambda _v, key=tab_id: self._save_calibration(key))
            calib_row.addWidget(QLabel("Kalibrierung:"))
            calib_row.addWidget(calib_encoder)
            calib_row.addWidget(QLabel("Min"))
            calib_row.addWidget(calib_min)
            calib_row.addWidget(QLabel("Max"))
            calib_row.addWidget(calib_max)
            calib_row.addWidget(QLabel("Center"))
            calib_row.addWidget(calib_center)
            calib_row.addStretch()

            header = QGridLayout()
            hdr_encoder = QLabel()
            hdr_hardware = QLabel()
            hdr_target = QLabel()
            hdr_lock = QLabel("Lock")
            hdr_active = QLabel()
            for col, widget in enumerate((hdr_encoder, hdr_hardware, hdr_target, hdr_lock, hdr_active)):
                widget.setStyleSheet("color: #6e7681; font-weight: 600;")
                header.addWidget(widget, 0, col)
            routing_layout.addLayout(header)

            grid_host = QWidget()
            grid = QGridLayout(grid_host)
            grid.setColumnStretch(2, 1)
            rows: dict[str, tuple[QComboBox, QCheckBox, QLabel]] = {}
            self._build_rows(grid, rows, tab_id)

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidget(grid_host)
            routing_layout.addWidget(scroll, stretch=1)

            ui = SoundSettingsTab._AcpPageUi(
                tab_id=tab_id,
                widget=page_widget,
                subtabs=subtabs,
                source_label=source_label,
                source_combo=source_combo,
                hdr_encoder=hdr_encoder,
                hdr_hardware=hdr_hardware,
                hdr_target=hdr_target,
                hdr_lock=hdr_lock,
                hdr_active=hdr_active,
                health=health,
                profile_combo=profile_combo,
                windows_priority=windows_priority,
                dual_ratio=dual_ratio,
                quick_test_btn=quick_test_btn,
                quick_test_status=quick_test_status,
                export_btn=export_btn,
                calib_encoder=calib_encoder,
                calib_min=calib_min,
                calib_max=calib_max,
                calib_center=calib_center,
                rows=rows,
            )
            self._pages[tab_id] = ui
            self._tabs.addTab(page_widget, "")

    def _build_rows(
        self,
        grid: QGridLayout,
        rows: dict[str, tuple[QComboBox, QCheckBox, QLabel]],
        tab_id: str,
    ) -> None:
        row_index = 0
        for enc_id in ACP_ENCODER_IDS:
            enc_label = QLabel(enc_id)
            hw_label = QLabel(ACP_ENCODER_HARDWARE_LABELS.get(enc_id, enc_id))
            hw_label.setStyleSheet("color: #ccd9e8; font-weight: 600;")

            combo = QComboBox()
            combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            populate_volume_combo_for_encoder(combo, enc_id, with_status=False)
            combo.currentIndexChanged.connect(
                lambda _idx, key=tab_id, enc=enc_id, box=combo: self._on_target_changed(key, enc, box)
            )

            active = QLabel()
            active.setStyleSheet("color: #8aa0b5;")
            active.setWordWrap(True)
            lock = QCheckBox()
            lock.toggled.connect(
                lambda checked, key=tab_id, enc=enc_id: self._on_hard_lock_changed(key, enc, checked)
            )

            grid.addWidget(enc_label, row_index, 0)
            grid.addWidget(hw_label, row_index, 1)
            grid.addWidget(combo, row_index, 2)
            grid.addWidget(lock, row_index, 3)
            grid.addWidget(active, row_index, 4)
            rows[enc_id] = (combo, lock, active)
            row_index += 1

    def _source_for_tab(self, tab_id: str) -> str:
        return "ACP-FO" if tab_id == "acp_tab_b" else "ACP"

    def _sync_page_from_settings(self, tab_id: str) -> None:
        source = self._source_for_tab(tab_id)
        page = self._pages[tab_id]
        for enc_id, (combo, lock, active) in page.rows.items():
            target_id = self._settings.acp_encoder_volume_target(enc_id, source)
            if not target_id:
                target_id = DEFAULT_ENCODER_TARGETS.get(enc_id, "none")
            idx = combo.findData(target_id)
            combo.blockSignals(True)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                fallback = combo.findData(DEFAULT_ENCODER_TARGETS.get(enc_id, "none"))
                combo.setCurrentIndex(fallback if fallback >= 0 else 1)
            combo.blockSignals(False)
            lock.blockSignals(True)
            lock.setChecked(self._settings.acp_encoder_hard_lock(enc_id, source))
            lock.blockSignals(False)
            self._update_active_label(enc_id, target_id, active)
        profile_idx = page.profile_combo.findData(self._settings.acp_response_profile(source))
        page.profile_combo.setCurrentIndex(profile_idx if profile_idx >= 0 else 0)
        page.windows_priority.setChecked(self._settings.acp_windows_audio_priority(source))
        page.dual_ratio.setValue(self._settings.acp_dual_write_ratio(source))
        self._load_calibration_controls(tab_id)

    def _on_target_changed(self, tab_id: str, enc_id: str, combo: QComboBox) -> None:
        target_id = combo.currentData()
        if not target_id:
            return
        target_id = str(target_id)
        source = self._source_for_tab(tab_id)
        self._settings.set_acp_encoder_volume_target(enc_id, target_id, source)
        active = self._pages[tab_id].rows[enc_id][2]
        self._update_active_label(enc_id, target_id, active)

    def _on_hard_lock_changed(self, tab_id: str, enc_id: str, checked: bool) -> None:
        source = self._source_for_tab(tab_id)
        self._settings.set_acp_encoder_hard_lock(enc_id, checked, source)

    def _on_profile_changed(self, tab_id: str, box: QComboBox) -> None:
        source = self._source_for_tab(tab_id)
        self._settings.set_acp_response_profile(str(box.currentData() or "stable"), source)

    def _on_windows_priority_changed(self, tab_id: str, checked: bool) -> None:
        source = self._source_for_tab(tab_id)
        self._settings.set_acp_windows_audio_priority(bool(checked), source)

    def _on_dual_ratio_changed(self, tab_id: str, value: float) -> None:
        source = self._source_for_tab(tab_id)
        self._settings.set_acp_dual_write_ratio(float(value), source)

    def _start_quick_test(self, tab_id: str) -> None:
        from app.services.acp_diagnostics import acp_diag_store

        source = self._source_for_tab(tab_id)
        acp_diag_store().start_quick_test(source, duration_sec=20.0)

    def _export_recorder(self, tab_id: str) -> None:
        from app.services.acp_diagnostics import acp_diag_store

        _ = tab_id
        path = acp_diag_store().export_recent_jsonl()
        self._audio_routing_status.setStyleSheet("color: #7cb88a;")
        self._audio_routing_status.setText(f"ACP Recorder exportiert: {path}")

    def _on_calib_encoder_changed(self, tab_id: str) -> None:
        self._load_calibration_controls(tab_id)

    def _load_calibration_controls(self, tab_id: str) -> None:
        source = self._source_for_tab(tab_id)
        page = self._pages[tab_id]
        enc_id = str(page.calib_encoder.currentData() or "ENC1")
        min_v, max_v, center_v = self._settings.acp_encoder_calibration(enc_id, source)
        for box, value in (
            (page.calib_min, min_v),
            (page.calib_max, max_v),
            (page.calib_center, center_v),
        ):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)

    def _save_calibration(self, tab_id: str) -> None:
        source = self._source_for_tab(tab_id)
        page = self._pages[tab_id]
        enc_id = str(page.calib_encoder.currentData() or "ENC1")
        self._settings.set_acp_encoder_calibration(
            enc_id,
            min_value=float(page.calib_min.value()),
            max_value=float(page.calib_max.value()),
            center_value=float(page.calib_center.value()),
            source=source,
        )

    def _refresh_overlay_for_tab(self, tab_id: str) -> None:
        from app.services.acp_diagnostics import acp_diag_store

        page = self._pages[tab_id]
        source = self._source_for_tab(tab_id)
        health = acp_diag_store().health_snapshot().get(source)
        if health is not None:
            last_age = 0.0
            if health.last_response_at > 0:
                import time as _time

                last_age = max(0.0, _time.time() - float(health.last_response_at))
            page.health.setText(
                f"RAW:{health.raw_value if health.raw_value is not None else '-'} | "
                f"dir:{health.direction:+d} | target:{health.target or '-'} | "
                f"lvar:{health.written_lvar or '-'} | last:{last_age:0.1f}s"
            )
        active, stats, left = acp_diag_store().quick_test_status(source)
        if active:
            page.quick_test_status.setStyleSheet("color: #f0ad4e;")
            enc_bits: list[str] = []
            for enc_id in ACP_ENCODER_IDS:
                enc = stats.get("encoders", {}).get(enc_id, {})
                e = 1 if int(enc.get("events", 0)) > 0 else 0
                r = 1 if int(enc.get("routed", 0)) > 0 else 0
                s = 1 if int(enc.get("sim_write", 0)) > 0 else 0
                enc_bits.append(f"{enc_id}[{e}{r}{s}]")
            page.quick_test_status.setText(
                f"Quick-Test: {left:0.1f}s · E:{stats['events']} R:{stats['routed']} S:{stats['sim_write']} B:{stats['blocked']}"
                + " · "
                + " ".join(enc_bits)
            )
        else:
            ok = stats["events"] > 0 and stats["routed"] > 0 and stats["sim_write"] > 0
            page.quick_test_status.setStyleSheet("color: #7cb88a;" if ok else "color: #8aa0b5;")
            page.quick_test_status.setText(
                f"Quick-Test: {'OK' if ok else 'idle'} · E:{stats['events']} R:{stats['routed']} S:{stats['sim_write']}"
            )

    def _update_active_label(self, enc_id: str, target_id: str, label: QLabel) -> None:
        target = resolve_target(target_id)
        display = _target_combo_label(target_id, with_status=False) if target else "—"
        text = tr("sound.active_controls").format(
            label=f"{ACP_ENCODER_HARDWARE_LABELS.get(enc_id, enc_id)} → {display}"
        )
        if target is None or target.kind == "none":
            label.setStyleSheet("color: #8aa0b5;")
            label.setText(text)
            return

        if target.kind == "fenix_lvar":
            label.setStyleSheet("color: #7cb88a;")
            label.setText(text + " · " + tr("sound.status.fenix_ready"))
            return

        if target.kind == "swr":
            from app.services.swr_volume_router import swr_volume

            pct_val = swr_volume()
            label.setStyleSheet("color: #7cb88a;")
            detail = tr("sound.status.swr_ready")
            if pct_val is not None:
                detail += f" · {int(round(pct_val * 100))}%"
            label.setText(text + " · " + detail)
            return

        status = get_app_volume_status(
            target.app_patterns,
            process_patterns=target.process_patterns,
        )
        if status.running:
            label.setStyleSheet("color: #7cb88a;")
            detail = tr("sound.status.running")
            if status.process_names:
                detail += " · " + ", ".join(status.process_names[:2])
            if status.volume is not None:
                detail += f" · {int(round(status.volume * 100))}%"
            label.setText(text + " · " + detail)
            return

        label.setStyleSheet("color: #f0ad4e;")
        label.setText(text + " · " + tr("sound.status.stopped"))

    def _reset_defaults(self) -> None:
        current_widget = self._tabs.currentWidget()
        tab_id = "acp_tab_a"
        for key, page in self._pages.items():
            if page.widget is current_widget:
                tab_id = key
                break
        source = self._source_for_tab(tab_id)
        for enc_id, target_id in DEFAULT_ENCODER_TARGETS.items():
            self._settings.set_acp_encoder_volume_target(enc_id, target_id, source)
        self._sync_page_from_settings(tab_id)

    # ------------------------------------------------------------------
    # Audio-Routing Einstellungen (Add-on — Reiter A/B unverändert)
    # ------------------------------------------------------------------

    def _init_audio_routing_devices(self) -> None:
        """Windows-Gerätenamen für Pilot / Copilot / Lautsprecher je ACP-Profil."""
        self._audio_routing_source = self._settings.acp_audio_routing_source()
        self._load_audio_routing_device_vars(self._audio_routing_source)

    def _load_audio_routing_device_vars(self, source: str) -> None:
        self.headset_pilot_out = self._settings.acp_audio_routing_device("pilot_out", source)
        self.headset_pilot_in = self._settings.acp_audio_routing_device("pilot_in", source)
        self.headset_copilot_out = self._settings.acp_audio_routing_device("copilot_out", source)
        self.headset_copilot_in = self._settings.acp_audio_routing_device("copilot_in", source)
        self.lautsprecher_out = self._settings.acp_audio_routing_device("speaker_out", source)

    def _build_audio_routing_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self._audio_routing_hint = QLabel()
        self._audio_routing_hint.setWordWrap(True)
        self._audio_routing_hint.setStyleSheet("color: #8aa0b5;")
        layout.addWidget(self._audio_routing_hint)

        source_row = QHBoxLayout()
        self._audio_routing_source_label = QLabel()
        self._audio_routing_source_combo = QComboBox()
        self._audio_routing_source_combo.addItem("", "ACP")
        self._audio_routing_source_combo.addItem("", "ACP-FO")
        self._audio_routing_source_combo.currentIndexChanged.connect(
            self._on_audio_routing_source_changed
        )
        source_row.addWidget(self._audio_routing_source_label)
        source_row.addWidget(self._audio_routing_source_combo)
        source_row.addStretch()
        layout.addLayout(source_row)

        form = QFormLayout()
        form.setSpacing(8)

        self._audio_routing_fields: dict[str, QComboBox] = {}
        for key, attr in (
            ("pilot_out", "headset_pilot_out"),
            ("pilot_in", "headset_pilot_in"),
            ("copilot_out", "headset_copilot_out"),
            ("copilot_in", "headset_copilot_in"),
            ("speaker_out", "lautsprecher_out"),
        ):
            label = QLabel()
            combo = QComboBox()
            combo.setEditable(True)
            combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            combo.lineEdit().setText(getattr(self, attr))
            combo.currentTextChanged.connect(
                lambda text, k=key, a=attr: self._on_audio_routing_device_changed(k, a, text)
            )
            form.addRow(label, combo)
            self._audio_routing_fields[key] = combo
            setattr(self, f"_audio_routing_lbl_{key}", label)

        layout.addLayout(form)

        test_row = QHBoxLayout()
        self._btn_test_pilot = QPushButton()
        self._btn_test_pilot.clicked.connect(lambda: self.route_acp_audio("VATSIM", "PILOT"))
        self._btn_test_copilot = QPushButton()
        self._btn_test_copilot.clicked.connect(lambda: self.route_acp_audio("VATSIM", "COPILOT"))
        self._btn_test_speaker = QPushButton()
        self._btn_test_speaker.clicked.connect(lambda: self.route_acp_audio("MSFS", "SPEAKER"))
        test_row.addWidget(self._btn_test_pilot)
        test_row.addWidget(self._btn_test_copilot)
        test_row.addWidget(self._btn_test_speaker)
        test_row.addStretch()
        layout.addLayout(test_row)

        self._audio_routing_status = QLabel()
        self._audio_routing_status.setWordWrap(True)
        self._audio_routing_status.setStyleSheet("color: #8aa0b5;")
        layout.addWidget(self._audio_routing_status)
        layout.addStretch()

        self._audio_routing_tab_index = self._tabs.addTab(page, "")

        idx = self._audio_routing_source_combo.findData(self._audio_routing_source)
        self._audio_routing_source_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _audio_routing_source_value(self) -> str:
        data = self._audio_routing_source_combo.currentData()
        return str(data or "ACP")

    def _set_audio_routing_source_combo_text(self) -> None:
        idx_acp = self._audio_routing_source_combo.findData("ACP")
        idx_fo = self._audio_routing_source_combo.findData("ACP-FO")
        if idx_acp >= 0:
            self._audio_routing_source_combo.setItemText(
                idx_acp, tr("sound.audio_routing.acp_source.acp")
            )
        if idx_fo >= 0:
            self._audio_routing_source_combo.setItemText(
                idx_fo, tr("sound.audio_routing.acp_source.acp_fo")
            )

    def _sync_audio_routing_fields_from_settings(self) -> None:
        if not hasattr(self, "_audio_routing_fields"):
            return
        source = self._audio_routing_source_value()
        self._load_audio_routing_device_vars(source)
        attr_by_key = {
            "pilot_out": "headset_pilot_out",
            "pilot_in": "headset_pilot_in",
            "copilot_out": "headset_copilot_out",
            "copilot_in": "headset_copilot_in",
            "speaker_out": "lautsprecher_out",
        }
        for key, combo in self._audio_routing_fields.items():
            combo.blockSignals(True)
            combo.setEditText(getattr(self, attr_by_key[key]))
            combo.blockSignals(False)

    def _on_audio_routing_source_changed(self, _index: int = 0) -> None:
        source = self._audio_routing_source_value()
        self._audio_routing_source = source
        self._settings.set_acp_audio_routing_source(source)
        self._sync_audio_routing_fields_from_settings()

    def _retranslate_audio_routing_tab(self) -> None:
        if not hasattr(self, "_audio_routing_tab_index"):
            return
        self._tabs.setTabText(self._audio_routing_tab_index, tr("sound.subtab.audio_routing"))
        self._audio_routing_hint.setText(tr("sound.audio_routing.hint"))
        self._audio_routing_source_label.setText(tr("sound.audio_routing.acp_source"))
        self._set_audio_routing_source_combo_text()
        label_keys = {
            "pilot_out": "sound.audio_routing.pilot_out",
            "pilot_in": "sound.audio_routing.pilot_in",
            "copilot_out": "sound.audio_routing.copilot_out",
            "copilot_in": "sound.audio_routing.copilot_in",
            "speaker_out": "sound.audio_routing.speaker_out",
        }
        for key, i18n_key in label_keys.items():
            label = getattr(self, f"_audio_routing_lbl_{key}", None)
            if label is not None:
                label.setText(tr(i18n_key))
        self._btn_test_pilot.setText(tr("sound.audio_routing.test_pilot"))
        self._btn_test_copilot.setText(tr("sound.audio_routing.test_copilot"))
        self._btn_test_speaker.setText(tr("sound.audio_routing.test_speaker"))
        if pycaw_available():
            self._audio_routing_status.setStyleSheet("color: #7cb88a;")
            self._audio_routing_status.setText(tr("sound.audio_routing.status_ready"))
        else:
            self._audio_routing_status.setStyleSheet("color: #f0ad4e;")
            self._audio_routing_status.setText(tr("sound.audio_routing.status_missing"))

    def _refresh_audio_routing_device_lists(self) -> None:
        if not hasattr(self, "_audio_routing_fields"):
            return
        render_names = list_audio_devices(capture=False)
        capture_names = list_audio_devices(capture=True)
        lists = {
            "pilot_out": render_names,
            "copilot_out": render_names,
            "speaker_out": render_names,
            "pilot_in": capture_names,
            "copilot_in": capture_names,
        }
        attr_by_key = {
            "pilot_out": "headset_pilot_out",
            "pilot_in": "headset_pilot_in",
            "copilot_out": "headset_copilot_out",
            "copilot_in": "headset_copilot_in",
            "speaker_out": "lautsprecher_out",
        }
        for key, combo in self._audio_routing_fields.items():
            current = combo.currentText().strip() or getattr(self, attr_by_key[key])
            combo.blockSignals(True)
            combo.clear()
            for name in lists.get(key, []):
                combo.addItem(name)
            combo.setEditText(current)
            combo.blockSignals(False)

    def _on_audio_routing_device_changed(self, key: str, attr: str, text: str) -> None:
        value = str(text or "").strip()
        source = self._audio_routing_source_value()
        setattr(self, attr, value)
        self._settings.set_acp_audio_routing_device(key, value, source)

    def route_acp_audio(
        self,
        app_name: str,
        target: str,
        *,
        acp_source: str | None = None,
    ) -> bool:
        """
        Hardware-Signal verarbeiten (z. B. app_name='VATSIM', target='PILOT').

        acp_source: 'ACP' (Captain/links) oder 'ACP-FO' (First Officer/rechts)
        """
        source = acp_source or getattr(self, "_audio_routing_source", "ACP")
        pilot_out = self._settings.acp_audio_routing_device("pilot_out", source)
        pilot_in = self._settings.acp_audio_routing_device("pilot_in", source)
        copilot_out = self._settings.acp_audio_routing_device("copilot_out", source)
        copilot_in = self._settings.acp_audio_routing_device("copilot_in", source)
        speaker_out = self._settings.acp_audio_routing_device("speaker_out", source)
        ok, message = route_windows_audio(
            target,
            pilot_out=pilot_out,
            pilot_in=pilot_in,
            copilot_out=copilot_out,
            copilot_in=copilot_in,
            speaker_out=speaker_out,
            app_name=str(app_name or ""),
        )
        if hasattr(self, "_audio_routing_status"):
            self._audio_routing_status.setStyleSheet("color: #7cb88a;" if ok else "color: #f0ad4e;")
            self._audio_routing_status.setText(message)
        return ok
