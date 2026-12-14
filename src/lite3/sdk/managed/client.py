"""Synchronous managed SDK client."""
from inspect import isawaitable, iscoroutine
from types import TracebackType
from typing import Callable, Optional, Sequence, Type

from .. import api
from . import _managed
from .._conversion import _call
from ._sync_public_observations import _SyncObservations
from ._startup import _print_default_notice, default_sync_startup_hook
from .._public_types import (ActionResult, CameraFrame, LeasePolicy, ManagedAction, SequenceAction,
                             SequenceResult, _wire_action)
from .._records import from_wire


class ManagedClient(_SyncObservations):
    """Synchronous actions, scoped lease cleanup, and configurable control-read retries."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: Optional[float] = None, heartbeat_interval: float = .4, lease_policy: LeasePolicy = 'fail',
                 preparation_timeout: float = 30., cleanup_timeout: float = 30.,
                 read_retries: int = 1,
                 startup_hook: Optional[Callable[['ManagedClient'], object]] = default_sync_startup_hook) -> None:
        self._managed = _managed.ManagedClient(url, owner=owner, request_timeout=request_timeout,
                                               poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                               lease_policy=lease_policy, preparation_timeout=preparation_timeout,
                                               cleanup_timeout=cleanup_timeout, read_retries=read_retries)
        self._observer = self._managed
        self._startup_hook = startup_hook

    def run(self, action: ManagedAction) -> ActionResult:
        """Run one action with the current strict setting and retain its evidence."""
        return _call(lambda: self._managed.run(_wire_action(action)))

    def run_sequence(self, actions: Sequence[SequenceAction]) -> SequenceResult:
        """Capture the strict setting once. Inspect trace for the outcome of each step.

        A finished sequence can contain failed checks in relaxed mode.
        An empty trace slot indicates that the step has no result.
        """
        steps = tuple(_wire_action(action) for action in actions)
        return _call(lambda: self._managed.run_sequence(steps))

    def get_camera_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                         timeout: float = 10.0) -> CameraFrame:
        return _call(lambda: self._managed.get_camera_frame(kind, source_id=source_id, timeout=timeout))

    def camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(self._managed.camera_sources))

    def cancel(self) -> None:
        self._managed.cancel()

    def close(self) -> None:
        _call(self._managed.close)

    def __enter__(self) -> 'ManagedClient':
        try:
            self._managed.__enter__()
            if self._startup_hook is not None:
                result = self._startup_hook(self)
                if isawaitable(result):
                    if iscoroutine(result):
                        result.close()
                    raise TypeError('ManagedClient startup_hook must be synchronous')
            if self._startup_hook is default_sync_startup_hook:
                _print_default_notice(type(self).__name__)
        except BaseException as startup_error:
            try:
                self.close()
            except BaseException as close_error:
                raise startup_error from close_error
            raise
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                 traceback: Optional[TracebackType]) -> None:
        _call(lambda: self._managed.__exit__(exception_type, exception, traceback))
