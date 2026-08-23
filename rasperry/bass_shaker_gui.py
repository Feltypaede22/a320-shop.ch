#!/usr/bin/env python3
"""
Bass-Shaker Controller für MSFS 2020 / 2024 (stand-alone).

- SimConnect-Telemetrie (N1, APU, Ground Speed, On Ground, Vertical Speed)
  wie Crew Announcement: direkte Request() für A: und L: — kein MobiFlight/WASM
- Tieffrequente Sinus-/Rausch-Vibrationen via sounddevice + numpy
- Ausgabe auf bis zu 3 USB-Soundkarten (z. B. Sabrent)
- PySide6 Dark Cockpit-UI, Threads frieren die GUI nicht ein

Start:
    python bass_shaker_gui.py

Abhängigkeiten:
    pip install PySide6 SimConnect sounddevice numpy
"""

from __future__ import annotations

import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import sounddevice as sd
from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# =============================================================================
# Pfade / Persistenz (Lautsprecher merken)
# =============================================================================
ROOT = Path(__file__).resolve().parent
SETTINGS_PATH = ROOT / "data" / "bass_shaker_settings.json"

# Wie Crew Announcement / Test ordner: direkte SimConnect-Requests (kein MobiFlight/WASM)
APU_LVAR_CANDIDATES = (
    "L:A320_Sound:APU_N1",  # Fenix
    "L:A32NX_APU_N",  # FlyByWire
    "L:I_OH_ELEC_APU_START_L",  # Fenix AVAIL
    "L:I_OH_ELEC_APU_START_U",
)


def load_settings() -> dict:
    try:
        if SETTINGS_PATH.exists():
            return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def save_settings(data: dict) -> None:
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        cur = load_settings()
        cur.update(data)
        SETTINGS_PATH.write_text(
            json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


# =============================================================================
# Audio / Mapping Konstanten
# =============================================================================
SAMPLE_RATE_FALLBACK = 48000
BLOCK_SIZE = 1024
RECONNECT_S = 3.0
TEST_BEEP_HZ = 440.0  # klar hörbar (40 Hz ist auf PC-Boxen oft tot)

# Engine: Idle → Takeoff
ENG_FREQ_IDLE = 22.0
ENG_FREQ_TO = 55.0
ENG_N1_IDLE = 20.0
ENG_N1_TO = 95.0

APU_FREQ = 38.0
APU_START_PCT = 5.0  # ab hier hör-/fühlbar (nicht erst bei 90%)
APU_FULL_PCT = 95.0

GROUND_FREQ_BASE = 28.0
TOUCHDOWN_FREQ = 45.0
TOUCHDOWN_DECAY_S = 0.55

# Auf normalen PC-Boxen sind 20–40 Hz oft unhörbar → leichte Oberwelle
SPEAKER_HARMONIC = True


STYLE = """
QWidget#Root {
    background-color: #0B1220;
    color: #E2E8F0;
    font-family: "Segoe UI", "DejaVu Sans", sans-serif;
    font-size: 13px;
}
QLabel#Brand {
    color: #38BDF8;
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 2px;
}
QLabel#Sub {
    color: #64748B;
    font-size: 11px;
}
QLabel#Section {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.2px;
}
QFrame#Card {
    background-color: #111827;
    border: 1px solid #1F2937;
    border-radius: 10px;
}
QLabel#LedOn {
    background-color: #065F46;
    color: #ECFDF5;
    border: 1px solid #34D399;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 700;
}
QLabel#LedOff {
    background-color: #450A0A;
    color: #FEE2E2;
    border: 1px solid #F87171;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 700;
}
QLabel#TeleValue {
    color: #F8FAFC;
    font-size: 16px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", monospace;
}
QLabel#TeleName {
    color: #64748B;
    font-size: 10px;
    font-weight: 600;
}
QComboBox, QSlider {
    min-height: 28px;
}
QComboBox {
    background-color: #0F172A;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px 8px;
    color: #E2E8F0;
}
QComboBox QAbstractItemView {
    background-color: #0F172A;
    color: #E2E8F0;
    selection-background-color: #1D4ED8;
}
QCheckBox { spacing: 8px; color: #CBD5E1; font-weight: 600; }
QSlider::groove:horizontal {
    height: 6px;
    background: #1E293B;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 16px;
    margin: -6px 0;
    background: #38BDF8;
    border-radius: 8px;
}
QSlider::sub-page:horizontal {
    background: #0284C7;
    border-radius: 3px;
}
QPushButton#StartBtn {
    background-color: #15803D;
    color: white;
    border: none;
    border-radius: 8px;
    font-weight: 800;
    min-height: 42px;
    padding: 0 18px;
}
QPushButton#StartBtn:hover { background-color: #16A34A; }
QPushButton#StartBtn:disabled { background-color: #1E293B; color: #64748B; }
QPushButton#StopBtn {
    background-color: #B91C1C;
    color: white;
    border: none;
    border-radius: 8px;
    font-weight: 800;
    min-height: 42px;
    padding: 0 18px;
}
QPushButton#StopBtn:hover { background-color: #DC2626; }
QPushButton#StopBtn:disabled { background-color: #1E293B; color: #64748B; }
QLabel#Pct {
    color: #38BDF8;
    font-family: "Consolas", monospace;
    min-width: 40px;
}
"""


# =============================================================================
# Shared State
# =============================================================================
@dataclass
class Telemetry:
    connected: bool = False
    n1_pct: float = 0.0
    apu_pct: float = 0.0
    ground_speed_kts: float = 0.0
    on_ground: bool = True
    vertical_speed_fpm: float = 0.0
    message: str = "Getrennt"


@dataclass
class EffectSettings:
    apu_on: bool = True
    apu_gain: float = 0.55
    eng_on: bool = True
    eng_gain: float = 0.70
    ground_on: bool = True
    ground_gain: float = 0.45
    touch_on: bool = True
    touch_gain: float = 0.85


NUM_OUTPUTS = 3  # wie Windows: mehrere Ausgabegeräte gleichzeitig


@dataclass
class SharedBus:
    telemetry: Telemetry = field(default_factory=Telemetry)
    effects: EffectSettings = field(default_factory=EffectSettings)
    audio_running: bool = False
    # Bis zu 3 Geräte (None = Slot ungenutzt), Gain 0..1 je Slot
    output_devices: list[int | None] = field(
        default_factory=lambda: [None] * NUM_OUTPUTS
    )
    output_gains: list[float] = field(
        default_factory=lambda: [1.0] * NUM_OUTPUTS
    )
    master_gain: float = 1.0  # 0..2
    preview_demo: bool = False  # Töne ohne MSFS (zum Testen)
    touchdown_pulse: float = 0.0  # 1.0 → 0.0 Decay
    test_tone_s: float = 0.0  # >0: hörbarer Testton unabhängig von MSFS
    _prev_on_ground: bool | None = None
    _prev_vs: float = 0.0
    last_audio_error: str = ""


# =============================================================================
# SimConnect — wie Crew Announcement: Request() für A: und L: (kein WASM)
# =============================================================================
class SimConnectWorker(QThread):
    status = Signal(bool, str)
    telemetry = Signal(object)  # Telemetry

    def __init__(self, bus: SharedBus, parent=None) -> None:
        super().__init__(parent)
        self.bus = bus
        self._stop = False
        self._sm = None
        self._handles: dict[str, object] = {}
        self._failed: set[str] = set()

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        while not self._stop:
            if not self._ensure_connected():
                t = Telemetry(connected=False, message="Getrennt — warte auf MSFS…")
                self.bus.telemetry = t
                self.status.emit(False, t.message)
                self.telemetry.emit(t)
                self._sleep_interruptible(RECONNECT_S)
                continue

            try:
                t = self._read()
                self._detect_touchdown(t)
                self.bus.telemetry = t
                self.status.emit(True, "Verbunden")
                self.telemetry.emit(t)
                self._sleep_interruptible(0.05)
            except Exception as exc:  # noqa: BLE001
                self._disconnect()
                t = Telemetry(connected=False, message=f"Reconnect… ({exc})")
                self.bus.telemetry = t
                self.status.emit(False, t.message)
                self.telemetry.emit(t)
                self._sleep_interruptible(RECONNECT_S)

        self._disconnect()

    def _sleep_interruptible(self, seconds: float) -> None:
        end = time.time() + seconds
        while not self._stop and time.time() < end:
            time.sleep(0.05)

    def _ensure_connected(self) -> bool:
        if self._sm is not None:
            return True
        try:
            from SimConnect import SimConnect  # type: ignore
        except ImportError:
            return False
        try:
            self._sm = SimConnect()
            self._handles.clear()
            self._failed.clear()
            return True
        except Exception:
            self._disconnect()
            return False

    def _disconnect(self) -> None:
        self._handles.clear()
        if self._sm is not None:
            try:
                self._sm.exit()
            except Exception:
                pass
        self._sm = None

    def _get_raw(self, name: str, units: str = "Number") -> float | None:
        """Direktes SimConnect Request — gleicher Weg wie Crew Announcement."""
        if self._sm is None:
            return None
        key = f"{name}|{units}"
        if key in self._failed:
            return None
        handle = self._handles.get(key)
        if handle is None:
            try:
                from SimConnect.RequestList import Request  # type: ignore

                req = Request(
                    (name.encode("utf-8"), units.encode("utf-8")),
                    self._sm,
                    _settable=False,
                    _time=0,
                    _attemps=2,
                )
                if not req._deff_test():
                    self._failed.add(key)
                    return None
                self._handles[key] = req
                handle = req
            except Exception:
                self._failed.add(key)
                return None
        try:
            value = handle.value  # type: ignore[union-attr]
        except OSError:
            return None
        except Exception:
            return None
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _get_a(self, simvar: str, units: str) -> float | None:
        return self._get_raw(simvar, units)

    def _get_l(self, lvar: str) -> float | None:
        key = lvar if lvar.startswith("L:") else f"L:{lvar}"
        return self._get_raw(key, "Number")

    @staticmethod
    def _to_pct(val: float | None) -> float:
        if val is None:
            return 0.0
        v = float(val)
        if 0.0 <= v <= 1.5:
            return v * 100.0
        return v

    def _read_n1(self) -> float:
        # Wie Crew: TURB ENG N1 / N2 (nicht ENG N1 RPM — oft UNRECOGNIZED)
        for name, unit in (
            ("TURB ENG N1:1", "Percent"),
            ("TURB ENG CORRECTED N1:1", "Percent"),
            ("TURB ENG N2:1", "Percent"),
            ("GENERAL ENG PCT MAX RPM:1", "Percent"),
        ):
            raw = self._get_a(name, unit)
            if raw is not None:
                return self._to_pct(raw)
        return 0.0

    def _read_apu(self) -> float:
        # 1) Fenix/FBW LVars via normales SimConnect Request (kein WASM)
        for lv in APU_LVAR_CANDIDATES:
            raw = self._get_l(lv)
            if raw is None:
                continue
            # AVAIL-Lichter sind 0/1
            if "I_OH_ELEC_APU_START" in lv:
                if float(raw) > 0.5:
                    return 100.0
                continue
            pct = self._to_pct(raw)
            if pct >= APU_START_PCT:
                return pct

        # 2) Stock A: Vars
        stock = self._to_pct(self._get_a("APU PCT RPM", "Percent over 100"))
        if stock >= APU_START_PCT:
            return stock

        gen = self._get_a("APU GENERATOR ACTIVE", "Bool")
        if gen is not None and float(gen) > 0.5:
            return 100.0

        starter = self._to_pct(self._get_a("APU PCT STARTER", "Percent over 100"))
        if starter >= APU_START_PCT:
            return min(100.0, starter)

        return stock

    def _read(self) -> Telemetry:
        n1_pct = self._read_n1()
        apu_pct = self._read_apu()

        gs = self._get_a("GROUND VELOCITY", "Knots")
        gs = float(gs or 0.0)

        on_gnd_raw = self._get_a("SIM ON GROUND", "Bool")
        on_gnd = bool(int(on_gnd_raw)) if on_gnd_raw is not None else True

        vs = self._get_a("VERTICAL SPEED", "Feet per minute")
        if vs is None:
            vs = self._get_a("VERTICAL SPEED", "Feet per second")
            vs = float(vs or 0.0) * 60.0
        else:
            vs = float(vs)

        return Telemetry(
            connected=True,
            n1_pct=max(0.0, min(120.0, n1_pct)),
            apu_pct=max(0.0, min(120.0, apu_pct)),
            ground_speed_kts=max(0.0, gs),
            on_ground=on_gnd,
            vertical_speed_fpm=vs,
            message="Verbunden",
        )

    def _detect_touchdown(self, t: Telemetry) -> None:
        prev = self.bus._prev_on_ground
        if prev is False and t.on_ground and t.vertical_speed_fpm < -80:
            strength = min(1.0, abs(t.vertical_speed_fpm) / 600.0)
            self.bus.touchdown_pulse = max(self.bus.touchdown_pulse, 0.55 + 0.45 * strength)
        self.bus._prev_on_ground = t.on_ground
        self.bus._prev_vs = t.vertical_speed_fpm


# =============================================================================
# Audio Thread
# =============================================================================
def _unique_output_slots(bus: SharedBus) -> list[tuple[int, float]]:
    """Gleiche Soundkarte nur 1× öffnen (sonst Windows = Stille/Fehler)."""
    merged: dict[int, float] = {}
    for i in range(NUM_OUTPUTS):
        dev = bus.output_devices[i] if i < len(bus.output_devices) else None
        gain = bus.output_gains[i] if i < len(bus.output_gains) else 1.0
        if dev is None:
            continue
        try:
            did = int(dev)
        except (TypeError, ValueError):
            continue
        merged[did] = max(merged.get(did, 0.0), float(gain))
    return list(merged.items())


def play_beep_on_device(device: int | None, seconds: float = 1.2, hz: float = TEST_BEEP_HZ) -> str:
    """Sofort hörbarer Beep via sd.play — unabhängig vom Engine-Thread."""
    try:
        info = sd.query_devices(device)
        sr = int(info.get("default_samplerate") or SAMPLE_RATE_FALLBACK)
        ch = max(1, min(2, int(info.get("max_output_channels") or 2)))
        n = int(sr * seconds)
        t = np.arange(n, dtype=np.float64) / sr
        # Hüllkurve gegen Knackser
        env = np.ones(n, dtype=np.float64)
        fade = int(sr * 0.02)
        env[:fade] = np.linspace(0, 1, fade)
        env[-fade:] = np.linspace(1, 0, fade)
        mono = (0.55 * np.sin(2 * np.pi * hz * t) * env).astype(np.float32)
        if ch >= 2:
            data = np.column_stack((mono, mono))
        else:
            data = mono
        sd.play(data, samplerate=sr, device=device, blocking=True)
        return f"OK {info.get('name')} @ {sr} Hz / {hz:.0f} Hz"
    except Exception as exc:  # noqa: BLE001
        return f"FEHLER: {exc}"


class AudioWorker(QThread):
    started_ok = Signal(str)
    stopped_ok = Signal()
    error = Signal(str)

    def __init__(self, bus: SharedBus, parent=None) -> None:
        super().__init__(parent)
        self.bus = bus
        self._stop = False
        self._phase_eng = 0.0
        self._phase_apu = 0.0
        self._phase_gnd = 0.0
        self._phase_td = 0.0
        self._noise_lp = 0.0
        self._rng = np.random.default_rng()
        self._sr = SAMPLE_RATE_FALLBACK

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        self._stop = False
        slots = _unique_output_slots(self.bus)
        if not slots:
            self.error.emit("Kein Ausgabegerät gewählt (mindestens Ausgabe 1).")
            self.stopped_ok.emit()
            return

        streams: list[sd.OutputStream] = []
        names: list[str] = []
        gains: list[float] = []
        try:
            for dev, gain in slots:
                info = sd.query_devices(dev)
                sr = int(info.get("default_samplerate") or SAMPLE_RATE_FALLBACK)
                ch = max(1, min(2, int(info.get("max_output_channels") or 2)))
                self._sr = sr
                stream = sd.OutputStream(
                    samplerate=sr,
                    blocksize=BLOCK_SIZE,
                    channels=ch,
                    dtype="float32",
                    device=dev,
                    latency="high",
                )
                stream.start()
                streams.append(stream)
                gains.append(float(gain))
                names.append(f"{info.get('name')} ({sr}Hz)")

            self.bus.audio_running = True
            self.bus.last_audio_error = ""
            self.started_ok.emit(" + ".join(names))

            while not self._stop:
                mono = self._render_block(BLOCK_SIZE)
                master = max(0.0, min(2.5, float(self.bus.master_gain)))
                for stream, gain in zip(streams, gains):
                    ch = int(stream.channels)
                    level = mono * (gain * master)
                    if ch >= 2:
                        block = np.column_stack((level, level)).astype(np.float32, copy=False)
                    else:
                        block = level.astype(np.float32, copy=False)
                    stream.write(block)
        except Exception as exc:  # noqa: BLE001
            self.bus.last_audio_error = str(exc)
            self.error.emit(str(exc))
        finally:
            for stream in streams:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
            self.bus.audio_running = False
            self.stopped_ok.emit()

    def _render_block(self, frames: int) -> np.ndarray:
        t = self.bus.telemetry
        fx = self.bus.effects
        mix = np.zeros(frames, dtype=np.float64)
        demo = bool(self.bus.preview_demo)

        # --- Manueller Testton (klar hörbar) ---
        if self.bus.test_tone_s > 0.0:
            amp = 0.7
            mix += self._tone(frames, TEST_BEEP_HZ, amp, "_phase_td")
            mix += self._tone(frames, TEST_BEEP_HZ * 0.5, amp * 0.35, "_phase_apu")
            self.bus.test_tone_s = max(
                0.0, self.bus.test_tone_s - frames / max(1, self._sr)
            )
            return np.clip(mix, -0.95, 0.95).astype(np.float32)

        # --- Engine ---
        eng_active = fx.eng_on and (
            (t.connected and t.n1_pct > 5.0) or (demo and fx.eng_on)
        )
        if eng_active:
            n1 = t.n1_pct if t.connected and t.n1_pct > 5.0 else 55.0  # Demo
            span = max(1.0, ENG_N1_TO - ENG_N1_IDLE)
            k = (n1 - ENG_N1_IDLE) / span
            k = max(0.0, min(1.0, k))
            freq = ENG_FREQ_IDLE + k * (ENG_FREQ_TO - ENG_FREQ_IDLE)
            amp = fx.eng_gain * (0.45 + 0.55 * k)
            mix += self._tone(frames, freq, amp, "_phase_eng")

        # --- APU ---
        apu_active = fx.apu_on and (
            (t.connected and t.apu_pct >= APU_START_PCT) or demo
        )
        if apu_active:
            apu = t.apu_pct if t.connected and t.apu_pct >= APU_START_PCT else 100.0
            ramp = (apu - APU_START_PCT) / max(1.0, APU_FULL_PCT - APU_START_PCT)
            ramp = max(0.15, min(1.0, ramp))
            freq = APU_FREQ + 1.5 * math.sin(time.time() * 0.7)
            amp = fx.apu_gain * 0.9 * ramp
            mix += self._tone(frames, freq, amp, "_phase_apu")

        # --- Ground Roll ---
        gnd_active = fx.ground_on and (
            (t.connected and t.on_ground and t.ground_speed_kts > 2.0) or demo
        )
        if gnd_active:
            gs = t.ground_speed_kts if t.connected and t.ground_speed_kts > 2 else 18.0
            gs = min(80.0, gs)
            freq = GROUND_FREQ_BASE + gs * 0.15
            amp = fx.ground_gain * min(1.0, gs / 20.0) * 0.8
            mix += self._tone(frames, freq, amp * 0.7, "_phase_gnd")
            noise = self._rng.uniform(-1.0, 1.0, frames)
            alpha = 0.1
            y = np.empty(frames, dtype=np.float64)
            lp = float(self._noise_lp)
            a, b = alpha, 1.0 - alpha
            for i in range(frames):
                lp = b * lp + a * noise[i]
                y[i] = lp
            self._noise_lp = lp
            mix += y * (amp * 0.4)

        # --- Touchdown ---
        if fx.touch_on and self.bus.touchdown_pulse > 0.01:
            pulse = self.bus.touchdown_pulse
            amp = fx.touch_gain * pulse
            mix += self._tone(frames, TOUCHDOWN_FREQ, amp, "_phase_td")
            decay = frames / (self._sr * TOUCHDOWN_DECAY_S)
            self.bus.touchdown_pulse = max(0.0, pulse - decay)

        return np.clip(np.tanh(mix * 1.5), -0.95, 0.95).astype(np.float32)

    def _tone(self, frames: int, freq: float, amp: float, phase_attr: str) -> np.ndarray:
        wave = self._sine(frames, freq, amp, phase_attr)
        if SPEAKER_HARMONIC and amp > 0.01:
            harm_attr = phase_attr + "_h"
            if not hasattr(self, harm_attr):
                setattr(self, harm_attr, 0.0)
            # Oberwellen bis in hörbaren Bereich
            wave = wave + self._sine(frames, freq * 2.0, amp * 0.45, harm_attr)
            wave = wave + self._sine(frames, freq * 4.0, amp * 0.2, phase_attr + "_h4")
        return wave

    def _sine(self, frames: int, freq: float, amp: float, phase_attr: str) -> np.ndarray:
        phase = float(getattr(self, phase_attr, 0.0))
        t = (np.arange(frames) + 0.0) / max(1, self._sr)
        wave = amp * np.sin(2.0 * np.pi * freq * t + phase)
        phase = (phase + 2.0 * np.pi * freq * frames / max(1, self._sr)) % (2.0 * np.pi)
        setattr(self, phase_attr, phase)
        return wave


# =============================================================================
# GUI Helpers
# =============================================================================
def list_output_devices() -> list[tuple[int, str]]:
    devices: list[tuple[int, str]] = []
    try:
        hostapis = sd.query_hostapis()
        all_dev = sd.query_devices()
        for idx, dev in enumerate(all_dev):
            if int(dev.get("max_output_channels", 0)) <= 0:
                continue
            api = ""
            try:
                api = hostapis[int(dev["hostapi"])]["name"]
            except Exception:
                pass
            label = f"[{idx}] {dev['name']}  ({api})"
            devices.append((idx, label))
    except Exception:
        pass
    return devices


class EffectRow(QWidget):
    changed = Signal()

    def __init__(self, title: str, default_pct: int = 50, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self.chk = QCheckBox(title)
        self.chk.setChecked(True)
        self.chk.toggled.connect(self.changed.emit)
        lay.addWidget(self.chk, 2)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(default_pct)
        self.slider.valueChanged.connect(self._on_slide)
        lay.addWidget(self.slider, 5)

        self.pct = QLabel(f"{default_pct}%")
        self.pct.setObjectName("Pct")
        self.pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.pct, 0)

    def _on_slide(self, v: int) -> None:
        self.pct.setText(f"{v}%")
        self.changed.emit()

    def enabled(self) -> bool:
        return self.chk.isChecked()

    def gain(self) -> float:
        return self.slider.value() / 100.0


# =============================================================================
# Main Window
# =============================================================================
class BassShakerWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("MSFS Bass-Shaker Controller")
        self.resize(760, 720)
        self.setMinimumSize(680, 640)

        self.bus = SharedBus()
        self.sim_thread: SimConnectWorker | None = None
        self.audio_thread: AudioWorker | None = None
        self.device_combos: list[QComboBox] = []
        self.device_gain_sliders: list[QSlider] = []
        self.device_gain_labels: list[QLabel] = []

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        main = QVBoxLayout(root)
        main.setContentsMargins(16, 14, 16, 14)
        main.setSpacing(12)

        # Header
        head = QHBoxLayout()
        brand = QLabel("BASS SHAKER")
        brand.setObjectName("Brand")
        head.addWidget(brand)
        sub = QLabel("MSFS 2020 / 2024  ·  SimConnect  ·  Multi-Output")
        sub.setObjectName("Sub")
        head.addWidget(sub, 1)
        self.led = QLabel("Getrennt")
        self.led.setObjectName("LedOff")
        self.led.setAlignment(Qt.AlignCenter)
        head.addWidget(self.led)
        main.addLayout(head)

        # Device card — 3 Ausgabegeräte wie Windows-Mehrfachausgabe
        card_dev = QFrame()
        card_dev.setObjectName("Card")
        dl = QVBoxLayout(card_dev)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(8)
        sec_row = QHBoxLayout()
        sec = QLabel("AUSGABEGERÄTE (bis zu 3 — z. B. Sabrent / Shaker L / R)")
        sec.setObjectName("Section")
        sec_row.addWidget(sec, 1)
        self.btn_refresh_dev = QPushButton("Neu laden")
        self.btn_refresh_dev.setFixedHeight(28)
        self.btn_refresh_dev.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_dev.clicked.connect(self._fill_devices)
        sec_row.addWidget(self.btn_refresh_dev)
        dl.addLayout(sec_row)

        slot_names = ("Ausgabe 1 (Haupt)", "Ausgabe 2", "Ausgabe 3")
        for i, name in enumerate(slot_names):
            row = QHBoxLayout()
            row.setSpacing(8)
            lab = QLabel(name)
            lab.setObjectName("TeleName")
            lab.setMinimumWidth(120)
            row.addWidget(lab)

            combo = QComboBox()
            combo.currentIndexChanged.connect(self._on_device_changed)
            self.device_combos.append(combo)
            row.addWidget(combo, 5)

            gain = QSlider(Qt.Horizontal)
            gain.setRange(0, 100)
            gain.setValue(100)
            gain.setMinimumWidth(90)
            gain.valueChanged.connect(self._on_device_changed)
            self.device_gain_sliders.append(gain)
            row.addWidget(gain, 2)

            gl = QLabel("100%")
            gl.setObjectName("Pct")
            self.device_gain_labels.append(gl)
            row.addWidget(gl)
            dl.addLayout(row)

        hint = QLabel(
            "WICHTIG: Jede Soundkarte nur 1× wählen — 3× dasselbe Gerät = Stille. "
            "Slots 2/3 nur für weitere USB-Karten (z. B. Sabrent)."
        )
        hint.setObjectName("Sub")
        hint.setWordWrap(True)
        dl.addWidget(hint)

        master_row = QHBoxLayout()
        ml = QLabel("MASTER LAUTSTÄRKE")
        ml.setObjectName("TeleName")
        master_row.addWidget(ml)
        self.master_slider = QSlider(Qt.Horizontal)
        self.master_slider.setRange(0, 200)
        self.master_slider.setValue(120)
        self.master_slider.valueChanged.connect(self._on_master_changed)
        master_row.addWidget(self.master_slider, 1)
        self.master_lbl = QLabel("120%")
        self.master_lbl.setObjectName("Pct")
        master_row.addWidget(self.master_lbl)
        dl.addLayout(master_row)

        self.chk_preview = QCheckBox(
            "Preview ohne MSFS (APU/Engine/Roll-Demo hörbar zum Testen)"
        )
        self.chk_preview.toggled.connect(self._on_preview_toggled)
        dl.addWidget(self.chk_preview)

        main.addWidget(card_dev)
        self._fill_devices()

        # Telemetry card
        card_tel = QFrame()
        card_tel.setObjectName("Card")
        tl = QGridLayout(card_tel)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setHorizontalSpacing(18)
        tl.setVerticalSpacing(6)
        sec2 = QLabel("LIVE TELEMETRIE")
        sec2.setObjectName("Section")
        tl.addWidget(sec2, 0, 0, 1, 4)

        self.lbl_n1 = self._tele_cell(tl, 1, 0, "ENGINE N1")
        self.lbl_apu = self._tele_cell(tl, 1, 1, "APU RPM")
        self.lbl_gs = self._tele_cell(tl, 1, 2, "GROUND SPEED")
        self.lbl_og = self._tele_cell(tl, 1, 3, "ON GROUND")
        main.addWidget(card_tel)

        # Effects card
        card_fx = QFrame()
        card_fx.setObjectName("Card")
        fl = QVBoxLayout(card_fx)
        fl.setContentsMargins(12, 10, 12, 10)
        fl.setSpacing(8)
        sec3 = QLabel("EFFEKTE")
        sec3.setObjectName("Section")
        fl.addWidget(sec3)

        self.row_apu = EffectRow("APU Vibration", 55)
        self.row_eng = EffectRow("Engine Vibration (N1)", 70)
        self.row_gnd = EffectRow("Ground Roll / Taxi Bumps", 45)
        self.row_td = EffectRow("Touchdown Impact", 85)
        for row in (self.row_apu, self.row_eng, self.row_gnd, self.row_td):
            row.changed.connect(self._sync_effects)
            fl.addWidget(row)
        main.addWidget(card_fx)

        # Buttons
        btns = QHBoxLayout()
        self.btn_start = QPushButton("Start Engine")
        self.btn_start.setObjectName("StartBtn")
        self.btn_start.clicked.connect(self.start_engine)
        self.btn_stop = QPushButton("Stop Engine")
        self.btn_stop.setObjectName("StopBtn")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_engine)
        self.btn_test = QPushButton("Testton 440Hz")
        self.btn_test.setObjectName("StartBtn")
        self.btn_test.setToolTip("Sofort-Beep auf Ausgabe 1 — muss klar hörbar sein")
        self.btn_test.clicked.connect(self.play_test_tone)
        btns.addWidget(self.btn_start, 1)
        btns.addWidget(self.btn_stop, 1)
        btns.addWidget(self.btn_test, 1)
        main.addLayout(btns)

        self.status_line = QLabel(
            "1) Nur Ausgabe 1 setzen  2) Testton 440Hz  3) Start Engine. "
            "Preview-Haken = Töne ohne Flusi."
        )
        self.status_line.setObjectName("Sub")
        self.status_line.setWordWrap(True)
        main.addWidget(self.status_line)

        self._settings = load_settings()
        self._restore_effects_from_settings()
        self._sync_effects()
        self._start_sim_thread()

    def _tele_cell(self, grid: QGridLayout, row: int, col: int, name: str) -> QLabel:
        box = QVBoxLayout()
        n = QLabel(name)
        n.setObjectName("TeleName")
        v = QLabel("—")
        v.setObjectName("TeleValue")
        box.addWidget(n)
        box.addWidget(v)
        wrap = QWidget()
        wrap.setLayout(box)
        grid.addWidget(wrap, row, col)
        return v

    def _device_stable_name(self, dev_id: int | None) -> str | None:
        if dev_id is None:
            return None
        try:
            return str(sd.query_devices(dev_id)["name"])
        except Exception:
            return None

    def _find_device_id_by_name(self, name: str | None, devices: list[tuple[int, str]]) -> int | None:
        if not name:
            return None
        name_l = name.lower()
        for dev_id, label in devices:
            try:
                real = str(sd.query_devices(dev_id)["name"])
            except Exception:
                real = label
            if real == name or real.lower() == name_l or name_l in label.lower():
                return dev_id
        return None

    def _fill_devices(self) -> None:
        devices = list_output_devices()
        saved = load_settings().get("outputs") or []
        # Live-Auswahl in Combos hat Vorrang vor Datei (bei Neu laden)
        live_names: list[str | None] = []
        for combo in self.device_combos:
            live_names.append(self._device_stable_name(combo.currentData()))

        default_out: int | None = None
        sabrent_id: int | None = None
        try:
            d = sd.default.device
            default_out = d[1] if isinstance(d, (list, tuple)) else d
        except Exception:
            pass
        for dev_id, label in devices:
            if "sabrent" in label.lower():
                sabrent_id = dev_id
                break

        for slot, combo in enumerate(self.device_combos):
            combo.blockSignals(True)
            self.device_gain_sliders[slot].blockSignals(True)
            combo.clear()
            combo.addItem("— nicht verwendet —", None)
            for dev_id, label in devices:
                combo.addItem(label, dev_id)
            if not devices and slot == 0:
                combo.addItem("(keine Ausgabegeräte gefunden)", None)

            want_id: int | None = None
            want_gain = 100
            # 1) aktuelle Combo-Auswahl (Name)
            if slot < len(live_names) and live_names[slot]:
                want_id = self._find_device_id_by_name(live_names[slot], devices)
            # 2) gespeicherte Settings
            if want_id is None and slot < len(saved) and isinstance(saved[slot], dict):
                want_id = self._find_device_id_by_name(saved[slot].get("name"), devices)
                try:
                    want_gain = int(saved[slot].get("gain", 100))
                except Exception:
                    want_gain = 100
            # 3) Default nur Slot 0
            if want_id is None and slot == 0 and not saved:
                want_id = sabrent_id if sabrent_id is not None else default_out

            idx = 0
            if want_id is not None:
                for i in range(combo.count()):
                    if combo.itemData(i) == want_id:
                        idx = i
                        break
            combo.setCurrentIndex(idx)
            self.device_gain_sliders[slot].setValue(max(0, min(100, want_gain)))
            self.device_gain_labels[slot].setText(f"{want_gain}%")
            combo.blockSignals(False)
            self.device_gain_sliders[slot].blockSignals(False)

        self._on_device_changed()

    def _persist_outputs(self) -> None:
        outs = []
        for i, combo in enumerate(self.device_combos):
            outs.append(
                {
                    "name": self._device_stable_name(combo.currentData()),
                    "gain": int(self.device_gain_sliders[i].value()),
                }
            )
        save_settings({"outputs": outs})

    def _restore_effects_from_settings(self) -> None:
        fx = load_settings().get("effects") or {}
        rows = (
            ("apu", self.row_apu),
            ("eng", self.row_eng),
            ("ground", self.row_gnd),
            ("touch", self.row_td),
        )
        for key, row in rows:
            conf = fx.get(key) or {}
            if "on" in conf:
                row.chk.setChecked(bool(conf["on"]))
            if "gain" in conf:
                try:
                    row.slider.setValue(int(conf["gain"]))
                except Exception:
                    pass

    def _persist_effects(self) -> None:
        save_settings(
            {
                "effects": {
                    "apu": {"on": self.row_apu.enabled(), "gain": self.row_apu.slider.value()},
                    "eng": {"on": self.row_eng.enabled(), "gain": self.row_eng.slider.value()},
                    "ground": {
                        "on": self.row_gnd.enabled(),
                        "gain": self.row_gnd.slider.value(),
                    },
                    "touch": {
                        "on": self.row_td.enabled(),
                        "gain": self.row_td.slider.value(),
                    },
                }
            }
        )

    @Slot()
    def _on_device_changed(self) -> None:
        devices: list[int | None] = []
        gains: list[float] = []
        for i, combo in enumerate(self.device_combos):
            devices.append(combo.currentData())
            g = self.device_gain_sliders[i].value()
            gains.append(g / 100.0)
            self.device_gain_labels[i].setText(f"{g}%")
        self.bus.output_devices = devices
        self.bus.output_gains = gains
        self._persist_outputs()

    @Slot()
    def _sync_effects(self) -> None:
        self.bus.effects = EffectSettings(
            apu_on=self.row_apu.enabled(),
            apu_gain=self.row_apu.gain(),
            eng_on=self.row_eng.enabled(),
            eng_gain=self.row_eng.gain(),
            ground_on=self.row_gnd.enabled(),
            ground_gain=self.row_gnd.gain(),
            touch_on=self.row_td.enabled(),
            touch_gain=self.row_td.gain(),
        )
        self._persist_effects()

    def _start_sim_thread(self) -> None:
        self.sim_thread = SimConnectWorker(self.bus)
        self.sim_thread.status.connect(self._on_sim_status)
        self.sim_thread.telemetry.connect(self._on_telemetry)
        self.sim_thread.start()

    @Slot(bool, str)
    def _on_sim_status(self, ok: bool, msg: str) -> None:
        if ok:
            self.led.setText("Verbunden")
            self.led.setObjectName("LedOn")
        else:
            self.led.setText("Getrennt")
            self.led.setObjectName("LedOff")
        # Style neu anwenden für ObjectName-Wechsel
        self.led.style().unpolish(self.led)
        self.led.style().polish(self.led)
        self.status_line.setText(msg)

    @Slot(object)
    def _on_telemetry(self, t: Telemetry) -> None:
        if not t.connected:
            self.lbl_n1.setText("—")
            self.lbl_apu.setText("—")
            self.lbl_gs.setText("—")
            self.lbl_og.setText("—")
            return
        self.lbl_n1.setText(f"{t.n1_pct:5.1f} %")
        self.lbl_apu.setText(f"{t.apu_pct:5.1f} %")
        self.lbl_gs.setText(f"{t.ground_speed_kts:5.1f} kt")
        self.lbl_og.setText("YES" if t.on_ground else "NO")

        # Hinweis, warum ggf. nichts zu hören ist
        if self.bus.audio_running and self.row_apu.enabled():
            if t.apu_pct < APU_START_PCT:
                self.status_line.setText(
                    f"APU nur {t.apu_pct:.0f}% — noch unter {APU_START_PCT:.0f}% "
                    "(Master/Start im Flusi? LED muss Verbunden sein)."
                )
            elif not self.bus.audio_running:
                pass
            else:
                self.status_line.setText(
                    f"APU aktiv {t.apu_pct:.0f}% — Vibration sollte laufen "
                    f"(Gain {self.row_apu.gain()*100:.0f}%)."
                )

    @Slot()
    def _on_master_changed(self, v: int) -> None:
        self.master_lbl.setText(f"{v}%")
        self.bus.master_gain = v / 100.0

    @Slot(bool)
    def _on_preview_toggled(self, on: bool) -> None:
        self.bus.preview_demo = bool(on)
        if on:
            self.status_line.setText(
                "Preview AN — nach Start Engine hörst du Demo-APU/Engine/Roll."
            )

    @Slot()
    def play_test_tone(self) -> None:
        """Sofort-Beep (blockiert kurz) — prüft die Soundkarte zuverlässig."""
        self._on_device_changed()
        slots = _unique_output_slots(self.bus)
        if not slots:
            self.status_line.setText("Bitte mindestens Ausgabe 1 wählen.")
            return
        # Wenn Engine läuft: kurz pausieren, sonst Konflikt
        was_running = self.audio_thread is not None and self.audio_thread.isRunning()
        if was_running:
            self.stop_engine()
            time.sleep(0.15)
        self.status_line.setText("Spiele Testton 440 Hz …")
        QApplication.processEvents()
        msgs = []
        for dev, _g in slots:
            msgs.append(play_beep_on_device(dev, seconds=1.0, hz=TEST_BEEP_HZ))
        self.status_line.setText("Testton: " + " | ".join(msgs))
        if was_running:
            self.start_engine()

    @Slot()
    def start_engine(self) -> None:
        if self.audio_thread is not None and self.audio_thread.isRunning():
            return
        self._sync_effects()
        self._on_device_changed()
        self._on_master_changed(self.master_slider.value())
        self.bus.preview_demo = self.chk_preview.isChecked()
        slots = _unique_output_slots(self.bus)
        if not slots:
            self.status_line.setText("Kein Ausgabegerät — Ausgabe 1 wählen.")
            return
        # Warnung bei doppelter Auswahl in den Combos
        raw = [c.currentData() for c in self.device_combos if c.currentData() is not None]
        if len(raw) != len(set(raw)):
            self.status_line.setText(
                "Hinweis: Gleiches Gerät mehrfach gewählt — nutze nur 1× (Slots bereinigt)."
            )
        self.audio_thread = AudioWorker(self.bus)
        self.audio_thread.started_ok.connect(self._on_audio_started)
        self.audio_thread.stopped_ok.connect(self._on_audio_stopped)
        self.audio_thread.error.connect(self._on_audio_error)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._set_device_ui_enabled(False)
        self.audio_thread.start()

    def _set_device_ui_enabled(self, enabled: bool) -> None:
        # Gerätwahl nur im Stop; Lautstärke bleibt live regelbar
        for combo in self.device_combos:
            combo.setEnabled(enabled)
        self.btn_refresh_dev.setEnabled(enabled)

    @Slot()
    def stop_engine(self) -> None:
        if self.audio_thread is not None:
            self.audio_thread.stop()
            self.audio_thread.wait(3000)
            self.audio_thread = None
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self._set_device_ui_enabled(True)
        self.status_line.setText("Audio gestoppt.")

    @Slot(str)
    def _on_audio_started(self, name: str) -> None:
        self.status_line.setText(f"Audio läuft → {name}")

    @Slot()
    def _on_audio_stopped(self) -> None:
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self._set_device_ui_enabled(True)

    @Slot(str)
    def _on_audio_error(self, err: str) -> None:
        self.status_line.setText(f"Audio-Fehler: {err}")
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self._set_device_ui_enabled(True)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._persist_outputs()
        self._persist_effects()
        self.stop_engine()
        if self.sim_thread is not None:
            self.sim_thread.stop()
            self.sim_thread.wait(2000)
            self.sim_thread = None
        event.accept()


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("MSFS Bass-Shaker")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)

    # Font leicht anheben
    font = QFont("Segoe UI", 10)
    app.setFont(font)

    win = BassShakerWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
