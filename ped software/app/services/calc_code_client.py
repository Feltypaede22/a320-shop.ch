"""MSFS Calculator Code Execution via SimConnect_ExecuteCalculatorCode (falls vorhanden)."""



from __future__ import annotations



import ctypes

import logging



log = logging.getLogger(__name__)





class CalcCodeClient:

    """Führt MSFS-Calculator-Code über SimConnect_ExecuteCalculatorCode aus."""



    def __init__(self, simconnect) -> None:

        self._sm = simconnect

        self._fn = None

        self._available = self._bind()



    @property

    def is_available(self) -> bool:

        return self._fn is not None



    def _bind(self):

        dll = getattr(self._sm, "dll", None)

        if dll is None:

            return None

        try:

            fn = dll.SimConnect.SimConnect_ExecuteCalculatorCode

        except AttributeError:

            return None

        c_int = ctypes.c_int32

        c_vp = ctypes.c_void_p

        fn.restype = c_int

        fn.argtypes = [c_vp, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]

        return fn



    def execute(self, code: str) -> bool:

        if self._fn is None:

            return False

        handle = getattr(self._sm, "hSimConnect", None)

        if handle is None:

            return False

        try:

            result = self._fn(handle, code.encode("utf-8"), None, None, None)

            return result == 0

        except Exception as exc:

            log.debug("ExecuteCalculatorCode Fehler: %s", exc)

            return False



    def send_hevent(self, name: str) -> bool:

        event = name if name.startswith("H:") else f"H:{name}"

        return self.execute(f"(>{event})")



    def set_lvar(self, name: str, value: float) -> bool:

        lvar = name if name.startswith("L:") else f"L:{name}"

        if value == int(value):

            return self.execute(f"{int(value)} (>{lvar})")

        return self.execute(f"{value} (>{lvar})")


