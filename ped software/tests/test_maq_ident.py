"""Tests für MAQ IDENT/VER Parser."""

from __future__ import annotations

import unittest

from app.services.maq_ident import parse_maq_ident_line
from app.services.maq_rmp_protocol import is_rmp_ident_line, is_rmp_maq_ident_line
from app.services.serial_devices import parse_panel_probe_line, pro_micro_port_mode


class MaqIdentParserTests(unittest.TestCase):
    SAMPLE = (
        "IDENT:RMP, v1.6 MAQ, SN:RMP-AEF5F5F2;STATE:RUNNING;REG:D-A320;"
    )

    def test_parse_rmp_maq_ident(self) -> None:
        info = parse_maq_ident_line(self.SAMPLE)
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.panel, "RMP")
        self.assertEqual(info.firmware_version, "1.6")
        self.assertEqual(info.firmware_family, "maq")
        self.assertTrue(info.is_maq)
        self.assertEqual(info.hardware_sn, "RMP-AEF5F5F2")

    def test_rmp_maq_helpers(self) -> None:
        self.assertTrue(is_rmp_ident_line(self.SAMPLE))
        self.assertTrue(is_rmp_maq_ident_line(self.SAMPLE))

    def test_custom_rmp_without_maq_keyword(self) -> None:
        line = "IDENT:RMP, v2.0 CUSTOM, SN:RMP-ABCDEF12;STATE:RUNNING;"
        info = parse_maq_ident_line(line)
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.panel, "RMP")
        self.assertFalse(info.is_maq)
        self.assertEqual(info.firmware_family, "custom")
        self.assertTrue(is_rmp_ident_line(line))
        self.assertFalse(is_rmp_maq_ident_line(line))

    def test_panel_probe_result_fields(self) -> None:
        result = parse_panel_probe_line(self.SAMPLE)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.panel, "RMP")
        self.assertEqual(result.firmware_version, "1.6")
        self.assertTrue(result.is_maq)
        self.assertEqual(result.hardware_sn, "RMP-AEF5F5F2")


class ProMicroPortModeTests(unittest.TestCase):
    def test_missing_port_is_not_bootloader(self) -> None:
        self.assertEqual(pro_micro_port_mode("COM999", fast=True), "missing")
