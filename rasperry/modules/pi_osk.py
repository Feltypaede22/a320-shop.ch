"""On-Screen-Keyboard auf Raspberry Pi (7″) – Toggle Onboard."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from typing import Optional

logger = logging.getLogger(__name__)


def _env_display() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    home = env.get("HOME") or os.path.expanduser("~")
    env.setdefault("XAUTHORITY", os.path.join(home, ".Xauthority"))
    try:
        uid = os.getuid()  # type: ignore[attr-defined]
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    except AttributeError:
        pass
    return env


def _running(name: str) -> bool:
    try:
        r = subprocess.run(
            ["pgrep", "-x", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return r.returncode == 0
    except OSError:
        return False


def _kill(name: str) -> None:
    try:
        subprocess.run(
            ["pkill", "-x", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        pass


def launch_on_screen_keyboard(*, width: int = 800, height: int = 220) -> tuple[bool, str]:
    """
    Toggle Bildschirmtastatur (Onboard bevorzugt, für X11/xcb).
    Bei Start: unten am 7″-Display (800×480).
    Returns: (ok, message) — message enthält 'EIN' oder 'AUS'.
    """
    env = _env_display()

    if _running("onboard"):
        _kill("onboard")
        time.sleep(0.15)
        return True, "Tastatur AUS"

    onboard = shutil.which("onboard")
    if onboard:
        # Phone-Layout, unten auf 7″ (480 - 220 ≈ y=260)
        y = max(0, 480 - int(height))
        cmd = [
            onboard,
            "-l",
            "Phone",
            "-t",
            "Droid",
            "--size",
            f"{int(width)}x{int(height)}",
            "-x",
            "0",
            "-y",
            str(y),
        ]
        try:
            subprocess.Popen(
                cmd,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            time.sleep(0.25)
            # Nach vorne holen falls vorhanden
            for raise_cmd in (
                ["wmctrl", "-a", "Onboard"],
                ["xdotool", "search", "--name", "Onboard", "windowactivate"],
            ):
                if shutil.which(raise_cmd[0]):
                    subprocess.run(
                        raise_cmd,
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                    break
            logger.info("Onboard gestartet %sx%s @ y=%s", width, height, y)
            return True, "Tastatur EIN (onboard)"
        except OSError as exc:
            logger.warning("onboard fehlgeschlagen: %s", exc)

    # Fallbacks
    for exe, args in (
        ("matchbox-keyboard", []),
        ("squeekboard", []),
        ("wvkbd-mobintl", []),
    ):
        path = shutil.which(exe)
        if not path:
            continue
        if _running(exe):
            _kill(exe)
            return True, "Tastatur AUS"
        try:
            subprocess.Popen(
                [path, *args],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True, f"Tastatur EIN ({exe})"
        except OSError as exc:
            logger.warning("%s fehlgeschlagen: %s", exe, exc)

    return False, "Keine Tastatur. sudo apt install onboard"


def which_osk() -> Optional[str]:
    for name in ("onboard", "matchbox-keyboard", "squeekboard", "wvkbd-mobintl"):
        if shutil.which(name):
            return name
    return None
