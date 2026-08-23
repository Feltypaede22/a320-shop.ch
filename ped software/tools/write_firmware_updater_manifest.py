"""Schreibt updates/firmware-updater/latest.json mit SHA256 der Release-ZIP."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: write_firmware_updater_manifest.py <zip-path> <version>")
        return 1

    zip_path = Path(sys.argv[1]).resolve()
    version = sys.argv[2].strip()
    if not zip_path.is_file():
        print("ZIP not found:", zip_path)
        return 1

    digest = sha256_file(zip_path)
    size = zip_path.stat().st_size
    repo = "Feltypaede22/a320-shop.ch"
    asset_name = zip_path.name
    download_url = (
        f"https://github.com/{repo}/releases/download/v{version}/{asset_name}"
    )

    manifest = {
        "version": version,
        "channel": "stable",
        "stable": {
            "version": version,
            "channel": "stable",
            "changelog": f"SkyPanel Firmware Updater {version}",
            "download_url": download_url,
            "sha256": digest,
            "size": size,
        },
    }

    out = Path(__file__).resolve().parent.parent / "updates" / "firmware-updater" / "latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Wrote", out)
    print("sha256", digest)
    print("size", size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
