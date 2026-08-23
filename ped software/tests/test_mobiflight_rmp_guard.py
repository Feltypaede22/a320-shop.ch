from __future__ import annotations

import json
from pathlib import Path

from app.services.mobiflight_rmp_guard import (
    disable_ohp_rmp_in_mcc,
    enable_ohp_rmp_in_mcc,
    find_ped_fenix_mcc,
)


def test_disable_ohp_rmp_in_mcc(tmp_path: Path) -> None:
    mcc = {
        "Name": "PED-Fenix",
        "ConfigFiles": [
            {
                "Label": "main",
                "FileName": "x.mcc",
                "ReferenceOnly": False,
                "EmbedContent": True,
                "ConfigItems": [
                    {
                        "Name": "PED-RMP1-VHF1",
                        "Type": "InputConfigItem",
                        "ModuleSerial": "OHP-RMP1/ SN-26F-964",
                        "Active": True,
                    },
                    {
                        "Name": "PED-RMP2-ENC-IN",
                        "Type": "InputConfigItem",
                        "ModuleSerial": "OHP-RMP2/ SN-6C7-253",
                        "Active": True,
                    },
                    {
                        "Name": "OTHER",
                        "Type": "InputConfigItem",
                        "ModuleSerial": "ACP1/ SN-1",
                        "Active": True,
                    },
                ],
            }
        ],
    }
    path = tmp_path / "PED-Fenix.mcc"
    path.write_text(json.dumps(mcc), encoding="utf-8")

    result = disable_ohp_rmp_in_mcc(path)
    assert result.ok
    assert result.changed
    assert result.disabled == 2
    assert result.already_off == 0

    data = json.loads(path.read_text(encoding="utf-8"))
    items = data["ConfigFiles"][0]["ConfigItems"]
    assert items[0]["Active"] is False
    assert items[1]["Active"] is False
    assert items[2]["Active"] is True
    assert Path(result.backup_path).is_file()

    again = disable_ohp_rmp_in_mcc(path)
    assert again.ok
    assert not again.changed
    assert again.disabled == 0
    assert again.already_off == 2


def test_find_ped_fenix_mcc_explicit(tmp_path: Path) -> None:
    path = tmp_path / "PED-Fenix.mcc"
    path.write_text("{}", encoding="utf-8")
    found = find_ped_fenix_mcc(str(path))
    assert found == path


def test_enable_ohp_rmp_restores_active(tmp_path: Path) -> None:
    mcc = {
        "Name": "PED-Fenix",
        "ConfigFiles": [
            {
                "ConfigItems": [
                    {
                        "Name": "PED-RMP1-VHF1",
                        "Type": "InputConfigItem",
                        "ModuleSerial": "OHP-RMP1/ SN-26F-964",
                        "Active": False,
                    },
                    {
                        "Name": "OTHER",
                        "ModuleSerial": "ACP1/ SN-1",
                        "Active": False,
                    },
                ]
            }
        ],
    }
    path = tmp_path / "PED-Fenix.mcc"
    path.write_text(json.dumps(mcc), encoding="utf-8")
    result = enable_ohp_rmp_in_mcc(path)
    assert result.ok and result.changed
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["ConfigFiles"][0]["ConfigItems"][0]["Active"] is True
    assert data["ConfigFiles"][0]["ConfigItems"][1]["Active"] is False
