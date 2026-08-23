"""
TTS: Windows = nur PowerShell System.Speech (kein pyttsx3).
Linux = espeak. Niemals Exceptions nach außen.
"""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess

logger = logging.getLogger(__name__)

# Windows: kein Konsolenfenster für PowerShell
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def speak_text(text: str, language: str = "en") -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    try:
        if platform.system().lower() == "windows":
            return _speak_powershell(cleaned)
        return _speak_espeak(cleaned, language)
    except Exception as exc:  # noqa: BLE001
        print(f"[TTS] Fehler abgefangen: {exc}")
        logger.warning("TTS Fehler: %s", exc)
        return False


def _speak_powershell(text: str) -> bool:
    """Natives Windows TTS via System.Speech.Synthesis.SpeechSynthesizer."""
    safe = (
        text.replace("'", "''")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("–", "-")
        .replace("—", "-")
    )
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.Speak('{safe}');"
    )
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=120,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
        if completed.returncode == 0:
            print("[TTS] PowerShell SpeechSynthesizer OK")
            return True
        err = (completed.stderr or b"").decode("utf-8", errors="replace")
        print(f"[TTS] PowerShell Exit {completed.returncode}: {err[:200]}")
    except Exception as exc:  # noqa: BLE001
        print(f"[TTS] PowerShell Fehler: {exc}")
    return False


def _speak_espeak(text: str, language: str) -> bool:
    voice = "de" if (language or "").lower().startswith("de") else "en"
    for binary in ("espeak-ng", "espeak"):
        if shutil.which(binary) is None:
            continue
        try:
            proc = subprocess.Popen(
                [binary, "-v", voice, "-s", "155", text],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            proc.wait(timeout=90)
            return proc.returncode == 0
        except Exception as exc:  # noqa: BLE001
            print(f"[TTS] {binary}: {exc}")
    return False
