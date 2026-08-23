from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import Translator, tr
from app.models.panels import PANEL_BY_NAME
from app.services.firmware_updater import FirmwareReleaseInfo, FirmwareUpdater, PanelFirmwareStatus
from app.services.settings_manager import DEFAULT_GITHUB_REPO, SettingsManager


class _CheckUpdatesWorker(QThread):
    finished_check = Signal(object, object)

    def __init__(self, updater: FirmwareUpdater, repo: str) -> None:
        super().__init__()
        self._updater = updater
        self._repo = repo

    def run(self) -> None:
        try:
            release = self._updater.fetch_latest_release(self._repo)
            rows = self._updater.build_status(release)
            self.finished_check.emit(release, rows)
        except Exception as exc:
            self.finished_check.emit(None, exc)


class _DownloadWorker(QThread):
    finished_download = Signal(str, object)

    def __init__(
        self,
        updater: FirmwareUpdater,
        panel_name: str,
        release: FirmwareReleaseInfo,
        save_dir: str = "",
    ) -> None:
        super().__init__()
        self._updater = updater
        self._panel_name = panel_name
        self._release = release
        self._save_dir = save_dir

    def run(self) -> None:
        try:
            path = self._updater.download_panel_firmware(
                self._panel_name,
                self._release,
                save_dir=self._save_dir or None,
            )
            self.finished_download.emit(self._panel_name, path)
        except Exception as exc:
            self.finished_download.emit(self._panel_name, exc)


class FirmwareUpdatesTab(QWidget):
    def __init__(
        self,
        settings: SettingsManager | None = None,
        *,
        simple_mode: bool = False,
        on_firmware_downloaded=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._simple_mode = simple_mode
        self._on_firmware_downloaded = on_firmware_downloaded
        self._translator = Translator.instance()
        self._updater = FirmwareUpdater(github_only=simple_mode)
        self._release: FirmwareReleaseInfo | None = None
        self._rows: list[PanelFirmwareStatus] = []
        self._workers: list[QThread] = []
        self._table_columns = 5 if simple_mode else 5
        self._pending_save_dir = ""
        self._bulk_download_queue: list[str] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        if self._simple_mode:
            self._info_bar = QFrame()
            self._info_bar.setObjectName("infoBar")
            info_layout = QVBoxLayout(self._info_bar)
            info_layout.setContentsMargins(14, 12, 14, 12)
            info_layout.setSpacing(8)

            self._github_hint = QLabel()
            self._github_hint.setObjectName("infoBarHint")
            self._github_hint.setWordWrap(True)
            info_layout.addWidget(self._github_hint)

            repo_row = QHBoxLayout()
            self._repo_badge = QLabel()
            self._repo_badge.setObjectName("repoBadge")
            repo_row.addWidget(self._repo_badge, stretch=1)

            self._check_button = QPushButton()
            self._check_button.clicked.connect(self._check_updates)
            repo_row.addWidget(self._check_button)

            self._download_all_button = QPushButton()
            self._download_all_button.clicked.connect(self._download_all_updates)
            self._download_all_button.setEnabled(False)
            repo_row.addWidget(self._download_all_button)
            info_layout.addLayout(repo_row)

            self._summary_label = QLabel()
            self._summary_label.setObjectName("infoBarSummary")
            self._summary_label.setWordWrap(True)
            info_layout.addWidget(self._summary_label)

            self._release_label = QLabel()
            self._release_label.setObjectName("infoBarMeta")
            self._release_label.setWordWrap(True)
            info_layout.addWidget(self._release_label)

            root.addWidget(self._info_bar)

            self._group = QGroupBox()
            layout = QVBoxLayout(self._group)
            self._table = QTableWidget(0, self._table_columns)
            layout.addWidget(self._table)

            self._repo_label = QLabel()
            self._repo_input = QLineEdit()
            self._repo_path_label = QLabel()
            self._repo_path_input = QLineEdit()
            self._repo_path_browse_button = QPushButton()
            self._repo_init_button = QPushButton()
            self._repo_path_hint = QLabel()
        else:
            self._group = QGroupBox()
            layout = QVBoxLayout(self._group)

            self._github_hint = QLabel()
            self._github_hint.setWordWrap(True)
            layout.addWidget(self._github_hint)

            self._repo_label = QLabel()
            layout.addWidget(self._repo_label)

            repo_row = QHBoxLayout()
            self._repo_input = QLineEdit()
            self._repo_input.setReadOnly(True)
            self._repo_input.setText(DEFAULT_GITHUB_REPO)
            repo_row.addWidget(self._repo_input, stretch=1)

            self._check_button = QPushButton()
            self._check_button.clicked.connect(self._check_updates)
            repo_row.addWidget(self._check_button)

            self._download_all_button = QPushButton()
            self._download_all_button.clicked.connect(self._download_all_updates)
            self._download_all_button.setEnabled(False)
            repo_row.addWidget(self._download_all_button)
            layout.addLayout(repo_row)

            self._repo_path_label = QLabel()
            layout.addWidget(self._repo_path_label)

            repo_path_row = QHBoxLayout()
            self._repo_path_input = QLineEdit()
            repo_path_row.addWidget(self._repo_path_input, stretch=1)
            self._repo_path_browse_button = QPushButton()
            self._repo_path_browse_button.clicked.connect(self._browse_repo_path)
            repo_path_row.addWidget(self._repo_path_browse_button)
            self._repo_init_button = QPushButton()
            self._repo_init_button.clicked.connect(self._init_repo_structure)
            repo_path_row.addWidget(self._repo_init_button)
            layout.addLayout(repo_path_row)

            self._repo_path_hint = QLabel()
            self._repo_path_hint.setWordWrap(True)
            layout.addWidget(self._repo_path_hint)

            self._release_label = QLabel()
            layout.addWidget(self._release_label)

            self._table = QTableWidget(0, self._table_columns)

        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setStretchLastSection(False)
        self._table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        if self._simple_mode:
            self._table.horizontalHeader().setSectionResizeMode(
                0, QHeaderView.ResizeMode.Stretch
            )
            self._table.horizontalHeader().setSectionResizeMode(
                4, QHeaderView.ResizeMode.Stretch
            )
        else:
            self._table.horizontalHeader().setStretchLastSection(True)

        if not self._simple_mode:
            layout.addWidget(self._table)

        root.addWidget(self._group, stretch=1)

        self._load_values()
        self.retranslate_ui()
        self._translator.language_changed.connect(self.retranslate_ui)

    @property
    def updater(self) -> FirmwareUpdater:
        return self._updater

    def panel_label_map(self) -> dict[str, str]:
        """profile_key → Anzeigename (wie GitHub-Manifest)."""
        result: dict[str, str] = {}
        for row in self._rows:
            spec = PANEL_BY_NAME.get(row.panel_name)
            if spec is None:
                continue
            title = (row.title or row.panel_name).strip()
            result[spec.profile_key] = title
        if not result:
            for row in self._rows:
                spec = PANEL_BY_NAME.get(row.panel_name)
                if spec:
                    result[spec.profile_key] = row.panel_name
        return result

    def check_updates_on_startup(self) -> None:
        if self._simple_mode:
            self._check_updates()

    def _load_values(self) -> None:
        self._settings.set_github_repo(DEFAULT_GITHUB_REPO)
        self._repo_input.setText(DEFAULT_GITHUB_REPO)
        if not self._simple_mode:
            repo_path = self._settings.firmware_repo_path
            if not repo_path:
                repo_path = self._default_local_firmware_dir()
            self._repo_path_input.setText(repo_path)
            if repo_path:
                self._settings.set_firmware_repo_path(repo_path)
        self._populate_table(self._updater.build_status(None))
        self._update_summary(None)

    def _default_local_firmware_dir(self) -> str:
        candidates = [
            Path.cwd().parent / "firmware",
            Path.cwd() / "firmware",
            Path.cwd() / "firmware-repo",
        ]
        for cand in candidates:
            panels = cand / "panels"
            if panels.is_dir():
                return str(cand.resolve())
        return str((Path.cwd() / "firmware").resolve())

    def retranslate_ui(self) -> None:
        self._group.setTitle(tr("fw_updater.table.title"))
        hint_key = "fw_updater.updates.hint" if self._simple_mode else "settings.github_hint"
        self._github_hint.setText(tr(hint_key))
        if self._simple_mode:
            self._repo_badge.setText(tr("fw_updater.repo.online"))
        self._repo_label.setText(tr("settings.github_repo"))
        self._repo_path_label.setText(tr("settings.firmware_repo_path"))
        self._repo_path_input.setPlaceholderText(tr("settings.firmware_repo_path_placeholder"))
        self._repo_path_browse_button.setText(tr("settings.browse"))
        self._repo_init_button.setText(tr("settings.firmware_repo_init"))
        self._repo_path_hint.setText(tr("settings.firmware_repo_hint"))
        self._check_button.setText(tr("settings.check_updates"))
        self._download_all_button.setText(tr("settings.download_all"))

        headers = [
            tr("fw_updater.col.panel"),
            tr("fw_updater.col.file"),
            tr("fw_updater.col.version"),
            tr("fw_updater.col.status"),
            tr("fw_updater.col.action"),
        ]
        self._table.setHorizontalHeaderLabels(headers)
        self._refresh_table_texts()
        self._update_summary(self._release)

    def _panel_display_name(self, row: PanelFirmwareStatus) -> str:
        title = (row.title or "").strip()
        return title or row.panel_name

    def _display_version(self, row: PanelFirmwareStatus) -> str:
        value = (row.remote_version or "").strip()
        if not value or value == "—":
            return "—"
        if value.startswith("v"):
            return value
        return tr("fw_updater.local.version", version=value)

    def _refresh_table_texts(self) -> None:
        for row_index, row in enumerate(self._rows):
            panel_item = self._table.item(row_index, 0)
            if panel_item:
                panel_item.setText(self._panel_display_name(row))
            file_item = self._table.item(row_index, 1)
            if file_item:
                file_item.setText(row.filename)
            version_item = self._table.item(row_index, 2)
            if version_item:
                version_item.setText(self._display_version(row))
            status_item = self._table.item(row_index, 3)
            if status_item:
                status_item.setText(self._status_label(row))
            action_widget = self._table.cellWidget(row_index, 4)
            if isinstance(action_widget, QWidget):
                for button in action_widget.findChildren(QPushButton):
                    if button.objectName() == "firmwareActionButton":
                        self._configure_download_button(button, row)
                    elif button.objectName() == "firmwareDesktopButton":
                        self._configure_desktop_button(button, row)

    def _populate_table(self, rows: list[PanelFirmwareStatus]) -> None:
        self._rows = rows
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            panel_item = QTableWidgetItem(self._panel_display_name(row))
            panel_item.setToolTip(row.description or row.panel_name)
            self._table.setItem(row_index, 0, panel_item)
            self._table.setItem(row_index, 1, QTableWidgetItem(row.filename))
            self._table.setItem(row_index, 2, QTableWidgetItem(self._display_version(row)))
            self._table.setItem(row_index, 3, QTableWidgetItem(self._status_label(row)))
            self._table.setCellWidget(row_index, 4, self._build_action_widget(row))
            self._table.setRowHeight(row_index, 48)

    def _build_action_widget(self, row: PanelFirmwareStatus) -> QWidget:
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(6)

        download_btn = QPushButton()
        download_btn.setObjectName("firmwareActionButton")
        download_btn.setMinimumWidth(108)
        download_btn.clicked.connect(
            lambda checked=False, panel=row.panel_name: self._download_panel(panel)
        )
        self._configure_download_button(download_btn, row)
        layout.addWidget(download_btn)

        desktop_btn = QPushButton()
        desktop_btn.setObjectName("firmwareDesktopButton")
        desktop_btn.setMinimumWidth(96)
        desktop_btn.clicked.connect(
            lambda checked=False, panel=row.panel_name: self._export_to_desktop(panel)
        )
        self._configure_desktop_button(desktop_btn, row)
        layout.addWidget(desktop_btn)
        layout.addStretch(1)
        return holder

    def _configure_download_button(self, button: QPushButton, row: PanelFirmwareStatus) -> None:
        if not row.on_github:
            button.setText(tr("fw_updater.status.not_online"))
            button.setEnabled(False)
        elif row.update_available:
            button.setText(tr("settings.download"))
            button.setEnabled(True)
        elif row.local_path:
            button.setText(tr("fw_updater.action.redownload"))
            button.setEnabled(True)
        else:
            button.setText(tr("settings.download"))
            button.setEnabled(True)

    def _configure_desktop_button(self, button: QPushButton, row: PanelFirmwareStatus) -> None:
        button.setText(tr("fw_updater.action.desktop"))
        button.setEnabled(bool(row.local_path))

    def _status_label(self, row: PanelFirmwareStatus) -> str:
        if not row.on_github:
            return tr("fw_updater.status.not_online")
        if row.update_available:
            return tr("settings.status.update_available")
        if row.local_path:
            return tr("settings.status.downloaded")
        return tr("settings.status.available_online")

    def _update_summary(self, release: FirmwareReleaseInfo | None) -> None:
        if not self._simple_mode:
            return
        if not self._rows:
            self._summary_label.setText(tr("fw_updater.summary.empty"))
            return
        on_online = sum(1 for row in self._rows if row.on_github)
        updates = sum(1 for row in self._rows if row.update_available and row.on_github)
        downloaded = sum(1 for row in self._rows if row.local_path)
        self._summary_label.setText(
            tr(
                "fw_updater.summary",
                total=len(self._rows),
                online=on_online,
                updates=updates,
                downloaded=downloaded,
            )
        )
        if release and release.panel_meta:
            manifest_version = str(release.tag or "").strip()
            if manifest_version:
                self._repo_badge.setText(tr("fw_updater.repo.online_synced"))

    def _export_to_desktop(self, panel_name: str) -> None:
        folder = self._prompt_save_directory()
        if not folder:
            return
        try:
            dest = self._updater.export_to_folder(panel_name, folder)
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("fw_updater.action.desktop"),
                tr("fw_updater.desktop.failed", error=str(exc)),
            )
            return
        QMessageBox.information(
            self,
            tr("fw_updater.action.desktop"),
            tr("fw_updater.download_saved", path=str(dest)),
        )

    def _default_save_directory(self) -> str:
        saved = self._settings.firmware_download_dir
        if saved:
            return saved
        desktop = Path.home() / "Desktop"
        return str(desktop) if desktop.is_dir() else str(Path.home())

    def _prompt_save_directory(self, *, force: bool = False) -> str:
        if self._pending_save_dir and not force:
            return self._pending_save_dir
        start = self._default_save_directory()
        folder = QFileDialog.getExistingDirectory(
            self,
            tr("fw_updater.choose_save_folder"),
            start,
        )
        if not folder:
            return ""
        self._pending_save_dir = folder
        self._settings.set_firmware_download_dir(folder)
        return folder

    def _start_download(self, panel_name: str, save_dir: str) -> None:
        if self._release is None or not save_dir:
            return
        self._release_label.setText(tr("settings.downloading", panel=panel_name))
        worker = _DownloadWorker(self._updater, panel_name, self._release, save_dir)
        worker.finished_download.connect(self._on_download_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def _download_panel(self, panel_name: str) -> None:
        if self._release is None:
            return
        if not self._simple_mode:
            repo_path = self._repo_path_input.text().strip() or self._default_local_firmware_dir()
            if repo_path:
                self._settings.set_firmware_repo_path(repo_path)
        save_dir = self._prompt_save_directory()
        if not save_dir:
            return
        self._start_download(panel_name, save_dir)

    def _download_all_updates(self) -> None:
        if self._release is None:
            return
        panels = [
            row.panel_name
            for row in self._rows
            if row.update_available and row.on_github
        ]
        if not panels:
            return
        save_dir = self._prompt_save_directory(force=True)
        if not save_dir:
            return
        self._bulk_download_queue = panels[1:]
        self._start_download(panels[0], save_dir)

    def _on_download_finished(self, panel_name: str, result: object) -> None:
        if isinstance(result, Exception):
            self._release_label.setText(
                tr("settings.download_failed", panel=panel_name, error=str(result))
            )
            self._bulk_download_queue.clear()
            return

        version = self._release.tag if self._release else "?"
        if self._release and self._release.panel_meta and panel_name in self._release.panel_meta:
            version = self._release.panel_meta[panel_name].version
        self._release_label.setText(
            tr("fw_updater.download_saved", path=str(result))
        )
        if self._on_firmware_downloaded:
            self._on_firmware_downloaded(panel_name)
        if self._release:
            rows = self._updater.build_status(self._release)
            self._rows = rows
            self._populate_table(rows)
            self._update_summary(self._release)

        if self._bulk_download_queue and self._pending_save_dir:
            next_panel = self._bulk_download_queue.pop(0)
            self._start_download(next_panel, self._pending_save_dir)
        elif not self._bulk_download_queue:
            if self._pending_save_dir:
                QMessageBox.information(
                    self,
                    tr("settings.download"),
                    tr("fw_updater.download_all_done", folder=self._pending_save_dir),
                )

    def _browse_repo_path(self) -> None:
        start = self._repo_path_input.text().strip() or self._settings.firmware_repo_path
        path = QFileDialog.getExistingDirectory(
            self,
            tr("settings.firmware_repo_path"),
            start,
        )
        if path:
            self._repo_path_input.setText(path)

    def _init_repo_structure(self) -> None:
        repo_path = self._repo_path_input.text().strip()
        if not repo_path:
            QMessageBox.warning(
                self,
                tr("settings.title"),
                tr("settings.firmware_repo_path_missing"),
            )
            return
        try:
            created = self._updater.initialize_repo_structure(repo_path, copy_existing=True)
        except Exception as exc:
            QMessageBox.critical(
                self,
                tr("settings.title"),
                tr("settings.firmware_repo_init_failed", error=str(exc)),
            )
            return
        self._repo_path_input.setText(repo_path)
        self._settings.set_firmware_repo_path(repo_path)
        self._release_label.setText(
            tr("settings.firmware_repo_init_ok", count=len(created))
        )
        self._populate_table(self._updater.build_status(self._release))

    def _check_updates(self) -> None:
        repo = DEFAULT_GITHUB_REPO
        self._repo_input.setText(repo)

        self._check_button.setEnabled(False)
        self._release_label.setText(tr("settings.checking"))
        worker = _CheckUpdatesWorker(self._updater, repo)
        worker.finished_check.connect(self._on_check_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def _on_check_finished(self, release: object, payload: object) -> None:
        self._check_button.setEnabled(True)
        if isinstance(payload, Exception) or release is None:
            error = str(payload) if payload else "unknown"
            self._release_label.setText(tr("settings.check_failed", error=error))
            self._release = None
            self._populate_table(self._updater.build_status(None))
            self._update_summary(None)
            self._download_all_button.setEnabled(False)
            return

        self._release = release
        rows = payload if isinstance(payload, list) else self._updater.build_status(release)
        self._rows = rows
        version = str(getattr(release, "tag", "") or "").strip() or "—"
        self._release_label.setText(tr("fw_updater.check_ok", version=version))
        self._populate_table(rows)
        self._update_summary(release)
        has_updates = any(row.update_available and row.on_github for row in rows)
        self._download_all_button.setEnabled(has_updates)

    def _cleanup_worker(self, worker: QThread) -> None:
        if worker in self._workers:
            self._workers.remove(worker)
        worker.deleteLater()

    def shutdown(self) -> None:
        for worker in list(self._workers):
            if worker.isRunning():
                worker.wait(2500)
