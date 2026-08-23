"""Safe slot wrapper to catch exceptions in Qt slots."""

import logging
import traceback
from typing import Any, Callable

from app.services.app_runtime import debug_event


def safe_slot(func: Callable) -> Callable:
    """Decorator to catch exceptions in Qt slots.
    
    Usage:
        @safe_slot
        def on_something_changed(value):
            # This function will not crash the app if an exception occurs
            ...
    """
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            # Log the exception
            logger = logging.getLogger(__name__)
            logger.exception("Exception in Qt slot %s", func.__name__)
            
            # Send debug event
            debug_event(
                "qt.slot_exception",
                slot_name=func.__name__,
                module=func.__module__,
                message=str(exc),
                traceback=traceback.format_exc(),
            )
            
            # Don't re-raise the exception
            return None
    
    # Preserve the original function name and docstring
    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    
    return wrapper


def safe_connect(signal, slot: Callable) -> None:
    """Connect a signal to a slot with exception handling.
    
    Usage:
        safe_connect(button.clicked, on_button_clicked)
    """
    safe_slot_func = safe_slot(slot)
    signal.connect(safe_slot_func)