"""
MSFS Passagier-/Wing-Sicht: Pop-out-Fenster finden, auf 2. Display legen, borderless.

Kein OBS — nur Win32 (ctypes). Nur Windows / Flusi-PC sinnvoll.
Unter Linux/Pi: Import ok, setup_passenger_window liefert Stub-Ergebnis.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger(__name__)

PROCESS_MSFS = (
    "FlightSimulator.exe",
    "FlightSimulator2024.exe",
)

# Default-Titel-Hints (Pop-out / Custom Camera)
DEFAULT_TITLE_HINTS = (
    "microsoft flight simulator",
    "window 2",
    "custom camera",
    "showcase",
    "drone",
)

# Win32 nur unter Windows — Import darf auf Linux/Pi nicht crashen
WNDENUMPROC = None
_user32 = None
_kernel32 = None
ctypes = None  # type: ignore[assignment]
wintypes = None  # type: ignore[assignment]
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
HWND_TOP = 0


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    pid: int
    rect: tuple[int, int, int, int]  # l, t, r, b

    @property
    def width(self) -> int:
        return max(0, self.rect[2] - self.rect[0])

    @property
    def height(self) -> int:
        return max(0, self.rect[3] - self.rect[1])

    @property
    def area(self) -> int:
        return self.width * self.height


def _pid_exe_name(pid: int) -> str:
    if _kernel32 is None or ctypes is None or wintypes is None:
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        QueryFullProcessImageNameW = ctypes.windll.kernel32.QueryFullProcessImageNameW
        if QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            path = buf.value.replace("/", "\\")
            return path.rsplit("\\", 1)[-1]
    except Exception:  # noqa: BLE001
        return ""
    finally:
        _kernel32.CloseHandle(h)
    return ""


def list_msfs_windows(
    title_hints: tuple[str, ...] = DEFAULT_TITLE_HINTS,
    min_width: int = 320,
    min_height: int = 240,
) -> list[WindowInfo]:
    """Alle sichtbaren Top-Level-Fenster der MSFS-Prozesse."""
    if sys.platform != "win32" or _user32 is None or WNDENUMPROC is None:
        return []
    if ctypes is None or wintypes is None:
        return []

    found: list[WindowInfo] = []
    # Wichtig: Default-Args — ctypes-Callbacks sehen oft keine Modul-Globals
    process_names = PROCESS_MSFS
    user32 = _user32
    min_w = int(min_width)
    min_h = int(min_height)

    @WNDENUMPROC
    def _enum(
        hwnd,
        _lparam,
        _found=found,
        _procs=process_names,
        _u32=user32,
        _min_w=min_w,
        _min_h=min_h,
    ):  # noqa: ANN001
        if not _u32.IsWindowVisible(hwnd):
            return True
        length = _u32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        _u32.GetWindowTextW(hwnd, buf, length + 1)
        title = (buf.value or "").strip()
        if not title:
            return True
        pid = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = _pid_exe_name(int(pid.value))
        if exe not in _procs:
            return True
        rect = wintypes.RECT()
        if not _u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        info = WindowInfo(
            hwnd=int(hwnd),
            title=title,
            pid=int(pid.value),
            rect=(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
        )
        if info.width < _min_w or info.height < _min_h:
            return True
        _found.append(info)
        return True

    user32.EnumWindows(_enum, 0)
    found.sort(key=lambda w: w.area, reverse=True)
    return found


def pick_secondary_window(
    windows: list[WindowInfo],
    *,
    prefer_hints: tuple[str, ...] = ("window 2", "custom camera", "showcase"),
) -> Optional[WindowInfo]:
    """Hauptfenster = größte Fläche; Secondary = nächstes / Hint-Match."""
    if not windows:
        return None
    if len(windows) == 1:
        # Nur ein Fenster — trotzdem positionieren (User hat Pop-out ggf. noch nicht)
        return None
    main = windows[0]
    rest = windows[1:]
    for hint in prefer_hints:
        for w in rest:
            if hint in w.title.lower():
                return w
    # Nächstgrößtes Fenster (typisch Pop-out)
    return rest[0] if rest else None


def _get_set_window_long():
    """64-bit: LongPtr; 32-bit: Long."""
    assert _user32 is not None and ctypes is not None
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        return _user32.GetWindowLongPtrW, _user32.SetWindowLongPtrW
    return _user32.GetWindowLongW, _user32.SetWindowLongW


def make_borderless(hwnd: int) -> None:
    if _user32 is None:
        return
    get_long, set_long = _get_set_window_long()
    style = get_long(hwnd, GWL_STYLE)
    style &= ~(WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)
    style |= WS_POPUP | WS_VISIBLE
    set_long(hwnd, GWL_STYLE, style)


def move_resize(hwnd: int, x: int, y: int, width: int, height: int) -> None:
    if _user32 is None:
        return
    _user32.SetWindowPos(
        hwnd,
        HWND_TOP,
        int(x),
        int(y),
        int(width),
        int(height),
        SWP_FRAMECHANGED | SWP_SHOWWINDOW,
    )


@dataclass
class SetupResult:
    ok: bool
    message: str
    hwnd: Optional[int] = None
    title: str = ""


def setup_passenger_window(
    *,
    target_x: int = 1920,
    target_y: int = 0,
    width: int = 1920,
    height: int = 1080,
    borderless: bool = True,
    title_hints: tuple[str, ...] = DEFAULT_TITLE_HINTS,
) -> SetupResult:
    """
    Sucht MSFS-Pop-out, verschiebt auf Ziel-Display, optional rahmenlos.
    """
    if sys.platform != "win32":
        return SetupResult(False, "Nur unter Windows verfügbar")

    windows = list_msfs_windows(title_hints=title_hints)
    if not windows:
        return SetupResult(False, "SUCHE… (MSFS-Fenster nicht gefunden)")

    secondary = pick_secondary_window(windows)
    if secondary is None:
        return SetupResult(
            False,
            f"SUCHE… (nur 1 MSFS-Fenster: „{windows[0].title[:40]}“ — Pop-out öffnen)",
            hwnd=windows[0].hwnd,
            title=windows[0].title,
        )

    try:
        if borderless:
            make_borderless(secondary.hwnd)
        move_resize(secondary.hwnd, target_x, target_y, width, height)
        if borderless:
            # Style nach Move nochmal anwenden (manche Builds brauchen 2×)
            make_borderless(secondary.hwnd)
            move_resize(secondary.hwnd, target_x, target_y, width, height)
    except Exception as exc:  # noqa: BLE001
        logger.exception("setup_passenger_window")
        return SetupResult(False, f"Fehler: {exc}", hwnd=secondary.hwnd, title=secondary.title)

    msg = (
        f"GELOCKT @ {target_x},{target_y} {width}×{height} — "
        f"„{secondary.title[:48]}“"
    )
    print(f"[PASSENGER VIEW] {msg}", flush=True)
    return SetupResult(True, msg, hwnd=secondary.hwnd, title=secondary.title)


class PassengerWindowController:
    """Retry-Timer + manueller Reset (Qt-frei, Callbacks)."""

    def __init__(
        self,
        *,
        target_x: int,
        target_y: int,
        width: int,
        height: int,
        borderless: bool = True,
        retry_ms: int = 2000,
        max_attempts: int = 60,
        on_status: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        self.target_x = target_x
        self.target_y = target_y
        self.width = width
        self.height = height
        self.borderless = borderless
        self.retry_ms = retry_ms
        self.max_attempts = max_attempts
        self.on_status = on_status
        self._attempts = 0
        self._ok = False
        self._timer = None  # QTimer gesetzt von außen

    @property
    def ok(self) -> bool:
        return self._ok

    def try_once(self) -> SetupResult:
        self._attempts += 1
        result = setup_passenger_window(
            target_x=self.target_x,
            target_y=self.target_y,
            width=self.width,
            height=self.height,
            borderless=self.borderless,
        )
        self._ok = result.ok
        if self.on_status:
            self.on_status(result.message, result.ok)
        return result

    def reset_and_retry(self) -> SetupResult:
        self._attempts = 0
        self._ok = False
        return self.try_once()
