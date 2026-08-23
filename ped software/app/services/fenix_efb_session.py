"""Persistente Fenix EFB GraphQL-Session (Port 8083) — serielle HTTP-Writes."""

from __future__ import annotations

import http.client
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

FENIX_GRAPHQL_HTTP = "http://localhost:8083/graphql"
FENIX_GRAPHQL_WS = "ws://localhost:8083/graphql"
SYSTEM_SWITCHES_PREFIX = "system.switches"

WRITE_MUTATION = """
mutation WriteSwitch($keyName: String!, $value: Int!) {
  dataRef {
    writeInt(name: $keyName, value: $value)
    __typename
  }
}
""".strip()


@dataclass
class _WriteJob:
    key_name: str
    value: int
    done: threading.Event
    success: bool = False


@dataclass(frozen=True)
class _PulseJob:
    """1→0 ohne Pause dazwischen — MCDU-Tasten-Impuls."""
    key_name: str


class FenixEfbSession:
    """Serielle Fenix-Tasten-Schreibqueue (HTTP) — MCDU + FCU getrennte Sessions."""

    _HTTP_TIMEOUT_S = 0.28
    _WRITE_GAP_S = 0.006
    _QUEUE_TIMEOUT_S = 0.15
    _PROBE_INTERVAL_S = 4.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._write_queue: queue.SimpleQueue[_WriteJob] = queue.SimpleQueue()
        self._worker: threading.Thread | None = None
        self._http_ok = False
        self._last_error = ""
        self._last_probe = 0.0

    @property
    def is_connected(self) -> bool:
        return self._http_ok

    @property
    def last_error(self) -> str:
        return self._last_error

    def ensure_running(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop.clear()
            self._worker = threading.Thread(
                target=self._write_worker,
                name="fenix-efb-writes",
                daemon=True,
            )
            self._worker.start()
            if not self._http_ok:
                self._http_ok = self._probe_port()

    def stop(self) -> None:
        self._stop.set()
        worker = self._worker
        if worker is not None:
            worker.join(timeout=3.0)
        self._worker = None
        self._http_ok = False

    def write_switch(self, switch_name: str, value: int, *, timeout: float = 0.45) -> bool:
        """Schreibt z. B. S_CDU1_KEY_CLR oder S_FCU_AP1 (Press=1, Release=0)."""
        self.ensure_running()
        key_name = f"{SYSTEM_SWITCHES_PREFIX}.{switch_name}"
        job = _WriteJob(key_name=key_name, value=int(value), done=threading.Event())
        self._write_queue.put(job)

        if not job.done.wait(timeout=timeout):
            self._last_error = "Fenix EFB Write-Timeout — MSFS/Fenix lädt?"
            return value == 0

        if job.success:
            self._http_ok = True
            self._last_error = ""
            return True

        if value == 0:
            return True
        return False

    def write_switch_async(self, switch_name: str, value: int) -> None:
        """MCDU-Tasten — sofort enqueuen, Worker nicht blockieren."""
        self.ensure_running()
        key_name = f"{SYSTEM_SWITCHES_PREFIX}.{switch_name}"
        job = _WriteJob(key_name=key_name, value=int(value), done=threading.Event())
        self._write_queue.put(job)

    def pulse_switch_async(self, switch_name: str) -> None:
        """Fenix CDU-Impuls 1→0 in einem Worker-Durchlauf (minimal Latenz)."""
        self.ensure_running()
        key_name = f"{SYSTEM_SWITCHES_PREFIX}.{switch_name}"
        self._write_queue.put(_PulseJob(key_name=key_name))

    def _write_worker(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            if now - self._last_probe >= self._PROBE_INTERVAL_S:
                self._last_probe = now
                if self._probe_port():
                    self._http_ok = True

            try:
                job = self._write_queue.get(timeout=self._QUEUE_TIMEOUT_S)
            except queue.Empty:
                continue

            if isinstance(job, _PulseJob):
                ok_press = self._write_switch_http(job.key_name, 1)
                hold_s = getattr(self, "_PULSE_HOLD_S", 0.012)
                if hold_s > 0:
                    time.sleep(hold_s)
                ok_release = self._write_switch_http(job.key_name, 0)
                if ok_press or ok_release:
                    self._http_ok = True
                    self._last_error = ""
            else:
                job.success = self._write_switch_http(job.key_name, job.value)
                if job.success:
                    self._http_ok = True
                    self._last_error = ""
                job.done.set()
            if self._WRITE_GAP_S > 0 and not isinstance(job, _PulseJob):
                time.sleep(self._WRITE_GAP_S)

    def _probe_port(self) -> bool:
        request = urllib.request.Request(
            FENIX_GRAPHQL_HTTP,
            data=b'{"query":"{__typename}"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=0.25) as response:
                response.read(64)
            return True
        except urllib.error.HTTPError:
            return True
        except (urllib.error.URLError, TimeoutError, OSError):
            self._http_ok = False
            if not self._last_error:
                self._last_error = "Fenix EFB nicht erreichbar — Fenix A320 in MSFS laden"
            return False

    def _write_switch_http(self, key_name: str, value: int) -> bool:
        body = json.dumps(
            {
                "query": WRITE_MUTATION,
                "variables": {"keyName": key_name, "value": int(value)},
                "operationName": "WriteSwitch",
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            FENIX_GRAPHQL_HTTP,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._HTTP_TIMEOUT_S) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            self._http_ok = False
            return False

        if payload.get("errors"):
            self._last_error = str(payload["errors"])
            return False

        write_result = (payload.get("data") or {}).get("dataRef", {}).get("writeInt")
        if write_result is None:
            return False
        if not write_result:
            self._last_error = f"Fenix lehnte Taste ab: {key_name}"
        return bool(write_result)


class McduEfbSession(FenixEfbSession):
    """Eigene schnelle Write-Queue — MCDU-Tasten ohne FCU/Serial-Latenz."""

    _HTTP_TIMEOUT_S = 0.18
    _WRITE_GAP_S = 0.0
    _QUEUE_TIMEOUT_S = 0.01
    _PULSE_HOLD_S = 0.006

    def __init__(self) -> None:
        super().__init__()
        self._http_conn: http.client.HTTPConnection | None = None

    def stop(self) -> None:
        super().stop()
        self._close_http_conn()

    def _close_http_conn(self) -> None:
        conn = self._http_conn
        self._http_conn = None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def _get_http_conn(self) -> http.client.HTTPConnection:
        if self._http_conn is None:
            self._http_conn = http.client.HTTPConnection(
                "localhost",
                8083,
                timeout=self._HTTP_TIMEOUT_S,
            )
        return self._http_conn

    def _write_worker(self) -> None:
        try:
            super()._write_worker()
        finally:
            self._close_http_conn()

    def _write_switch_http(self, key_name: str, value: int) -> bool:
        body = json.dumps(
            {
                "query": WRITE_MUTATION,
                "variables": {"keyName": key_name, "value": int(value)},
                "operationName": "WriteSwitch",
            }
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Connection": "keep-alive",
        }
        try:
            conn = self._get_http_conn()
            conn.request("POST", "/graphql", body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read().decode("utf-8", errors="replace")
            if response.status >= 500:
                self._close_http_conn()
                self._http_ok = False
                return False
            payload = json.loads(raw)
        except (
            OSError,
            TimeoutError,
            json.JSONDecodeError,
            http.client.HTTPException,
        ):
            self._close_http_conn()
            self._http_ok = False
            return False

        if payload.get("errors"):
            self._last_error = str(payload["errors"])
            return False

        write_result = (payload.get("data") or {}).get("dataRef", {}).get("writeInt")
        if write_result is None:
            return False
        if not write_result:
            self._last_error = f"Fenix lehnte Taste ab: {key_name}"
        return bool(write_result)

_session: FenixEfbSession | None = None
_mcdu_session: FenixEfbSession | None = None
_session_lock = threading.Lock()


def get_fenix_efb_session() -> FenixEfbSession:
    global _session
    with _session_lock:
        if _session is None:
            _session = FenixEfbSession()
        return _session


def get_mcdu_efb_session() -> FenixEfbSession:
    """Eigene Write-Queue — FCU/Serial blockieren MCDU-Tasten nicht."""
    global _mcdu_session
    with _session_lock:
        if _mcdu_session is None:
            _mcdu_session = McduEfbSession()
        return _mcdu_session
