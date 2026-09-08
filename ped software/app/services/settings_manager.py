"""Persistente App-Einstellungen."""

from __future__ import annotations

from PySide6.QtCore import QSettings

from app.models.mcdu import COLOR_CYAN, MCDU_COLS, MCDU_ROWS
from app.services.mcdu_splash import DEFAULT_SPLASH_LINES

DEFAULT_GITHUB_REPO = "Feltypaede22/a320-shop.ch"
DEFAULT_UPDATE_REPO = "Feltypaede22/a320-shop.ch"
DEFAULT_FW_APP_UPDATE_REPO = "Feltypaede22/a320-shop.ch"
# Alte/tote Update-Repos — einmalig auf DEFAULT_UPDATE_REPO umbiegen.
_DEAD_UPDATE_REPOS = frozenset(
    {
        "ibiza1993/skypanel-update",
        "ibiza1993/SkyPanel-update",
    }
)
FIRMWARE_PANELS_PREFIXES = ("firmware/panels", "panels")


class SettingsManager:
    def __init__(self) -> None:
        self._settings = QSettings("SkyTycoon", "SkyPanel")

    @property
    def language(self) -> str:
        value = self._settings.value("language", "de")
        return str(value) if value else "de"

    def set_language(self, language: str) -> None:
        self._settings.setValue("language", language)

    @property
    def github_repo(self) -> str:
        value = self._settings.value("firmware/github_repo", DEFAULT_GITHUB_REPO)
        cleaned = str(value).strip() if value else DEFAULT_GITHUB_REPO
        return cleaned or DEFAULT_GITHUB_REPO

    def set_github_repo(self, repo: str) -> None:
        self._settings.setValue("firmware/github_repo", (repo or DEFAULT_GITHUB_REPO).strip())

    @property
    def firmware_repo_path(self) -> str:
        value = self._settings.value("firmware/repo_path", "")
        return str(value).strip() if value else ""

    def set_firmware_repo_path(self, path: str) -> None:
        self._settings.setValue("firmware/repo_path", path.strip())

    @property
    def firmware_download_dir(self) -> str:
        value = self._settings.value("firmware/download_dir", "")
        return str(value).strip() if value else ""

    def set_firmware_download_dir(self, path: str) -> None:
        self._settings.setValue("firmware/download_dir", path.strip())

    @property
    def allow_foreign_firmware(self) -> bool:
        value = self._settings.value("firmware/allow_foreign_firmware", False)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def set_allow_foreign_firmware(self, enabled: bool) -> None:
        self._settings.setValue("firmware/allow_foreign_firmware", bool(enabled))

    @property
    def mcdu_splash_lines(self) -> list[str]:
        value = self._settings.value("mcdu/splash_lines")
        if not value:
            return list(DEFAULT_SPLASH_LINES)
        if isinstance(value, (list, tuple)):
            lines = [str(item) for item in value]
        else:
            lines = [str(value)]
        cleaned = [line[:MCDU_COLS] for line in lines if line.strip()]
        return cleaned or list(DEFAULT_SPLASH_LINES)

    def set_mcdu_splash_lines(self, lines: list[str]) -> None:
        cleaned = [line[:MCDU_COLS] for line in lines][:MCDU_ROWS]
        self._settings.setValue("mcdu/splash_lines", cleaned)

    @property
    def mcdu_splash_color(self) -> int:
        value = self._settings.value("mcdu/splash_color", COLOR_CYAN)
        try:
            return int(value)
        except (TypeError, ValueError):
            return COLOR_CYAN

    def set_mcdu_splash_color(self, color: int) -> None:
        self._settings.setValue("mcdu/splash_color", int(color) & 0xFF)

    @property
    def sim_backend(self) -> str:
        return "wasm"

    def set_sim_backend(self, backend: str) -> None:
        self._settings.setValue("sim/backend", "wasm")

    @property
    def wasm_bridge_port(self) -> int:
        value = self._settings.value("sim/wasm_bridge_port", 28765)
        try:
            return int(value)
        except (TypeError, ValueError):
            return 28765

    def set_wasm_bridge_port(self, port: int) -> None:
        self._settings.setValue("sim/wasm_bridge_port", int(port))

    @property
    def wasm_auto_start_host(self) -> bool:
        value = self._settings.value("sim/wasm_auto_start_host", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no"}

    def set_wasm_auto_start_host(self, enabled: bool) -> None:
        self._settings.setValue("sim/wasm_auto_start_host", bool(enabled))

    @property
    def output_push_enabled(self) -> bool:
        value = self._settings.value("panel/output_push_enabled", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no"}

    def set_output_push_enabled(self, enabled: bool) -> None:
        self._settings.setValue("panel/output_push_enabled", bool(enabled))

    @property
    def pot_deadband_raw(self) -> int:
        value = self._settings.value("panel/pot_deadband_raw", 12)
        try:
            return max(1, min(200, int(value)))
        except (TypeError, ValueError):
            return 12

    def set_pot_deadband_raw(self, value: int) -> None:
        self._settings.setValue("panel/pot_deadband_raw", max(1, min(200, int(value))))

    @property
    def pot_deadband_scaled(self) -> float:
        value = self._settings.value("panel/pot_deadband_scaled", 0.035)
        try:
            return max(0.001, min(0.5, float(value)))
        except (TypeError, ValueError):
            return 0.02

    def set_pot_deadband_scaled(self, value: float) -> None:
        self._settings.setValue(
            "panel/pot_deadband_scaled",
            max(0.001, min(0.5, float(value))),
        )

    @property
    def pot_min_interval_ms(self) -> int:
        value = self._settings.value("panel/pot_min_interval_ms", 15)
        try:
            return max(5, min(500, int(value)))
        except (TypeError, ValueError):
            return 15

    def set_pot_min_interval_ms(self, value: int) -> None:
        self._settings.setValue(
            "panel/pot_min_interval_ms",
            max(5, min(500, int(value))),
        )

    def migrate_sim_backend_to_wasm(self) -> bool:
        """SimConnect-Fallback entfernt — fenix-panel-bridge WASM (eigener Community-WASM)."""
        changed = str(self._settings.value("sim/backend", "wasm")).strip().lower() != "wasm"
        self.set_sim_backend("wasm")
        self._settings.setValue("sim/backend_migrated_wasm_v1", True)
        self._settings.setValue("sim/wasm_auto_start_host", True)
        return changed

    @property
    def rmp_always_on_top(self) -> bool:
        value = self._settings.value("rmp/always_on_top", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no"}

    def set_rmp_always_on_top(self, enabled: bool) -> None:
        self._settings.setValue("rmp/always_on_top", bool(enabled))

    @property
    def distributed_mode(self) -> str:
        value = self._settings.value("distributed/mode", "standalone")
        normalized = str(value).strip().lower() if value else "standalone"
        if normalized not in {"standalone", "master", "agent"}:
            return "standalone"
        return normalized

    def set_distributed_mode(self, mode: str) -> None:
        normalized = str(mode).strip().lower()
        if normalized not in {"standalone", "master", "agent"}:
            normalized = "standalone"
        self._settings.setValue("distributed/mode", normalized)

    @property
    def distributed_master_port(self) -> int:
        value = self._settings.value("distributed/master_port", 28770)
        try:
            return max(1024, min(65535, int(value)))
        except (TypeError, ValueError):
            return 28770

    def set_distributed_master_port(self, port: int) -> None:
        self._settings.setValue("distributed/master_port", max(1024, min(65535, int(port))))

    @property
    def distributed_master_host(self) -> str:
        value = self._settings.value("distributed/master_host", "127.0.0.1")
        return str(value).strip() if value else "127.0.0.1"

    def set_distributed_master_host(self, host: str) -> None:
        self._settings.setValue("distributed/master_host", host.strip() or "127.0.0.1")

    @property
    def distributed_agent_id(self) -> str:
        value = self._settings.value("distributed/agent_id", "")
        return str(value).strip() if value else ""

    def set_distributed_agent_id(self, agent_id: str) -> None:
        self._settings.setValue("distributed/agent_id", agent_id.strip())

    @property
    def distributed_agent_name(self) -> str:
        value = self._settings.value("distributed/agent_name", "")
        return str(value).strip() if value else ""

    def set_distributed_agent_name(self, name: str) -> None:
        self._settings.setValue("distributed/agent_name", name.strip())

    def _read_module_list(self, key: str) -> list[str]:
        value = self._settings.value(key)
        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        text = str(value).strip()
        if not text:
            return []
        return [part.strip() for part in text.split(",") if part.strip()]

    def _write_module_list(self, key: str, modules: list[str]) -> None:
        cleaned = [m.strip() for m in modules if m and m.strip()]
        self._settings.setValue(key, cleaned)

    @property
    def distributed_remote_modules(self) -> list[str]:
        """Sim-PC: diese Module nur per Panel-Agent, nicht lokal am USB."""
        return self._read_module_list("distributed/remote_modules")

    def set_distributed_remote_modules(self, modules: list[str]) -> None:
        self._write_module_list("distributed/remote_modules", modules)

    @property
    def distributed_agent_modules(self) -> list[str]:
        """Panel-PC: diese Module lokal bedienen und an Master senden."""
        return self._read_module_list("distributed/agent_modules")

    def set_distributed_agent_modules(self, modules: list[str]) -> None:
        self._write_module_list("distributed/agent_modules", modules)

    @property
    def distributed_master_enabled(self) -> bool:
        return self.distributed_mode == "master"

    @property
    def distributed_agent_enabled(self) -> bool:
        return self.distributed_mode == "agent"

    def usb_slot_notes(self) -> dict[str, str]:
        import json

        raw = self._settings.value("usb/slot_notes", "{}")
        if raw is None:
            return {}
        text = str(raw).strip()
        if not text:
            return {}
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return {}
        if not isinstance(payload, dict):
            return {}
        return {
            str(key).strip(): str(value).strip()
            for key, value in payload.items()
            if str(key).strip() and str(value).strip()
        }

    def set_usb_slot_notes(self, notes: dict[str, str]) -> None:
        import json

        cleaned = {
            str(key).strip(): str(value).strip()
            for key, value in notes.items()
            if str(key).strip() and str(value).strip()
        }
        self._settings.setValue("usb/slot_notes", json.dumps(cleaned, ensure_ascii=False))

    def set_usb_slot_note(self, module_name: str, note: str) -> None:
        module = str(module_name).strip()
        if not module:
            return
        notes = self.usb_slot_notes()
        text = str(note).strip()
        if text:
            notes[module] = text
        elif module in notes:
            del notes[module]
        self.set_usb_slot_notes(notes)

    @property
    def last_nav_index(self) -> int:
        value = self._settings.value("ui/last_nav_index", 0)
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    def set_last_nav_index(self, index: int) -> None:
        self._settings.setValue("ui/last_nav_index", max(0, int(index)))
        self._settings.sync()

    def sync(self) -> None:
        self._settings.sync()

    def session_clean_exit(self) -> bool:
        value = self._settings.value("session/clean_exit", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no"}

    def set_session_clean_exit(self, clean: bool) -> None:
        self._settings.setValue("session/clean_exit", bool(clean))

    def session_snapshot_raw(self) -> str:
        value = self._settings.value("session/snapshot", "")
        return str(value).strip() if value else ""

    def set_session_snapshot_raw(self, payload: str) -> None:
        self._settings.setValue("session/snapshot", payload or "")

    @property
    def app_profile(self) -> str:
        from app.services.config_profiles import normalize_profile

        value = self._settings.value("app/profile", "full_cockpit")
        return normalize_profile(str(value) if value else "full_cockpit")

    def set_app_profile(self, profile: str) -> None:
        from app.services.config_profiles import normalize_profile

        self._settings.setValue("app/profile", normalize_profile(profile))

    @property
    def bridge_wait_for_sim(self) -> bool:
        value = self._settings.value("bridge/wait_for_sim", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no"}

    def set_bridge_wait_for_sim(self, enabled: bool) -> None:
        self._settings.setValue("bridge/wait_for_sim", bool(enabled))

    @property
    def mobiflight_ped_fenix_mcc(self) -> str:
        """Optional path to PED-Fenix.mcc — used to auto-disable OHP-RMP1/2."""
        value = self._settings.value("mobiflight/ped_fenix_mcc", "")
        return str(value).strip() if value else ""

    def set_mobiflight_ped_fenix_mcc(self, path: str) -> None:
        self._settings.setValue("mobiflight/ped_fenix_mcc", str(path or "").strip())

    @property
    def swr_folder(self) -> str:
        value = self._settings.value("swr/folder", "")
        return str(value).strip() if value else ""

    def set_swr_folder(self, path: str) -> None:
        self._settings.setValue("swr/folder", path.strip())

    @property
    def swr_voice_pack(self) -> str:
        value = self._settings.value("swr/voice_pack", "swr")
        text = str(value).strip() if value else "swr"
        return text or "swr"

    def set_swr_voice_pack(self, voice_id: str) -> None:
        self._settings.setValue("swr/voice_pack", str(voice_id or "").strip())

    @property
    def swr_runway_override(self) -> str:
        value = self._settings.value("swr/runway_override", "auto")
        return str(value).strip() if value else "auto"

    def set_swr_runway_override(self, runway: str) -> None:
        self._settings.setValue("swr/runway_override", str(runway or "auto").strip())

    @property
    def swr_manual_volume(self) -> float:
        value = self._settings.value("swr/manual_volume", 0.75)
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.75

    def set_swr_manual_volume(self, level: float) -> None:
        self._settings.setValue("swr/manual_volume", max(0.0, min(1.0, float(level))))

    @property
    def swr_auto_start(self) -> bool:
        value = self._settings.value("swr/auto_start", False)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def set_swr_auto_start(self, enabled: bool) -> None:
        self._settings.setValue("swr/auto_start", bool(enabled))

    @property
    def swr_status_log_enabled(self) -> bool:
        value = self._settings.value("ui/log_swr_enabled", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no", "off"}

    def set_swr_status_log_enabled(self, enabled: bool) -> None:
        self._settings.setValue("ui/log_swr_enabled", bool(enabled))

    @property
    def live_dialog_log_enabled(self) -> bool:
        value = self._settings.value("ui/log_live_dialog_enabled", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no", "off"}

    def set_live_dialog_log_enabled(self, enabled: bool) -> None:
        self._settings.setValue("ui/log_live_dialog_enabled", bool(enabled))

    @property
    def maintenance_logbook_enabled(self) -> bool:
        value = self._settings.value("ui/log_maintenance_enabled", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no", "off"}

    def set_maintenance_logbook_enabled(self, enabled: bool) -> None:
        self._settings.setValue("ui/log_maintenance_enabled", bool(enabled))

    @property
    def swr_cabin_use_gsx(self) -> bool:
        value = self._settings.value("swr/cabin_use_gsx", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def set_swr_cabin_use_gsx(self, enabled: bool) -> None:
        self._settings.setValue("swr/cabin_use_gsx", bool(enabled))

    @property
    def main_auto_start_on_msfs(self) -> bool:
        value = self._settings.value("main/auto_start_on_msfs", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def set_main_auto_start_on_msfs(self, enabled: bool) -> None:
        self._settings.setValue("main/auto_start_on_msfs", bool(enabled))

    def swr_progress_state(self) -> dict:
        import json

        raw = self._settings.value("swr/progress_state", "")
        text = str(raw).strip() if raw else ""
        if not text:
            return {}
        try:
            payload = json.loads(text)
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def set_swr_progress_state(self, payload: dict) -> None:
        import json

        safe_payload = payload if isinstance(payload, dict) else {}
        self._settings.setValue(
            "swr/progress_state",
            json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":")),
        )

    @staticmethod
    def _normalize_acp_source(source: str | None) -> str:
        text = str(source or "").strip().upper()
        if text in {"ACP-FO", "FO", "FIRST OFFICER", "FIRST_OFFICER"}:
            return "ACP-FO"
        return "ACP"

    def _acp_encoder_map_key(self, source: str | None = None) -> str:
        normalized = self._normalize_acp_source(source)
        if normalized == "ACP-FO":
            return "sound/acp_fo_encoder_map"
        return "sound/acp_encoder_map"

    def acp_encoder_volume_targets(self, source: str | None = None) -> dict[str, str]:
        import json

        from app.services.volume_targets import ACP_ENCODER_IDS, DEFAULT_ENCODER_TARGETS

        raw = self._settings.value(self._acp_encoder_map_key(source), "")
        if not raw:
            return dict(DEFAULT_ENCODER_TARGETS)
        try:
            payload = json.loads(str(raw))
        except json.JSONDecodeError:
            return dict(DEFAULT_ENCODER_TARGETS)
        if not isinstance(payload, dict):
            return dict(DEFAULT_ENCODER_TARGETS)
        merged = dict(DEFAULT_ENCODER_TARGETS)
        for enc_id in ACP_ENCODER_IDS:
            value = payload.get(enc_id)
            if isinstance(value, str) and value.strip():
                normalized = value.strip().lower()
                if normalized == "chat":
                    normalized = "chatter"
                merged[enc_id] = normalized
        return merged

    def acp_encoder_volume_target(self, encoder_id: str, source: str | None = None) -> str:
        enc = str(encoder_id or "").strip().upper()
        if not enc:
            return ""
        result = self.acp_encoder_volume_targets(source).get(enc, "")
        # CAB (ENC7) ist fest fuer Ansagen reserviert (SWR), auf beiden ACP.
        if enc == "ENC7":
            return "swr"
        return result

    def set_acp_encoder_volume_target(
        self,
        encoder_id: str,
        target_id: str,
        source: str | None = None,
    ) -> None:
        import json

        from app.services.volume_targets import ACP_ENCODER_IDS, VOLUME_TARGETS

        enc = str(encoder_id or "").strip().upper()
        if enc not in ACP_ENCODER_IDS:
            return
        target = str(target_id or "").strip().lower()
        if target == "chat":
            target = "chatter"
        if target not in VOLUME_TARGETS:
            target = "none"
        if enc == "ENC7":
            target = "swr"
        mapping = self.acp_encoder_volume_targets(source)
        mapping[enc] = target
        self._settings.setValue(
            self._acp_encoder_map_key(source),
            json.dumps(mapping, ensure_ascii=False, sort_keys=True),
        )

    def set_acp_encoder_volume_targets(
        self,
        mapping: dict[str, str],
        source: str | None = None,
    ) -> None:
        for enc_id, target_id in mapping.items():
            self.set_acp_encoder_volume_target(enc_id, target_id, source)

    def acp_tab_source(self, tab_id: str) -> str:
        key = f"sound/{str(tab_id).strip().lower()}_source"
        default = "ACP-FO" if str(tab_id).strip().lower() == "acp_tab_b" else "ACP"
        raw = self._settings.value(key, default)
        return self._normalize_acp_source(raw)

    def set_acp_tab_source(self, tab_id: str, source: str) -> None:
        key = f"sound/{str(tab_id).strip().lower()}_source"
        self._settings.setValue(key, self._normalize_acp_source(source))

    def acp_response_profile(self, source: str | None = None) -> str:
        normalized = self._normalize_acp_source(source)
        key = f"sound/acp_profile/{normalized}"
        raw = str(self._settings.value(key, "stable") or "").strip().lower()
        return "fast" if raw == "fast" else "stable"

    def set_acp_response_profile(self, profile: str, source: str | None = None) -> None:
        normalized = self._normalize_acp_source(source)
        value = "fast" if str(profile or "").strip().lower() == "fast" else "stable"
        self._settings.setValue(f"sound/acp_profile/{normalized}", value)

    def acp_windows_audio_priority(self, source: str | None = None) -> bool:
        normalized = self._normalize_acp_source(source)
        key = f"sound/acp_windows_priority/{normalized}"
        raw = self._settings.value(key, True)
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() not in {"0", "false", "no", "off"}

    def set_acp_windows_audio_priority(self, enabled: bool, source: str | None = None) -> None:
        normalized = self._normalize_acp_source(source)
        self._settings.setValue(f"sound/acp_windows_priority/{normalized}", bool(enabled))

    def acp_encoder_hard_lock(self, encoder_id: str, source: str | None = None) -> bool:
        enc = str(encoder_id or "").strip().upper()
        if not enc:
            return False
        normalized = self._normalize_acp_source(source)
        key = f"sound/acp_hard_lock/{normalized}/{enc}"
        raw = self._settings.value(key, False)
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}

    def set_acp_encoder_hard_lock(
        self,
        encoder_id: str,
        enabled: bool,
        source: str | None = None,
    ) -> None:
        enc = str(encoder_id or "").strip().upper()
        if not enc:
            return
        normalized = self._normalize_acp_source(source)
        key = f"sound/acp_hard_lock/{normalized}/{enc}"
        self._settings.setValue(key, bool(enabled))

    def acp_dual_write_ratio(self, source: str | None = None) -> float:
        normalized = self._normalize_acp_source(source)
        key = f"sound/acp_dual_write_ratio/{normalized}"
        raw = self._settings.value(key, 1.0)
        try:
            return max(0.0, min(1.0, float(raw)))
        except (TypeError, ValueError):
            return 1.0

    def set_acp_dual_write_ratio(self, value: float, source: str | None = None) -> None:
        normalized = self._normalize_acp_source(source)
        self._settings.setValue(
            f"sound/acp_dual_write_ratio/{normalized}",
            max(0.0, min(1.0, float(value))),
        )

    def acp_encoder_calibration(self, encoder_id: str, source: str | None = None) -> tuple[float, float, float]:
        enc = str(encoder_id or "").strip().upper()
        normalized = self._normalize_acp_source(source)
        base = f"sound/acp_calibration/{normalized}/{enc}"
        vmin = self._settings.value(base + "/min", 0.0)
        vmax = self._settings.value(base + "/max", 1.0)
        vcenter = self._settings.value(base + "/center", 0.5)
        try:
            min_v = float(vmin)
            max_v = float(vmax)
            ctr = float(vcenter)
        except (TypeError, ValueError):
            return 0.0, 1.0, 0.5
        min_v = max(0.0, min(1.0, min_v))
        max_v = max(min_v + 0.001, min(1.0, max_v))
        ctr = max(min_v, min(max_v, ctr))
        return min_v, max_v, ctr

    def set_acp_encoder_calibration(
        self,
        encoder_id: str,
        *,
        min_value: float,
        max_value: float,
        center_value: float,
        source: str | None = None,
    ) -> None:
        enc = str(encoder_id or "").strip().upper()
        if not enc:
            return
        normalized = self._normalize_acp_source(source)
        min_v = max(0.0, min(1.0, float(min_value)))
        max_v = max(min_v + 0.001, min(1.0, float(max_value)))
        ctr = max(min_v, min(max_v, float(center_value)))
        base = f"sound/acp_calibration/{normalized}/{enc}"
        self._settings.setValue(base + "/min", min_v)
        self._settings.setValue(base + "/max", max_v)
        self._settings.setValue(base + "/center", ctr)

    _ACP_AUDIO_ROUTING_DEFAULTS: dict[str, str] = {
        "pilot_out": "Headset Pilot (Ausgabe)",
        "pilot_in": "Mikrofon Pilot (Eingabe)",
        "copilot_out": "Headset Copilot (Ausgabe)",
        "copilot_in": "Mikrofon Copilot (Eingabe)",
        "speaker_out": "Lautsprecher",
    }

    def acp_audio_routing_device(self, key: str, source: str | None = None) -> str:
        normalized = self._normalize_acp_source(source or self.acp_audio_routing_source())
        setting_key = f"sound/audio_routing/{normalized}/{key}"
        default = self._ACP_AUDIO_ROUTING_DEFAULTS.get(key, "")
        raw = self._settings.value(setting_key, "")
        if not str(raw or "").strip():
            legacy = self._settings.value(f"sound/audio_routing/{key}", default)
            raw = legacy
        text = str(raw or "").strip()
        return text or default

    def set_acp_audio_routing_device(self, key: str, value: str, source: str | None = None) -> None:
        normalized = self._normalize_acp_source(source or self.acp_audio_routing_source())
        setting_key = f"sound/audio_routing/{normalized}/{key}"
        self._settings.setValue(setting_key, str(value or "").strip())

    def acp_audio_routing_source(self) -> str:
        raw = self._settings.value("sound/audio_routing/source", "ACP")
        return self._normalize_acp_source(raw)

    def set_acp_audio_routing_source(self, source: str) -> None:
        self._settings.setValue(
            "sound/audio_routing/source",
            self._normalize_acp_source(source),
        )

    @property
    def update_repo(self) -> str:
        value = self._settings.value("update/repo", DEFAULT_UPDATE_REPO)
        cleaned = str(value).strip() if value else DEFAULT_UPDATE_REPO
        cleaned = cleaned or DEFAULT_UPDATE_REPO
        if cleaned.lower() in {r.lower() for r in _DEAD_UPDATE_REPOS}:
            self.set_update_repo(DEFAULT_UPDATE_REPO)
            return DEFAULT_UPDATE_REPO
        return cleaned

    def set_update_repo(self, repo: str) -> None:
        text = str(repo or DEFAULT_UPDATE_REPO).strip().strip("/")
        self._settings.setValue("update/repo", text or DEFAULT_UPDATE_REPO)

    @property
    def update_channel(self) -> str:
        value = str(self._settings.value("update/channel", "stable") or "stable").strip().lower()
        return value if value in ("stable", "beta") else "stable"

    def set_update_channel(self, channel: str) -> None:
        text = str(channel or "stable").strip().lower()
        self._settings.setValue("update/channel", text if text in ("stable", "beta") else "stable")

    @property
    def update_auto_check(self) -> bool:
        value = self._settings.value("update/auto_check", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no", "off"}

    def set_update_auto_check(self, enabled: bool) -> None:
        self._settings.setValue("update/auto_check", bool(enabled))

    @property
    def update_check_hours(self) -> int:
        try:
            hours = int(self._settings.value("update/check_hours", 12))
        except Exception:
            hours = 12
        return max(1, min(168, hours))

    def set_update_check_hours(self, hours: int) -> None:
        self._settings.setValue("update/check_hours", max(1, min(168, int(hours))))

    @property
    def update_last_check_ts(self) -> float:
        try:
            return float(self._settings.value("update/last_check_ts", 0) or 0)
        except Exception:
            return 0.0

    def set_update_last_check_ts(self, ts: float) -> None:
        self._settings.setValue("update/last_check_ts", float(ts))

    @property
    def update_ignore_version(self) -> str:
        return str(self._settings.value("update/ignore_version", "") or "").strip()

    @property
    def update_ignore_until_ts(self) -> float:
        try:
            return float(self._settings.value("update/ignore_until_ts", 0) or 0)
        except Exception:
            return 0.0

    def set_update_ignore(self, version: str, until_ts: float) -> None:
        self._settings.setValue("update/ignore_version", str(version or "").strip())
        self._settings.setValue("update/ignore_until_ts", float(until_ts or 0))

    def clear_update_ignore(self) -> None:
        self._settings.setValue("update/ignore_version", "")
        self._settings.setValue("update/ignore_until_ts", 0)

    @property
    def fw_app_update_repo(self) -> str:
        value = self._settings.value("fw_app_update/repo", DEFAULT_FW_APP_UPDATE_REPO)
        cleaned = str(value).strip() if value else DEFAULT_FW_APP_UPDATE_REPO
        return cleaned or DEFAULT_FW_APP_UPDATE_REPO

    def set_fw_app_update_repo(self, repo: str) -> None:
        text = str(repo or DEFAULT_FW_APP_UPDATE_REPO).strip().strip("/")
        self._settings.setValue("fw_app_update/repo", text or DEFAULT_FW_APP_UPDATE_REPO)

    @property
    def fw_app_update_channel(self) -> str:
        value = str(
            self._settings.value("fw_app_update/channel", "stable") or "stable"
        ).strip().lower()
        return value if value in ("stable", "beta") else "stable"

    def set_fw_app_update_channel(self, channel: str) -> None:
        text = str(channel or "stable").strip().lower()
        self._settings.setValue(
            "fw_app_update/channel",
            text if text in ("stable", "beta") else "stable",
        )

    @property
    def fw_app_update_auto_check(self) -> bool:
        value = self._settings.value("fw_app_update/auto_check", True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no", "off"}

    def set_fw_app_update_auto_check(self, enabled: bool) -> None:
        self._settings.setValue("fw_app_update/auto_check", bool(enabled))

    @property
    def fw_app_update_check_hours(self) -> int:
        try:
            hours = int(self._settings.value("fw_app_update/check_hours", 12))
        except Exception:
            hours = 12
        return max(1, min(168, hours))

    def set_fw_app_update_check_hours(self, hours: int) -> None:
        self._settings.setValue("fw_app_update/check_hours", max(1, min(168, int(hours))))

    @property
    def fw_app_update_last_check_ts(self) -> float:
        try:
            return float(self._settings.value("fw_app_update/last_check_ts", 0) or 0)
        except Exception:
            return 0.0

    def set_fw_app_update_last_check_ts(self, ts: float) -> None:
        self._settings.setValue("fw_app_update/last_check_ts", float(ts))

    @property
    def fw_app_update_ignore_version(self) -> str:
        return str(self._settings.value("fw_app_update/ignore_version", "") or "").strip()

    @property
    def fw_app_update_ignore_until_ts(self) -> float:
        try:
            return float(self._settings.value("fw_app_update/ignore_until_ts", 0) or 0)
        except Exception:
            return 0.0

    def set_fw_app_update_ignore(self, version: str, until_ts: float) -> None:
        self._settings.setValue("fw_app_update/ignore_version", str(version or "").strip())
        self._settings.setValue("fw_app_update/ignore_until_ts", float(until_ts or 0))

    def clear_fw_app_update_ignore(self) -> None:
        self._settings.setValue("fw_app_update/ignore_version", "")
        self._settings.setValue("fw_app_update/ignore_until_ts", 0)
