import pytest

from app.services import serial_devices as sd


@pytest.mark.parametrize(
    "exc",
    [
        PermissionError(13, "Zugriff verweigert"),
        OSError(13, "Permission denied"),
        OSError(32, "The process cannot access the file because it is being used by another process"),
        sd.serial.SerialException(  # type: ignore[union-attr]
            "could not open port 'COM41': PermissionError(13, 'Zugriff verweigert', None, 5)"
        ),
    ],
)
def test_serial_access_error_is_busy(exc: BaseException) -> None:
    assert sd._serial_access_error_is_busy(exc) is True


def test_serial_access_error_is_not_busy_for_missing_device() -> None:
    exc = OSError(2, "Das System kann die angegebene Datei nicht finden.")
    assert sd._serial_access_error_is_busy(exc) is False
