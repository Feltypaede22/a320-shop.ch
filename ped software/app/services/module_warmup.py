"""Import-Warmup gegen den "shiboken feature_imported" Access-Violation-Crash.

HINTERGRUND: main.py startet nach dem Anzeigen des Fensters mehrere
Hintergrund-Threads (Fenix-Bridge, WASM-Client, MCDU/EFB-Sessions, …). Viele
Module in app/services/*.py und die eigenständige wasm_interface.py werden
dort NICHT am Dateianfang importiert, sondern erst "lazy" beim ersten
tatsächlichen Gebrauch (mitten in einer Methode) -- das spart Startzeit,
solange die jeweilige Funktion nie gebraucht wird.

PROBLEM: Wenn ein Hintergrund-Thread ein Modul zum ALLERERSTEN Mal importiert,
während der Haupt-Thread gleichzeitig noch Qt/PySide6-Klassen baut (z.B. beim
Aufbau des MainWindow), kann PySide6s Signature-/Feature-Import-Hook
(shibokensupport/signature/loader.py, "feature_imported") von zwei Threads
gleichzeitig ausgelöst werden. Dieser Hook ist NICHT threadsicher -- die
Folge ist ein "Windows fatal exception: access violation", der den gesamten
Prozess ohne jede Python-Fehlermeldung sofort beendet (beobachtet in
crash_last.log als lautloses Schließen der App genau in der Phase, in der
Bridge/WASM zum ersten Mal aktiv wurden).

FIX: Alle potenziell später aus Hintergrund-Threads lazy importierten Module
werden hier EINMALIG ganz am Anfang von main() auf dem Haupt-Thread
importiert (Python cached bereits importierte Module in sys.modules -- jeder
spätere "from X import Y" in einem Hintergrund-Thread ist dann nur noch ein
schneller Cache-Zugriff, ohne den Feature-Import-Hook erneut anzustoßen).
"""
from __future__ import annotations
import builtins, importlib, logging, pkgutil, threading; _log = logging.getLogger(__name__); _import_lock_installed = False; _feature_import_lock_installed = False; _shared_import_lock = threading.RLock()
def install_global_import_lock() -> "\"'None'\"":
    global _import_lock_installed
    if _import_lock_installed:
        return None
    _import_lock_installed = True; lock = _shared_import_lock; original_import = builtins.__import__
    def _serialized_import(*args, **kwargs):
        with lock:
            return original_import(*args, **kwargs)
    
    builtins.__import__ = _serialized_import

def install_shiboken_feature_import_lock() -> "\"'None'\"":
    global _feature_import_lock_installed
    if _feature_import_lock_installed:
        return None
    try:
        import PySide6.QtCore as PySide6
        modules = []
        for name in ("shibokensupport.feature", "shibokensupport.signature.loader"):
            modules.append(importlib.import_module(name))
        if not modules:
            return None
        lock = _shared_import_lock
        def _wrap(original, label: "\"'str'\""):
            if getattr(original, "_module_warmup_locked", False):
                return original
            def _locked(*args, **kwargs):
                with lock:
                    return original(*args, **kwargs)
            
            _locked._module_warmup_locked = True; _locked.__name__ = getattr(original, "__name__", label)
            return _locked
        for attr_name in ("feature_import", "feature_imported"):
            original = None
            for mod in modules:
                candidate = getattr(mod, attr_name, None)
                if candidate is None:
                    continue
                elif original is not None:
                    continue
                original = candidate
            if original is None:
                continue
            wrapped = _wrap(original, attr_name)
            for mod in modules:
                if not hasattr(mod, attr_name):
                    continue
                setattr(mod, attr_name, wrapped)
        _feature_import_lock_installed = True
    except Exception as exc:
        _log.debug("module_warmup: PySide6.QtCore-Import fuer Feature-Lock fehlgeschlagen: %s", exc)

def warm_up_background_import_modules() -> "\"'None'\"":
    try:
        import app.services as _services_pkg
        module_names = sorted((m.name for m in pkgutil.walk_packages(_services_pkg.__path__, prefix="app.services.")))
        module_names.append("wasm_interface")
        for name in module_names:
            importlib.import_module(name)
        from app.services.wasm_interface_service import WasmInterfaceService
        WasmInterfaceService.instance()._ensure_signals()
    except Exception as exc:
        _log.debug("module_warmup: app.services-Scan fehlgeschlagen: %s", exc)
        module_names = []
