"""Renew and release the control lease for one managed execution."""
from __future__ import annotations

import threading
from typing import Callable, Mapping, Optional, Protocol, TypeVar

from .. import _records
from .._client import DevClient, DevClientError, _WaitDeadlineExpired
from lite3.protocol.wire import ControlStatus

_Response = TypeVar('_Response')


def bounded_request(client: DevClient, path: str, validate: Callable[[object], _Response],
                    body: Optional[Mapping[str, object]] = None, *, timeout: float,
                    deadline: Optional[float] = None,
                    retry_budget: Optional[Callable[[], float]] = None) -> _Response:
    """Bound the entire HTTP read, including a response delivered in small chunks."""
    try:
        return client._request(path, validate, body, timeout=timeout, deadline=deadline,
                               bounded=True, retry_budget=retry_budget)
    except _WaitDeadlineExpired as error:
        raise DevClientError('Control request timed out: ' + path, code='transport_error') from error


class _LeaseLifetime(Protocol):
    cancelled: threading.Event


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
            if self._execution.cancelled.is_set():
                return
            try:
                bounded_request(self._client, 'control/heartbeat', _records.control_status,
                                {'lease': self.token}, timeout=self._request_timeout)
            except DevClientError as error:
                with self._error_lock:
                    self._error = error
                return

    def _release_on_interrupt(self) -> None:
        while not self._stop.is_set():
            error = self.error
            if (self._execution.cancelled.is_set()
                    or (self._release_on_failure and error is not None and error.status != 409)):
                if not self._stop.is_set():
                    try:
                        status = bounded_request(self._client, 'control/release', _records.control_status,
                                                 {'lease': self.token}, timeout=self._request_timeout)
                        with self._interrupt_lock:
                            self._interrupt_status = status
                    except DevClientError as error:
                        with self._interrupt_lock:
                            self._interrupt_error = error
                return
            self._stop.wait(.01)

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
