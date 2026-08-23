"""LVar-Zugriff für RMP — Backend + WASM-Push-Cache + MobiFlight CalcCode."""
from __future__ import annotations

from app.services.backend_lvar_client import BackendLvarClient
from app.services.sim_backend.wasm_push import emit_lvar_push, lvar_cache_get


class RmpLvarClient:
    def __init__(self, backend) -> None:
        self._backend_raw = backend
        self._backend = BackendLvarClient(backend)

    def _key(self, name: str) -> str:
        return name if name.startswith("L:") else f"L:{name}"

    def _send_calc(self, code: str) -> bool:
        raw = self._backend_raw
        send = getattr(raw, "send_lvar_calc_code", None) or getattr(raw, "send_calc_code", None)
        if send is not None:
            return bool(send(code))
        from app.services.wasm_interface_service import WasmInterfaceService

        return WasmInterfaceService.instance().send_mf_command(f"MF.SimVars.Set.1 {code}")

    def get_fast(self, name: str, max_age: float = 0.04) -> float | None:
        value = self._backend.get_fast(name, max_age=max_age)
        if value is not None:
            return value
        cache_age = 5.0 if max_age <= 0.0 else max(max_age, 0.5)
        cached = lvar_cache_get(name, max_age=cache_age)
        if cached is not None:
            return cached
        return lvar_cache_get(name, max_age=0.0)

    def set(self, name: str, value: float) -> bool:
        key = self._key(name)
        if self._backend.set(name, value):
            emit_lvar_push(key, float(value))
            return True
        if float(value).is_integer():
            literal = str(int(value))
        else:
            literal = format(float(value), ".6g")
        if self._send_calc(f"{literal} (>{key})"):
            emit_lvar_push(key, float(value))
            return True
        return False

    def increment(self, name: str) -> bool:
        key = self._key(name)
        if "E_PED_RMP" in key.upper():
            from app.services.rmp_mf_writer import fenix_rmp_encoder_tick

            return fenix_rmp_encoder_tick(name, 1, sim_backend=self._backend_raw)
        if self._send_calc(f"({key}) ++ (>{key})"):
            return True
        current = int(self.get_fast(name, max_age=0.0) or 0)
        return self.set(name, float(current + 1))

    def decrement(self, name: str) -> bool:
        key = self._key(name)
        if "E_PED_RMP" in key.upper():
            from app.services.rmp_mf_writer import fenix_rmp_encoder_tick

            return fenix_rmp_encoder_tick(name, -1, sim_backend=self._backend_raw)
        if self._send_calc(f"({key}) -- (>{key})"):
            return True
        current = int(self.get_fast(name, max_age=0.0) or 0)
        return self.set(name, float(current - 1))

    def apply_encoder_steps(self, name: str, steps: int, *, increment: bool) -> bool:
        """Mehrere Fenix-Encoder-Ticks — WASM-RPN pro Schritt."""
        count = max(0, int(steps))
        if count <= 0:
            return False
        from app.services.rmp_mf_writer import fenix_rmp_encoder_rpn

        short = name[2:] if name.startswith("L:") else name
        delta = count if increment else -count
        return fenix_rmp_encoder_rpn(short, delta)
