"""Awaitable managed actions backed by the shared bounded execution engine."""
import asyncio
from contextvars import copy_context
from functools import partial
import sys
from types import TracebackType
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional, Sequence, Set, Type, TypeVar

from ._managed import (actionResult, dogPosture, setSpeed, leasePolicy, managedAction, managedClient,
                      sequencePolicy, sequenceResult, _setAutonomous)
from ._async_utils import drain as _drain
from ._observations import managedObservations
from ._wire import cameraKind, speedLevel
from ._camera import cameraFrame


if TYPE_CHECKING:
    _Future = asyncio.Future[None]
else:
    _Future = asyncio.Future  # Python 3.8 futures have no runtime generic subscription.

_Result = TypeVar('_Result')


class _runWaiter(_Future):
    """Task.cancel() signals the execution before the worker can leave its queue."""

    def __init__(self, cancel_execution: Callable[[], None]) -> None:
        super().__init__()
        self._cancel_execution = cancel_execution

    def cancel(self, msg: Optional[object] = None) -> bool:
        if not self.done():
            self._cancel_execution()
        if sys.version_info >= (3, 9):
            return super().cancel(msg)
        return super().cancel()

    def completed(self, pending: 'asyncio.Future[sequenceResult]') -> None:
        if not self.done():
            self.set_result(None)


class asyncManagedClient(managedObservations):
    """One active managed run, with nonblocking waits and scoped cancellation.

    Use async with, or await aclose(). The client binds to its first event loop.
    Cancelling an awaiting Task signals that execution and waits for cleanup before
    propagating CancelledError. cancel() requests an ordinary cancelled result.
    """

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk',
                 request_timeout: float = 0.5, poll_interval: float = 0.05,
                 heartbeat_interval: float = 0.4, lease_policy: leasePolicy = 'fail') -> None:
        self._managed = managedClient(url, owner=owner, request_timeout=request_timeout,
                                      poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                      lease_policy=lease_policy)
        self._observer = self._managed._observer
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending: Optional['asyncio.Future[sequenceResult]'] = None
        self._camera_pending: Set['asyncio.Future[cameraFrame]'] = set()
        self._observation_pending: Set['asyncio.Future[Any]'] = set()
        self._closed = False

    def _event_loop(self) -> asyncio.AbstractEventLoop:
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError('Async managed client belongs to a different event loop')
        return loop

    async def _observe(self, operation: Callable[[], _Result]) -> _Result:
        self._event_loop()
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        pending = asyncio.ensure_future(self._managed._observe(operation))
        self._observation_pending.add(pending)
        try:
            try:
                return await asyncio.shield(pending)
            except asyncio.CancelledError:
                await _drain(pending)
                raise
        finally:
            self._observation_pending.discard(pending)

    async def run(self, action: managedAction, *, timeout: float = 30.0) -> actionResult:
        """Await one action and its cleanup; timeout includes queueing and preparation."""
        result = await self.run_sequence((action,), policy='completed_only', timeout=timeout)
        if result.results:
            return result.results[-1]
        return actionResult(result.phase, reason=result.reason)

    async def get_camera_frame(self, kind: cameraKind, *, timeout: float = 10.0) -> cameraFrame:
        """Read a named camera without blocking the event loop."""
        loop = self._event_loop()
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        context = copy_context()
        pending = loop.run_in_executor(None, context.run,
                                       partial(self._managed.get_camera_frame, kind, timeout=timeout))
        self._camera_pending.add(pending)
        try:
            try:
                return await asyncio.shield(pending)
            except asyncio.CancelledError:
                await _drain(pending)
                raise
        finally:
            self._camera_pending.discard(pending)

    async def run_sequence(self, actions: Sequence[managedAction], *, policy: sequencePolicy,
                           timeout: float = 60.0) -> sequenceResult:
        """Await steps in order, advancing only after completed results."""
        loop = self._event_loop()
        if self._closed or self._pending is not None:
            raise RuntimeError('Async managed client is closed or already executing')
        steps, execution = self._managed._begin(actions, policy, timeout)
        try:
            context = copy_context()
            pending = loop.run_in_executor(None, context.run, self._managed._execute, steps, execution)
        except BaseException:
            self._managed._end(execution)
            raise
        self._pending = pending
        waiter = _runWaiter(execution.cancelled.set)
        pending.add_done_callback(waiter.completed)
        try:
            try:
                await waiter
                return pending.result()
            except asyncio.CancelledError:
                execution.cancelled.set()
                await _drain(pending)
                raise
        finally:
            pending.remove_done_callback(waiter.completed)
            self._managed._end(execution)
            self._pending = None

    def cancel(self) -> None:
        """Thread-safe request for the active run to return a cancelled outcome."""
        self._managed.cancel()

    async def aclose(self) -> None:
        """Reject new calls, cancel active work and await its scoped cleanup."""
        self._event_loop()
        self._closed = True
        self.cancel()
        pending = self._pending
        cancelled = await _drain(pending) if pending is not None else False
        for camera in tuple(self._camera_pending):
            cancelled = await _drain(camera) or cancelled
        for observation in tuple(self._observation_pending):
            cancelled = await _drain(observation) or cancelled
        if cancelled:
            raise asyncio.CancelledError()

    async def set_speed(self, level: speedLevel = 'low', *, timeout: float = 30.0) -> actionResult:
        return await self.run(setSpeed(level), timeout=timeout)

    async def set_autonomous(self, enabled: bool, *, timeout: float = 30.0) -> actionResult:
        """Select autonomous or manual mode without starting motion."""
        return await self.run(_setAutonomous(enabled), timeout=timeout)

    async def stand_up(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('standUp'), timeout=timeout)

    async def stand_up_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('standUpIfNot'), timeout=timeout)

    async def lie_down(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('lieDown'), timeout=timeout)

    async def lie_down_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('lieDownIfNot'), timeout=timeout)

    async def __aenter__(self) -> 'asyncManagedClient':
        self._event_loop()
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        return self

    async def __aexit__(self, exception_type: Optional[Type[BaseException]],
                        exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        await self.aclose()
        return False
