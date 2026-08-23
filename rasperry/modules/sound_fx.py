"""Cockpit Click / Chime / Power-Down – QtMultimedia + aplay/pygame Fallback."""

from __future__ import annotations

import logging
import math
import platform
import struct
import subprocess
import wave
from pathlib import Path

logger = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent.parent / "assets" / "sounds"


def _write_tone_wav(
    path: Path,
    freq_hz: float,
    duration_s: float,
    volume: float = 0.35,
    sample_rate: int = 22050,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sample_rate * duration_s)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n):
            env = 1.0
            attack = int(0.005 * sample_rate)
            release = int(0.04 * sample_rate)
            if i < attack:
                env = i / max(1, attack)
            elif i > n - release:
                env = max(0.0, (n - i) / max(1, release))
            sample = int(
                32767 * volume * env * math.sin(2 * math.pi * freq_hz * i / sample_rate)
            )
            frames += struct.pack("<h", sample)
        wf.writeframes(frames)


def _write_powerdown_wav(path: Path, sample_rate: int = 22050) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    duration_s = 0.55
    n = int(sample_rate * duration_s)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        phase = 0.0
        for i in range(n):
            t = i / n
            freq = 720 * (1.0 - 0.75 * t)
            phase += 2 * math.pi * freq / sample_rate
            env = (1.0 - t) ** 1.4 * 0.32
            sample = int(32767 * env * math.sin(phase))
            frames += struct.pack("<h", sample)
        wf.writeframes(frames)


def ensure_sound_assets() -> tuple[Path, Path, Path]:
    click = ASSETS / "click.wav"
    chime = ASSETS / "chime.wav"
    powerdown = ASSETS / "powerdown.wav"
    if not click.exists():
        _write_tone_wav(click, freq_hz=1800, duration_s=0.045, volume=0.28)
    if not chime.exists():
        _write_tone_wav(chime, freq_hz=880, duration_s=0.14, volume=0.32)
    if not powerdown.exists():
        _write_powerdown_wav(powerdown)
    return click, chime, powerdown


def _play_wav_file(path: Path) -> bool:
    """Linux/Pi: aplay oder pygame; Windows: winsound."""
    try:
        if platform.system().lower() == "windows":
            import winsound

            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("winsound: %s", exc)

    for cmd in (
        ["aplay", "-q", str(path)],
        ["paplay", str(path)],
    ):
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except FileNotFoundError:
            continue
        except Exception as exc:  # noqa: BLE001
            logger.debug("Play %s: %s", cmd[0], exc)

    try:
        import pygame

        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=22050, size=-16, channels=1, buffer=512)
        sound = pygame.mixer.Sound(str(path))
        sound.play()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("pygame mixer: %s", exc)

    return False


class CockpitSound:
    """Thread-sicher nutzbar vom GUI-Thread; nie blockierend/crashend."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._click_fx = None
        self._chime_fx = None
        self._power_fx = None
        self._paths: dict[str, Path] = {}
        self._ready = False
        if enabled:
            self._init_backend()

    def _init_backend(self) -> None:
        try:
            click, chime, powerdown = ensure_sound_assets()
            self._paths = {
                "click": click,
                "chime": chime,
                "powerdown": powerdown,
            }
            from PySide6.QtCore import QUrl
            from PySide6.QtMultimedia import QSoundEffect

            self._click_fx = QSoundEffect()
            self._click_fx.setSource(QUrl.fromLocalFile(str(click)))
            self._click_fx.setVolume(0.55)

            self._chime_fx = QSoundEffect()
            self._chime_fx.setSource(QUrl.fromLocalFile(str(chime)))
            self._chime_fx.setVolume(0.5)

            self._power_fx = QSoundEffect()
            self._power_fx.setSource(QUrl.fromLocalFile(str(powerdown)))
            self._power_fx.setVolume(0.55)

            self._ready = True
            logger.info("Cockpit-Sound (QSoundEffect) bereit")
        except Exception as exc:  # noqa: BLE001
            logger.info("QSoundEffect nicht verfügbar (%s) – Datei-Fallback", exc)
            self._ready = False
            try:
                click, chime, powerdown = ensure_sound_assets()
                self._paths = {
                    "click": click,
                    "chime": chime,
                    "powerdown": powerdown,
                }
            except Exception:  # noqa: BLE001
                pass

    def play_click(self) -> None:
        self._play("click", self._click_fx, 1000, 40)

    def play_chime(self) -> None:
        self._play("chime", self._chime_fx, 880, 120)

    def play_powerdown(self) -> None:
        self._play("powerdown", self._power_fx, 400, 200)

    def _play(self, key: str, fx, freq: int, ms: int) -> None:
        if not self.enabled:
            return
        try:
            if self._ready and fx is not None:
                fx.play()
                return
        except Exception as exc:  # noqa: BLE001
            logger.debug("QSoundEffect play: %s", exc)

        path = self._paths.get(key)
        if path is not None and path.exists():
            if _play_wav_file(path):
                return

        self._beep_fallback(freq, ms)

    @staticmethod
    def _beep_fallback(freq: int, ms: int) -> None:
        try:
            import winsound

            winsound.Beep(freq, ms)
        except Exception:  # noqa: BLE001
            logger.debug("Kein Audio-Fallback verfügbar")
