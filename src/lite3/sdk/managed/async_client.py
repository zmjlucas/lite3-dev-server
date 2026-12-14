"""Asynchronous managed SDK client."""
from types import TracebackType
from typing import Awaitable, Callable, Optional, Sequence, Type

from .. import api
from . import _async_managed as _async
from .._conversion import _await
from ._public_observations import _Observations
from ._startup import _print_default_notice, default_async_startup_hook
from .._public_types import (ActionResult, CameraFrame, LeasePolicy, ManagedAction, SequenceAction,
                             SequenceResult, _wire_action)
from .._records import from_wire


class AsyncManagedClient(_Observations):
    """Awaitable actions, scoped lease cleanup, and configurable control-read retries."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: Optional[float] = None, heartbeat_interval: float = .4, lease_policy: LeasePolicy = 'fail',
                 preparation_timeout: float = 30., cleanup_timeout: float = 30.,
                 read_retries: int = 1,
                 startup_hook: Optional[Callable[['AsyncManagedClient'], Awaitable[object]]] =
                 default_async_startup_hook) -> None:
        self._managed = _async.AsyncManagedClient(url, owner=owner, request_timeout=request_timeout,
                                                  poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                                  lease_policy=lease_policy, preparation_timeout=preparation_timeout,
                                                  cleanup_timeout=cleanup_timeout, read_retries=read_retries)
        self._observer = self._managed
        self._startup_hook = startup_hook

    async def run(self, action: ManagedAction) -> ActionResult:
        """Run one action with the current strict setting and retain its evidence."""
        return await _await(self._managed.run(_wire_action(action)))

    async def run_sequence(self, actions: Sequence[SequenceAction]) -> SequenceResult:
        """Capture the strict setting once. Inspect trace for the outcome of each step.

        A finished sequence can contain failed checks in relaxed mode.
        An empty trace slot indicates that the step has no result.
        """
        steps = tuple(_wire_action(action) for action in actions)
        return await _await(self._managed.run_sequence(steps))

    async def get_camera_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                               timeout: float = 10.0) -> CameraFrame:
        return await _await(self._managed.get_camera_frame(kind, source_id=source_id, timeout=timeout))

    async def camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, await _await(self._managed.camera_sources()))

    def cancel(self) -> None:
        self._managed.cancel()

    async def aclose(self) -> None:
        await _await(self._managed.aclose())

    async def __aenter__(self) -> 'AsyncManagedClient':
        try:
            await self._managed.__aenter__()
            if self._startup_hook is not None:
                await self._startup_hook(self)
            if self._startup_hook is default_async_startup_hook:
                _print_default_notice(type(self).__name__)
        except BaseException as startup_error:
            try:
                await self.aclose()
            except BaseException as close_error:
                raise startup_error from close_error
            raise
        return self

    async def __aexit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                        traceback: Optional[TracebackType]) -> None:
        await _await(self._managed.__aexit__(exception_type, exception, traceback))
