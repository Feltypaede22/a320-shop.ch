"""Smoke-Tests — Scan, Duplikat-Warnung, Navigation."""

from __future__ import annotations

import unittest

from app.models.pcb import PcbBoard
from app.services.config_profiles import (
    PROFILE_FULL_COCKPIT,
    PROFILE_SIM_ONLY,
    behavior_for,
    normalize_profile,
)
from app.services.settings_manager import SettingsManager
from app.services.usb_port_diagnostics import collect_duplicate_usb_warnings
from app.ui.controllers.navigation_controller import NAV_ENTRIES


class SmokeNavigationTests(unittest.TestCase):
    def test_nav_indices_unique(self) -> None:
        indices = [e.page_index for e in NAV_ENTRIES]
        self.assertEqual(len(indices), len(set(indices)))

    def test_nav_covers_nine_pages(self) -> None:
        self.assertEqual(len(NAV_ENTRIES), 9)


class SmokeDuplicateUsbTests(unittest.TestCase):
    def test_no_duplicate_on_distinct_ids(self) -> None:
        boards = [
            PcbBoard(id="a", name="RMP", module_name="RMP", source_file="", usb_serial="1&AAA&0&1"),
            PcbBoard(id="b", name="WXR", module_name="PED-WXR", source_file="", usb_serial="1&BBB&0&2"),
        ]
        self.assertEqual(collect_duplicate_usb_warnings(boards), [])

    def test_warns_on_shared_usb_id(self) -> None:
        boards = [
            PcbBoard(id="a", name="RMP", module_name="RMP", source_file="", usb_serial="1&AAA&0&1"),
            PcbBoard(id="b", name="WXR", module_name="PED-WXR", source_file="", usb_serial="1&AAA&0&1"),
        ]
        warnings = collect_duplicate_usb_warnings(boards)
        self.assertEqual(len(warnings), 1)
        self.assertIn("AAA", warnings[0].message)


class SmokeProfileTests(unittest.TestCase):
    def test_sim_only_waits_for_sim(self) -> None:
        settings = SettingsManager()
        settings.set_app_profile(PROFILE_SIM_ONLY)
        behavior = behavior_for(settings)
        self.assertTrue(behavior.wait_for_sim_before_bridge)

    def test_normalize_invalid(self) -> None:
        self.assertEqual(normalize_profile("invalid"), PROFILE_FULL_COCKPIT)


class SmokePanelRegistryTests(unittest.TestCase):
    def test_rmp_registered(self) -> None:
        from app.services.panels import panel_registry

        module = panel_registry().get("RMP")
        self.assertIsNotNone(module)
        assert module is not None
        self.assertEqual(module.firmware_profile, "rmp")
        self.assertEqual(module.zone, "ped")

    def test_label_for_unknown(self) -> None:
        from app.services.panels import panel_registry

        self.assertEqual(panel_registry().label_for("UNKNOWN-X", fallback="X"), "X")


if __name__ == "__main__":
    unittest.main()
