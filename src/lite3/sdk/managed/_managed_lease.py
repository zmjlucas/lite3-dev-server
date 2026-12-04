"""Renew and release the control lease for one managed execution."""
from __future__ import annotations

import threading
from typing import Callable, Optional, Protocol

from .. import _records
from .._client import DevClient, DevClientError
from lite3.protocol.wire import ControlStatus

class _LeaseLifetime(Protocol):
    deadline: float
    cancelled: threading.Event
    monotonic: Callable[[], float]


class _Lease:
    """One immutable capability; worker lifetime ends before cleanup or reacquisition."""

    def __init__(self, client: DevClient, token: str, execution: _LeaseLifetime,
                 interval: float, request_timeout: float, interrupt_release: bool = False,
                 release_on_failure: bool = True) -> None:
        self.token = token
        self.sequence = 0
        self._client = client
        self._execution = execution
        self._interval = interval
        self._request_timeout = request_timeout
        self._release_on_failure = release_on_failure
        self._stop = threading.Event()
        self._error_lock = threading.Lock()
        self._error: Optional[DevClientError] = None
        self._interrupt_lock = threading.Lock()
        self._interrupt_status: Optional[ControlStatus] = None
        self._interrupt_error: Optional[DevClientError] = None
        self._thread = threading.Thread(target=self._renew, name='lite3-managed-renewal', daemon=True)
        self._interrupt_thread: Optional[threading.Thread] = None
        if interrupt_release:
            self._interrupt_thread = threading.Thread(target=self._release_on_interrupt,
                                                      name='lite3-managed-interrupt', daemon=True)

    def start(self) -> None:
        self._thread.start()
        if self._interrupt_thread is not None:
            self._interrupt_thread.start()

    @property
    def error(self) -> Optional[DevClientError]:
        with self._error_lock:
            return self._error

    @property
    def interrupt_status(self) -> Optional[ControlStatus]:
        with self._interrupt_lock:
            return self._interrupt_status

    @property
    def interrupt_error(self) -> Optional[DevClientError]:
        with self._interrupt_lock:
            return self._interrupt_error

    def _renew(self) -> None:
        while not self._stop.wait(self._interval):
            remaining = self._execution.deadline - self._execution.monotonic()
            if remaining <= 0 or self._execution.cancelled.is_set():
                return
            try:
                self._client._request('control/heartbeat', _records.control_status,
                                      {'lease': self.token}, timeout=min(self._request_timeout, remaining))
            except DevClientError as error:
                with self._error_lock:
                    self._error = error
                return

    def _release_on_interrupt(self) -> None:
        while not self._stop.is_set():
            remaining = self._execution.deadline - self._execution.monotonic()
            if (remaining <= 0 or self._execution.cancelled.is_set()
                    or (self._release_on_failure and self.error is not None)):
                if not self._stop.is_set():
                    try:
                        status = self._client._request('control/release', _records.control_status,
                                                       {'lease': self.token}, timeout=self._request_timeout)
                        with self._interrupt_lock:
                            self._interrupt_status = status
                    except DevClientError as error:
                        with self._interrupt_lock:
                            self._interrupt_error = error
                return
            self._execution.cancelled.wait(min(.01, remaining))

    def request_stop(self) -> None:
        self._stop.set()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread.ident is not None:
            self._thread.join(timeout)
        if (self._interrupt_thread is not None and self._interrupt_thread.ident is not None
                and (timeout is None or not self._thread.is_alive())):
            self._interrupt_thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive() or (self._interrupt_thread is not None and self._interrupt_thread.is_alive())

    def join_interrupt(self) -> None:
        if self._interrupt_thread is not None and self._interrupt_thread.ident is not None:
            self._interrupt_thread.join()
