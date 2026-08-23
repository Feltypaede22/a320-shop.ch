"""Flash-Session — Port-Freigabe, Backup, Bind, Resume (aus MainWindow ausgelagert)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.services.pcb_backup import backup_pcbs_json

if TYPE_CHECKING:
    from app.ui.tabs.pcbs_tab import PcbsTab


class FlashSessionCoordinator:
    def __init__(
        self,
        *,
        pcb_manager,
        fenix_bridge,
        pcbs: PcbsTab,
        pro_micro_flash_getter,
        autoconnect,
        mcdu_autoconnect,
        fcu_autoconnect,
        mcdu_fenix_bridge,
        fcu_fenix_bridge,
        loaded_hardware: list,
        on_log_usb_warnings,
    ) -> None:
        self._pcb_manager = pcb_manager
        self._fenix_bridge = fenix_bridge
        self._pcbs = pcbs
        self._get_pro_micro_flash = pro_micro_flash_getter
        self._autoconnect = autoconnect
        self._mcdu_autoconnect = mcdu_autoconnect
        self._fcu_autoconnect = fcu_autoconnect
        self._mcdu_fenix_bridge = mcdu_fenix_bridge
        self._fcu_fenix_bridge = fcu_fenix_bridge
        self._loaded_hardware = loaded_hardware
        self._on_log_usb_warnings = on_log_usb_warnings
        self._flash_bind_attempts: dict[str, int] = {}

    def release_ports_for_flash(self) -> None:
        from app.services.pro_micro_flasher import ProMicroFlasher
        from app.services.serial_devices import begin_flash_session

        backup_path = backup_pcbs_json(tag="flash")
        if backup_path:
            self._pcbs.append_log(f"Backup: {backup_path.name}", "info")

        begin_flash_session()
        flasher = ProMicroFlasher(Path.cwd())
        flasher._stop_stale_avrdude()
        self._autoconnect.pause()
        self._mcdu_autoconnect.pause()
        self._fcu_autoconnect.pause()
        self._mcdu_fenix_bridge.stop()
        self._fcu_fenix_bridge.stop()
        self._pcbs.pause_polling()
        self._pcb_manager.cancel_pending_refresh()
        connected = self._pcb_manager.connected_boards()
        self._fenix_bridge.shutdown(connected, skip_serial_shutdown=True)
        self._get_pro_micro_flash().shutdown()

        self._pcb_manager.invalidate_probe_cache()
        flash_port = self._get_pro_micro_flash().selected_serial_port()
        ports_to_release: set[str] = set()
        if flash_port:
            ports_to_release.add(flash_port.upper())
        for device in flasher.detect_devices():
            if device.serial_port:
                ports_to_release.add(device.serial_port.upper())
        for board in connected:
            if board.serial_port:
                ports_to_release.add(board.serial_port.upper())

        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            QApplication.processEvents()
            if (
                not self._fenix_bridge.is_running
                and not self._fenix_bridge.is_busy
                and self._pcb_manager.wait_until_idle(timeout=0.2)
            ):
                break
            time.sleep(0.1)
        self._pcb_manager.wait_until_idle(timeout=5.0)
        worker = self._fenix_bridge._worker
        if worker is not None:
            worker.release_serial_ports()
        for port in sorted(ports_to_release):
            for baud in (115200, 57600, 1200):
                flasher._release_serial_port(port, baud=baud)
            flasher.wait_for_port_free(port, timeout=8.0)
        time.sleep(1.5)

    def end_flash_session(self) -> None:
        from app.services.serial_devices import end_flash_session

        end_flash_session()

    def resume_after_flash(self) -> None:
        QTimer.singleShot(12000, self.finish_resume_after_flash)

    def register_flashed_panel(self, profile_key: str, serial_port: str) -> None:
        from app.services.pro_micro_flasher import FIRMWARE_PROFILES, PROFILE_MODULE_NAMES

        module_name = PROFILE_MODULE_NAMES.get(profile_key)
        if not module_name:
            return

        profile = FIRMWARE_PROFILES.get(profile_key)
        display_name = profile.label if profile else module_name

        hardware = next(
            (item for item in self._loaded_hardware if item.module_name == module_name),
            None,
        )
        if hardware:
            board = self._pcb_manager.register_from_hardware(
                hardware,
                display_name=display_name,
            )
        else:
            board = self._pcb_manager.ensure_board_for_module(
                module_name,
                display_name=display_name,
                controller="pro_micro",
            )

        self._flash_bind_attempts[board.id] = 0
        self.schedule_flash_bind(board.id, serial_port, display_name)

    def register_flashed_throttle(self, serial_port: str) -> None:
        from app.services.mega_flasher import THROTTLE_MODULE_NAME

        board = self._pcb_manager.ensure_board_for_module(
            THROTTLE_MODULE_NAME,
            display_name="PED Throttle",
            controller="arduino_mega",
        )
        self._flash_bind_attempts[board.id] = 0
        self.schedule_flash_bind(board.id, serial_port, "PED Throttle")

    def schedule_flash_bind(
        self,
        board_id: str,
        serial_port: str,
        display_name: str,
    ) -> None:
        from app.services.mega_flasher import MegaFlasher
        from app.services.pro_micro_flasher import ProMicroFlasher, RESTART_TO_APP_HINT

        attempt = self._flash_bind_attempts.get(board_id, 0)
        board = next(
            (item for item in self._pcb_manager.boards if item.id == board_id),
            None,
        )
        bind_port = serial_port
        mode = "application"
        discovered = serial_port
        if board and board.controller == "arduino_mega":
            mega = MegaFlasher(Path.cwd())
            recovered, _note = mega._recover_after_flash(serial_port, timeout=3.0)
            if recovered:
                bind_port = recovered
        else:
            flasher = ProMicroFlasher(Path.cwd())
            discovered, mode = flasher.find_pro_micro_port(serial_port)
            bind_port = discovered or serial_port

        ok, message = self._pcb_manager.try_bind_port(board_id, bind_port)
        if ok:
            self._flash_bind_attempts.pop(board_id, None)
            self._pcbs.append_log(
                f"Fenix Connect: {display_name} eingetragen ({bind_port})",
                "ok",
            )
            if mode == "bootloader":
                self._pcbs.append_log(
                    f"{display_name}: noch im Bootloader — {RESTART_TO_APP_HINT}",
                    "warn",
                )
            self._pcbs._schedule_table_refresh()
            self._pcb_manager.request_refresh(auto_identify=True)
            QTimer.singleShot(
                1500,
                lambda: self.post_flash_quick_test(board_id, bind_port, display_name),
            )
            return

        attempt += 1
        self._flash_bind_attempts[board_id] = attempt
        if attempt <= 30:
            if attempt == 1:
                self._pcbs.append_log(
                    f"Fenix Connect: Warte auf {serial_port} nach Reboot…",
                    "info",
                )
            elif attempt == 10 and mode == "bootloader" and bind_port != serial_port:
                self._pcbs.append_log(
                    f"{display_name} auf {bind_port} im Bootloader — "
                    f"{RESTART_TO_APP_HINT}",
                    "warn",
                )
            QTimer.singleShot(
                1000,
                lambda: self.schedule_flash_bind(board_id, serial_port, display_name),
            )
            return

        self._flash_bind_attempts.pop(board_id, None)
        self._pcbs.append_log(f"Fenix Connect: {display_name} — {message}", "warn")
        if mode == "bootloader" and discovered:
            self._pcbs.append_log(
                f"Flash war erfolgreich. {discovered} = Bootloader — "
                f"{RESTART_TO_APP_HINT}",
                "warn",
            )

    def post_flash_quick_test(
        self, board_id: str, port_name: str, display_name: str
    ) -> None:
        from app.services.serial_devices import probe_panel_identity

        if not port_name:
            return
        probe = probe_panel_identity(port_name, timeout=2.5)
        if probe and (probe.panel_name or probe.hardware_sn):
            parts = [display_name, f"auf {port_name}"]
            if probe.panel_name:
                parts.append(f"→ {probe.panel_name}")
            if probe.hardware_sn:
                parts.append(f"(SN {probe.hardware_sn})")
            self._pcbs.append_log("Kurztest OK: " + " ".join(parts), "ok")
        else:
            self._pcbs.append_log(
                f"Kurztest: {display_name} auf {port_name} — "
                "keine Firmware-Antwort (USB 5 s abziehen & „Aktualisieren“)",
                "warn",
            )
        self._pcb_manager.request_refresh(auto_identify=True)
        self._on_log_usb_warnings()

    def finish_resume_after_flash(self) -> None:
        self._pcb_manager.invalidate_probe_cache()
        self._pcb_manager._ports_cache = None
        self._pcb_manager.request_refresh(auto_identify=True)
        # reconcile_ports_now() blocked the main thread (deadlock with the
        # background scan started above). request_refresh() is sufficient here.
        self._pcbs._schedule_table_refresh()
        self._pcbs.resume_polling()
        self._mcdu_autoconnect.resume()
        self._fcu_autoconnect.resume()
        QTimer.singleShot(4500, self.resume_bridge_after_flash)

    def resume_bridge_after_flash(self) -> None:
        from app.services.pro_micro_flasher import ProMicroFlasher

        flasher = ProMicroFlasher(Path.cwd())
        for board in self._pcb_manager.boards:
            if board.module_name != "PED-ECAM-SW" or not board.serial_port:
                continue
            _port, mode = flasher.find_pro_micro_port(board.serial_port)
            if mode == "bootloader":
                self._pcbs.append_log(
                    "Flash fertig — Pro Micro noch im Bootloader. "
                    "USB 5 s abziehen & einstecken, dann „Aktualisieren“, "
                    "danach Fenix Connect.",
                    "warn",
                )
                return
        self._autoconnect.resume()
        self._pcbs.connect_fenix_winwing(verbose=True)
