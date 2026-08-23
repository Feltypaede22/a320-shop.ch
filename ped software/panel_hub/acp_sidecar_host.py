"""ACP über dedizierte Sidecar-Threads (wie CrewAnsagen) — getrennt vom RMP-USB-Sturm."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QTimer

_log = logging.getLogger(__name__)

_ACP_MODULES = frozenset({"ACP", "ACP-FO"})
_FO_STAGGER_MS = 2500
_CPT_START_DELAY_MS = 1800
_REFRESH_MIN_INTERVAL_S = 45.0
_BLOCKED_COOLDOWN_S = 8.0
_BLOCKED_RETRY_MS = 3500
_START_DEBOUNCE_S = 2.5


class AcpSidecarHost(QObject):
    """Captain + FO ACP: eigener COM-Thread, blockierendes LED/MUX — nicht FenixBridge."""

    def __init__(self, *, log=None, settings=None, parent=None) -> None:
        super().__init__(parent)
        self._log = log or (lambda _m, _l: None)
        self._settings = settings
        self._sidecars: dict[str, object] = {}
        self._boards_by_module: dict[str, object] = {}
        self._started = False
        self._last_ports: dict[str, str] = {}
        self._pending_stagger: dict[str, int] = {}
        self._last_refresh_at = 0.0
        self._blocked_until: dict[str, float] = {}
        self._blocked_log_at: dict[str, float] = {}
        self._start_guard_until = 0.0
        self._on_sidecar_active = None
        self._sim_led_push = None
        self._pax_bridge = None
        self._cab_listener = None
        self._cab_last_logged: dict[str, tuple[int, float]] = {}
        self._cab_last_written: dict[str, float] = {}
        self._cab_spike_pending: dict[str, tuple[float, float]] = {}
        self._led_hook_last: dict[str, tuple[int, int, int, bool]] = {}
        self._blocked_retry_token = 0
        self._boards_snapshot: list = []

    def set_pax_bridge(self, bridge) -> None:
        self._pax_bridge = bridge

    def bridge_led_hook(
        self,
        module: str,
        mask: int,
        bl: int,
        an: int,
        ann_lt_test: bool = False,
    ) -> None:
        """FenixBridge → Sidecar wenn ACP nicht über Bridge-COM läuft."""
        sidecar = self._sidecars.get(str(module or "").strip())
        if sidecar is None:
            return
        thread = getattr(sidecar, "_thread", None)
        alive = thread is not None and thread.is_alive()
        if not getattr(sidecar, "is_active", False) and not alive:
            return
        bl_i = max(0, min(255, int(bl)))
        an_i = max(0, min(255, int(an)))
        sig = (int(mask) & 0xFFFF, bl_i, an_i, bool(ann_lt_test))
        prev = self._led_hook_last.get(str(module or "").strip())
        if prev == sig:
            return
        self._led_hook_last[str(module or "").strip()] = sig
        annu_mask = int(mask) & 0xFF80
        if ann_lt_test:
            annu_mask = sum(1 << bit for bit in range(7, 16))
            try:
                sidecar.set_forced_annu_mask(annu_mask, hold_sec=0.35)
            except Exception:
                pass
        try:
            # Immer update_sim_leds — sonst bleibt Panel-BL dunkel (früher nur
            # _sim_bl gesetzt ohne LED1-Enable-Push).
            bl_i = max(40, min(255, int(bl))) if int(bl) > 0 else 0
            an_i = max(0, min(255, int(an)))
            sidecar.update_sim_leds(annu_mask, bl_i, an_i)
        except Exception as exc:
            _log.debug("ACP bridge LED hook %s: %s", module, exc)

    def set_on_sidecar_active(self, callback) -> None:
        self._on_sidecar_active = callback

    def set_sim_led_push(self, callback) -> None:
        """Hub: AcpSimLedSync sofort nach Sidecar-TX-LVar."""
        self._sim_led_push = callback

    def _connect_pax_pa(self, module: str, sidecar) -> None:
        if not getattr(sidecar, "_cab_vol_wired", False):
            try:
                sidecar.cab_volume_changed.connect(self._on_cab_volume)
            except Exception:
                pass
            sidecar._cab_vol_wired = True
        if self._pax_bridge is None:
            return
        key = f"_pax_pa_wired_{module}"
        if getattr(sidecar, key, False):
            return
        setattr(sidecar, key, True)
        sidecar.pa_edge.connect(
            lambda pressed, m=module: self._pax_bridge.on_pa_edge(m, pressed)
        )

    def _expected_acp_port(self, board) -> str:
        """SN/USB aus pcbs.json — ohne aktiven Sidecar-Port."""
        from CrewAnsagen.core.acp_sidecar import (
            _match_port_by_usb_serial,
            _port_blocked_for_acp_sidecar,
            resolve_acp_com_port_by_identity,
        )

        module = str(getattr(board, "module_name", "") or "").strip()
        usb = str(getattr(board, "usb_serial", "") or "").strip()
        module_serial = str(getattr(board, "module_serial", "") or "").strip()

        if usb:
            try:
                by_usb = _match_port_by_usb_serial(usb)
                if by_usb and not _port_blocked_for_acp_sidecar(by_usb):
                    return by_usb
            except Exception:
                pass

        for raw in (
            getattr(board, "serial_port", ""),
            getattr(board, "last_serial_port", ""),
        ):
            port = str(raw or "").strip()
            if port and not _port_blocked_for_acp_sidecar(port):
                return port

        if module_serial:
            port = resolve_acp_com_port_by_identity(
                module_name=module,
                module_serial=module_serial,
                usb_serial=usb,
            )
            if port and not _port_blocked_for_acp_sidecar(port):
                return port
        return ""

    def _resolve_port(self, board, *, allow_probe: bool = True) -> str:
        from CrewAnsagen.core.acp_sidecar import (
            _port_blocked_for_acp_sidecar,
            discover_acp_seat_ports,
            resolve_acp_com_port_by_identity,
        )

        module = str(getattr(board, "module_name", "") or "").strip()
        sidecar = self._sidecars.get(module)
        expected = self._expected_acp_port(board) if board is not None else ""
        if sidecar is not None and self._sidecar_healthy(module, board):
            active = str(getattr(sidecar, "_port_name", "") or "").strip()
            if active and not _port_blocked_for_acp_sidecar(active):
                if (
                    not expected
                    or active.strip().upper() == expected.strip().upper()
                ):
                    return active

        usb = str(getattr(board, "usb_serial", "") or "").strip()
        module_serial = str(getattr(board, "module_serial", "") or "").strip()

        if expected:
            return expected

        if usb:
            try:
                from CrewAnsagen.core.acp_sidecar import _match_port_by_usb_serial

                by_usb = _match_port_by_usb_serial(usb)
                if by_usb and not _port_blocked_for_acp_sidecar(by_usb):
                    return by_usb
            except Exception:
                pass

        for raw in (
            getattr(board, "serial_port", ""),
            getattr(board, "last_serial_port", ""),
        ):
            port = str(raw or "").strip()
            if port and not _port_blocked_for_acp_sidecar(port):
                return port

        if allow_probe and module_serial:
            port = resolve_acp_com_port_by_identity(
                module_name=module,
                module_serial=module_serial,
                usb_serial=usb,
            )
            if port and not _port_blocked_for_acp_sidecar(port):
                return port

        if allow_probe:
            seat_ports = discover_acp_seat_ports()
            by_seat = seat_ports.get(module, "").strip()
            if by_seat and not _port_blocked_for_acp_sidecar(by_seat):
                return by_seat

        return ""

    def _schedule_blocked_retry(self, boards) -> None:
        self._boards_snapshot = list(boards)
        self._blocked_retry_token += 1
        token = self._blocked_retry_token

        def _retry() -> None:
            if token != self._blocked_retry_token:
                return
            if not self._boards_snapshot:
                return
            try:
                self.start_for_boards(self._boards_snapshot)
            except Exception as exc:
                _log.debug("ACP blocked retry: %s", exc)

        QTimer.singleShot(_BLOCKED_RETRY_MS, _retry)

    def needs_refresh(self, boards) -> bool:
        """True wenn mindestens ein ACP Sidecar fehlt oder auf falschem COM."""
        now = time.monotonic()
        plan = self._acp_sidecar_plan(boards)
        for module, (resolved, _sn, board) in plan.items():
            blocked_until = self._blocked_until.get(module, 0.0)
            if now < blocked_until:
                continue
            if blocked_until > 0.0 and not self._sidecar_healthy(module, board):
                return True
            sidecar = self._sidecars.get(module)
            if sidecar is None:
                return True
            if not sidecar.is_active:
                active = str(getattr(sidecar, "_port_name", "") or "").strip()
                if not self._sidecar_thread_holds_port(module, active):
                    return True
                continue
            active = str(getattr(sidecar, "_port_name", "") or "").strip()
            live_label = str(getattr(sidecar, "_module_label", "") or "").strip()
            if live_label and live_label != module:
                return True
            if (
                resolved
                and active
                and resolved.strip().upper() != active.strip().upper()
            ):
                return True
            if not self._sidecar_healthy(module, board):
                if self._sidecar_thread_holds_port(module, active):
                    continue
                return True
        if not plan:
            for board in boards:
                module = str(getattr(board, "module_name", "") or "").strip()
                if module in _ACP_MODULES:
                    return True
        return False

    def _sidecar_thread_holds_port(self, module: str, port: str) -> bool:
        sidecar = self._sidecars.get(module)
        if sidecar is None:
            return False
        thread = getattr(sidecar, "_thread", None)
        if thread is None or not thread.is_alive():
            return False
        active = str(getattr(sidecar, "_port_name", "") or "").strip().upper()
        return active == (port or "").strip().upper()

    def _sidecar_healthy(self, module: str, board) -> bool:
        sidecar = self._sidecars.get(module)
        if sidecar is None:
            return False
        port = str(getattr(sidecar, "_port_name", "") or "").strip()
        if not port:
            return False
        thread = getattr(sidecar, "_thread", None)
        if getattr(sidecar, "is_active", False) and thread is not None and thread.is_alive():
            return True
        if thread is not None and thread.is_alive() and port:
            return True
        return False

    def _acp_sidecar_plan(
        self, boards
    ) -> dict[str, tuple[str, str, object | None]]:
        """Beide ACP-Boards aus pcbs — je COM per SN/USB, nicht nur ein Probe-Treffer."""
        from CrewAnsagen.core.acp_sidecar import (
            acp_module_for_hardware_sn,
            discover_acp_ports_by_serial,
            resolve_acp_com_port_by_identity,
        )
        from app.services.serial_devices import normalize_hardware_serial

        plan: dict[str, tuple[str, str, object | None]] = {}
        sn_to_port = {sn: port for sn, (port, _x) in discover_acp_ports_by_serial().items()}

        for board in boards:
            module = str(getattr(board, "module_name", "") or "").strip()
            if module not in _ACP_MODULES:
                continue
            sn = normalize_hardware_serial(
                str(getattr(board, "module_serial", "") or "")
            )
            label = acp_module_for_hardware_sn(sn) if sn else module
            if label in plan:
                continue
            usb = str(getattr(board, "usb_serial", "") or "").strip()
            port = ""
            if sn and sn in sn_to_port:
                port = sn_to_port[sn]
            if not port and sn:
                port = resolve_acp_com_port_by_identity(
                    module_name=label,
                    module_serial=sn,
                    usb_serial=usb,
                )
            if not port:
                port = self._expected_acp_port(board)
            if port:
                plan[label] = (port, sn, board)

        for sn, (port, _live) in discover_acp_ports_by_serial().items():
            label = acp_module_for_hardware_sn(sn)
            if label in _ACP_MODULES and label not in plan:
                plan[label] = (port, sn, None)
        return plan

    def start_for_boards(self, boards) -> None:
        from CrewAnsagen.core.acp_sidecar import AcpSidecar

        now = time.monotonic()
        if now < self._start_guard_until:
            return
        self._start_guard_until = now + _START_DEBOUNCE_S

        sidecar_plan = self._acp_sidecar_plan(boards)
        boards_by_module: dict[str, object] = {}
        for mod, (_port, _sn, board) in sidecar_plan.items():
            if board is not None:
                boards_by_module[mod] = board
        for board in boards:
            module = str(getattr(board, "module_name", "") or "").strip()
            if module in _ACP_MODULES and module not in boards_by_module:
                boards_by_module[module] = board

        urgent = False
        for module, (resolved, _sn, _board) in sidecar_plan.items():
            sidecar = self._sidecars.get(module)
            active = str(getattr(sidecar, "_port_name", "") or "").strip()
            if (
                resolved
                and active
                and resolved.strip().upper() != active.strip().upper()
            ):
                urgent = True
            live_label = str(getattr(sidecar, "_module_label", "") or "").strip()
            if sidecar is not None and live_label and live_label != module:
                urgent = True

        now = time.monotonic()
        if (
            self._started
            and not urgent
            and now - self._last_refresh_at < _REFRESH_MIN_INTERVAL_S
        ):
            if all(
                self._sidecar_healthy(m, self._boards_by_module.get(m))
                for m in _ACP_MODULES
                if m in self._boards_by_module
            ):
                return
        self._last_refresh_at = now

        by_module: dict[str, str] = {}
        for module, (resolved, sn, board) in sidecar_plan.items():
            if now < self._blocked_until.get(module, 0.0):
                sidecar = self._sidecars.get(module)
                active_port = str(getattr(sidecar, "_port_name", "") or "").strip()
                if active_port:
                    by_module[module] = active_port
                continue
            sidecar = self._sidecars.get(module)
            active_port = str(getattr(sidecar, "_port_name", "") or "").strip()
            if self._sidecar_healthy(module, board):
                if (
                    resolved
                    and active_port
                    and resolved.strip().upper() != active_port.strip().upper()
                ):
                    by_module[module] = resolved
                else:
                    by_module[module] = active_port or resolved
                continue
            if active_port and sidecar is not None:
                thread = getattr(sidecar, "_thread", None)
                if thread is not None and thread.is_alive():
                    by_module[module] = active_port
                    continue
            by_module[module] = resolved or active_port

        self._boards_by_module = boards_by_module
        self._boards_snapshot = list(boards)
        if not by_module:
            return

        try:
            from app.services.serial_devices import (
                clear_stale_fenix_port_locks,
                release_port_ownership,
            )
        except ImportError:
            clear_stale_fenix_port_locks = None  # type: ignore[assignment,misc]
            release_port_ownership = None  # type: ignore[assignment,misc]

        if clear_stale_fenix_port_locks and release_port_ownership:
            for port in sorted({p.strip().upper() for p in by_module.values() if p}):
                try:
                    clear_stale_fenix_port_locks(port)
                    release_port_ownership(port, None, quarantine_ms=0)
                except Exception:
                    pass

        port_changed = {
            m
            for m in by_module
            if (self._last_ports.get(m) or "") != (by_module.get(m) or "")
        }
        if (
            by_module == self._last_ports
            and self._started
            and not port_changed
        ):
            return

        for module in port_changed:
            sidecar = self._sidecars.get(module)
            if sidecar is None:
                continue
            board = boards_by_module.get(module)
            port = by_module.get(module, "")
            if self._sidecar_thread_holds_port(module, port) and self._sidecar_healthy(
                module, board
            ):
                continue
            try:
                sidecar.stop(wait=False)
            except Exception:
                pass
            try:
                sidecar.set_port_override("")
            except Exception:
                pass

        self._last_ports = dict(by_module)

        order = [m for m in ("ACP", "ACP-FO") if m in by_module]
        for index, module in enumerate(order):
            board = boards_by_module.get(module)
            port = by_module[module]
            plan_entry = sidecar_plan.get(module)
            plan_sn = plan_entry[1] if plan_entry else ""
            if not port and not self._sidecar_healthy(module, board):
                continue
            if self._sidecar_thread_holds_port(module, port):
                continue
            if self._sidecar_healthy(module, board) and module not in port_changed:
                self._last_ports[module] = by_module.get(module, "")
                continue
            if now < self._blocked_until.get(module, 0.0):
                continue

            sidecar = self._sidecars.get(module)
            if sidecar is None:
                sidecar = AcpSidecar(parent=self)
                # Sidecar = threading.Thread (kein QThread). Writes daher per
                # Callback (nicht QueuedConnection — sonst kommt nichts in MSFS an).
                sidecar.status_changed.connect(
                    lambda text, m=module: self._on_status(m, text)
                )
                sidecar.set_sim_write_callback(self._on_lvar_write)
                sidecar.cab_volume_changed.connect(self._on_cab_volume)
                sidecar._cab_vol_wired = True
                self._sidecars[module] = sidecar

            self._connect_pax_pa(module, sidecar)
            sidecar.set_module_label(module)
            if plan_sn:
                sidecar.set_hardware_sn(plan_sn)
            elif board is not None:
                sidecar.set_hardware_sn(
                    str(getattr(board, "module_serial", "") or "")
                )
            if board is not None:
                sidecar.set_usb_serial(
                    str(getattr(board, "usb_serial", "") or "")
                )
            sidecar.set_port_override(port)
            sidecar.set_enabled(True, auto_start=False)
            if self._settings is not None:
                sidecar.set_volume_settings(self._settings)

            delay_ms = _CPT_START_DELAY_MS
            if module == "ACP-FO":
                delay_ms += _FO_STAGGER_MS
            elif index > 0:
                delay_ms += _FO_STAGGER_MS
            if module in port_changed and self._started:
                delay_ms = max(delay_ms, 1200)

            token = self._pending_stagger.get(module, 0) + 1
            self._pending_stagger[module] = token

            def _start_later(
                m=module,
                s=sidecar,
                p=port,
                sn=plan_sn,
                t=token,
            ) -> None:
                if self._pending_stagger.get(m) != t:
                    return
                if not s._enabled:
                    return
                if not p:
                    return
                try:
                    from app.services.serial_devices import (
                        clear_stale_fenix_port_locks,
                        release_port_ownership,
                    )

                    port_key = p.strip().upper()
                    clear_stale_fenix_port_locks(port_key)
                    release_port_ownership(port_key, None, quarantine_ms=0)
                except Exception:
                    pass
                time.sleep(0.2)
                try:
                    from CrewAnsagen.core.acp_sidecar import _port_blocked_for_acp_sidecar

                    if _port_blocked_for_acp_sidecar(p):
                        self._on_status(
                            m,
                            f"{p} blockiert — erneuter Versuch in "
                            f"{int(_BLOCKED_RETRY_MS / 1000)}s",
                        )
                        return
                except ImportError:
                    pass
                if s.is_active and (
                    s._port_name or ""
                ).strip().upper() == p.strip().upper():
                    return
                if s._thread is not None and s._thread.is_alive() and (
                    s._port_name or ""
                ).strip().upper() == p.strip().upper():
                    return
                if s.is_active or (
                    s._thread is not None and s._thread.is_alive()
                ):
                    if (
                        s._thread is not None
                        and s._thread.is_alive()
                        and (s._port_name or "").strip().upper() == p.strip().upper()
                    ):
                        return
                    try:
                        s.stop(wait=True, timeout=3.5)
                    except Exception:
                        try:
                            s.stop(wait=False)
                        except Exception:
                            pass
                    time.sleep(0.35)
                if s._thread is None or not s._thread.is_alive():
                    s.start()
                self._log(
                    f"ACP-Sidecar: {m} → {p} (SN {sn or '?'})",
                    "info",
                )

            if port:
                if delay_ms > _CPT_START_DELAY_MS and module not in port_changed:
                    self._log(
                        f"ACP-Sidecar: {module} → {port} "
                        f"(Start in {delay_ms // 1000}s)",
                        "info",
                    )
                QTimer.singleShot(delay_ms, _start_later)

        self._started = bool(self._sidecars)

    def stop(self, *, wait: bool = True, timeout: float = 3.5) -> None:
        self._pending_stagger.clear()
        for sidecar in list(self._sidecars.values()):
            try:
                sidecar.set_enabled(False)
                sidecar.stop(wait=wait, timeout=timeout)
            except Exception:
                pass
        self._sidecars.clear()
        self._boards_by_module.clear()
        self._started = False
        self._last_ports.clear()
        self._last_refresh_at = 0.0
        self._blocked_until.clear()

    def _on_status(self, module: str, text: str) -> None:
        if not text:
            return
        lower = text.lower()
        if any(k in lower for k in ("blockiert", "belegt", "zugriff verweigert")):
            now = time.monotonic()
            self._blocked_until[module] = now + _BLOCKED_COOLDOWN_S
            boards = list(self._boards_snapshot or self._boards_by_module.values())
            if boards:
                self._schedule_blocked_retry(boards)
            last = self._blocked_log_at.get(module, 0.0)
            if now - last < 90.0:
                return
            self._blocked_log_at[module] = now
        level = "warn" if any(
            k in lower
            for k in (
                "fehler",
                "belegt",
                "fehlt",
                "antwortet nicht",
                "bootloader",
                "blockiert",
                "kein port",
            )
        ) else "info"
        self._log(f"[ACP-Sidecar {module}] {text}", level)
        if "sidecar aktiv" in lower:
            cb = getattr(self, "_on_sidecar_active", None)
            if cb is not None:
                try:
                    cb(str(module or "").strip())
                except Exception as exc:
                    _log.debug("ACP sidecar active callback: %s", exc)

    def _on_lvar_write(self, lvar: str, value: float) -> None:
        key = str(lvar or "").strip()
        if not key:
            return
        if not key.startswith("L:"):
            key = f"L:{key}"
        upper = key.upper()
        level = float(value)
        try:
            from app.services.sim_backend.wasm_push import emit_lvar_push

            emit_lvar_push(key, level)
        except Exception:
            pass
        try:
            from app.services.fenix_mf_write import fenix_mf_pulse_high, fenix_mf_set_lvar
            from app.services.wasm_interface_service import WasmInterfaceService

            svc = WasmInterfaceService.instance()
            if not svc.is_connected:
                try:
                    svc.start()
                except Exception:
                    pass
            if not svc.is_connected:
                now = time.monotonic()
                last = float(getattr(self, "_lvar_offline_log_at", 0.0) or 0.0)
                if now - last >= 8.0:
                    self._lvar_offline_log_at = now
                    self._log(
                        f"ACP→Sim offline (WASM) — {key}={level:g} verworfen",
                        "warn",
                    )
                return
            is_volume = "VOLUME" in upper
            is_send = "_SEND" in upper
            is_button = is_send or upper.endswith("_VOICE")
            # Volumes coalesce + ACP-Lane drain — RMP-__CMD__ darf Potis nicht aushungern.
            if is_send and level >= 0.5:
                sent = fenix_mf_pulse_high(key, settle_s=0.03)
            elif is_volume:
                sent = fenix_mf_set_lvar(
                    key, level, settle_s=0.0, coalesce=True
                )
                if sent:
                    try:
                        client = getattr(svc, "_client", None)
                        flush = getattr(client, "flush_write", None) if client else None
                        if callable(flush):
                            # Mehrere Volume-LVars pro MUX-Zeile → Queue leeren.
                            for _ in range(8):
                                if not flush(lane="acp"):
                                    break
                    except Exception:
                        pass
            else:
                sent = fenix_mf_set_lvar(key, level, settle_s=0.02)
            if not sent:
                now = time.monotonic()
                last = float(getattr(self, "_lvar_fail_log_at", 0.0) or 0.0)
                if now - last >= 5.0:
                    self._lvar_fail_log_at = now
                    self._log(f"ACP→Sim Write fehlgeschlagen: {key}={level:g}", "warn")
            elif is_button and level >= 0.5:
                now = time.monotonic()
                last_btn = float(getattr(self, "_lvar_btn_log_at", 0.0) or 0.0)
                if now - last_btn >= 0.35:
                    self._lvar_btn_log_at = now
                    short = key[2:] if key.startswith("L:") else key
                    self._log(f"ACP → Sim «{short}» (rmp-Lane)", "ok")
            elif is_volume:
                now = time.monotonic()
                pct = int(round(max(0.0, min(1.0, level)) * 100))
                short = key[2:] if key.startswith("L:") else key
                last_map = getattr(self, "_lvar_vol_log", None)
                if not isinstance(last_map, dict):
                    last_map = {}
                    self._lvar_vol_log = last_map
                prev = last_map.get(short)
                if (
                    prev is None
                    or abs(pct - prev[0]) >= 5
                    or now - prev[1] >= 2.5
                ):
                    last_map[short] = (pct, now)
                    self._log(f"ACP → Sim «{short}» {pct}%", "ok")
        except Exception as exc:
            _log.warning("ACP-Sidecar LVar %s=%s: %s", key, value, exc)

    def _on_cab_volume(self, level: float) -> None:
        sender = self.sender()
        module = ""
        if sender is not None:
            module = str(getattr(sender, "_module_label", "") or "").strip()
        lvar = (
            "L:A_ASP2_CAB_VOLUME"
            if module == "ACP-FO"
            else "L:A_ASP_CAB_VOLUME"
        )
        vol = max(0.0, min(1.0, float(level)))
        last = self._cab_last_written.get(lvar)
        # MUX-Rauschen ~2–4 % am unteren Anschlag — nicht jeden Tick nach MSFS.
        min_delta = 0.05 if (last is not None and last < 0.15) else 0.035
        if last is not None and abs(last - vol) < min_delta:
            return
        # Einzelner Sprung Richtung 0% (MUX-Rauschen am Poti-Endanschlag) ignorieren.
        if last is not None and last >= 0.12 and vol <= 0.03:
            pending = self._cab_spike_pending.get(lvar)
            if pending is None or abs(pending[0] - vol) > 0.02:
                self._cab_spike_pending[lvar] = (vol, time.monotonic())
                return
            if time.monotonic() - pending[1] < 0.25:
                return
        else:
            self._cab_spike_pending.pop(lvar, None)
        self._cab_last_written[lvar] = vol
        self._on_lvar_write(lvar, vol)
        try:
            from app.services.swr_volume_router import has_swr_service, set_swr_volume

            if has_swr_service():
                set_swr_volume(vol)
        except Exception:
            pass
        pct = int(round(vol * 100))
        prev = self._cab_last_logged.get(lvar, (-1, 0.0))
        now = time.monotonic()
        if pct == prev[0] and now - prev[1] < 8.0:
            return
        if abs(pct - prev[0]) < 6 and now - prev[1] < 5.0:
            return
        self._cab_last_logged[lvar] = (pct, now)
        self._log(
            f"CAB-Volume {module or 'ACP'} → {pct}% (Crew Ansagen)",
            "info",
        )

    def _ensure_cab_lvar_listener(self) -> None:
        """Deaktiviert — Sim→MUX erzeugt Poti-Feedback-Schleife."""
        return
