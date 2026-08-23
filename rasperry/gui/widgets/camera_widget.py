"""RTSP-Kameravorschau (OpenCV) mit Offline-Fallback."""

from __future__ import annotations

import logging
import time
from typing import Optional

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

logger = logging.getLogger(__name__)


class CameraCaptureWorker(QObject):
    """Liest Frames im Hintergrund; nie GUI-blockierend."""

    frame_ready = Signal(object)  # QImage
    status_changed = Signal(bool, str)  # online, message

    def __init__(self, rtsp_url: str, fps: float = 8.0) -> None:
        super().__init__()
        self.rtsp_url = rtsp_url
        self.fps = max(1.0, fps)
        self._active = False
        self._cap = None

    @Slot()
    def start_stream(self) -> None:
        self._active = True
        self._loop()

    @Slot()
    def stop_stream(self) -> None:
        self._active = False
        self._release()

    def _release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:  # noqa: BLE001
                pass
            self._cap = None

    def _open(self) -> bool:
        try:
            import cv2
        except ImportError:
            self.status_changed.emit(False, "CAM OFFLINE (opencv fehlt)")
            return False

        self._release()
        try:
            # FFMPEG-Backend für RTSP
            self._cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
            self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if not self._cap.isOpened():
                self._release()
                self.status_changed.emit(False, "CAM OFFLINE")
                return False
            self.status_changed.emit(True, "CAM LIVE")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("Kamera Open-Fehler: %s", exc)
            self._release()
            self.status_changed.emit(False, "CAM OFFLINE")
            return False

    def _loop(self) -> None:
        try:
            import cv2
        except ImportError:
            self.status_changed.emit(False, "CAM OFFLINE (opencv fehlt)")
            return

        interval = 1.0 / self.fps
        fail_streak = 0

        while self._active:
            if self._cap is None or not self._cap.isOpened():
                if not self._open():
                    fail_streak += 1
                    time.sleep(min(5.0, 1.0 + fail_streak * 0.5))
                    continue
                fail_streak = 0

            ok, frame = self._cap.read()
            if not ok or frame is None:
                fail_streak += 1
                self.status_changed.emit(False, "CAM OFFLINE")
                self._release()
                time.sleep(1.0)
                continue

            fail_streak = 0
            try:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                image = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
                self.frame_ready.emit(image)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Frame-Konvertierung: %s", exc)

            time.sleep(interval)

        self._release()
        self.status_changed.emit(False, "CAM OFFLINE")


class CameraPreviewWidget(QWidget):
    """Kompaktes Live-Fenster mit CAM-OFFLINE-Fallback."""

    def __init__(
        self,
        rtsp_url: str,
        parent: Optional[QWidget] = None,
        preview_height: int = 140,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CameraPreview")
        self.setMinimumHeight(max(120, preview_height // 2))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.view = QLabel("CAM OFFLINE")
        self.view.setObjectName("CameraView")
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumHeight(preview_height)
        layout.addWidget(self.view)

        self._thread: Optional[QThread] = None
        self._worker: Optional[CameraCaptureWorker] = None
        self._rtsp_url = rtsp_url
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        url = (self._rtsp_url or "").strip()
        if not url or "XX" in url or "PASSWORT" in url:
            self.show_offline("CAM OFFLINE")
            return
        self._running = True
        self._thread = QThread(self)
        self._worker = CameraCaptureWorker(url)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.start_stream)
        self._worker.frame_ready.connect(self._on_frame)
        self._worker.status_changed.connect(self._on_status)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        worker = self._worker
        thread = self._thread
        self._worker = None
        self._thread = None
        if worker is not None:
            try:
                from PySide6.QtCore import QMetaObject

                QMetaObject.invokeMethod(
                    worker, "stop_stream", Qt.ConnectionType.QueuedConnection
                )
            except Exception:  # noqa: BLE001
                try:
                    worker.stop_stream()
                except Exception:  # noqa: BLE001
                    pass
        if thread is not None:
            thread.quit()
            if not thread.wait(3000):
                thread.terminate()
                thread.wait(1000)
        self.show_offline("CAM OFFLINE")

    @Slot(object)
    def _on_frame(self, image: object) -> None:
        if not isinstance(image, QImage) or image.isNull():
            return
        pix = QPixmap.fromImage(image)
        scaled = pix.scaled(
            self.view.size(),
            Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        self.view.setPixmap(scaled)
        self.view.setObjectName("CameraViewLive")
        self.view.style().unpolish(self.view)
        self.view.style().polish(self.view)

    @Slot(bool, str)
    def _on_status(self, online: bool, message: str) -> None:
        if not online:
            self.show_offline(message)

    def show_offline(self, message: str = "CAM OFFLINE") -> None:
        self.view.clear()
        self.view.setText(message)
        self.view.setObjectName("CameraView")
        self.view.style().unpolish(self.view)
        self.view.style().polish(self.view)
