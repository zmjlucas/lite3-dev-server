"""Awaitable managed actions backed by the shared bounded execution engine."""
import asyncio
from contextvars import copy_context
from functools import partial
import sys
from types import TracebackType
from typing import TYPE_CHECKING, Callable, Literal, Optional, Sequence, Set, Type, TypeVar

from .managed import ActionResult, DogPosture, SetSpeed, LeasePolicy, ManagedAction, ManagedClient, SequencePolicy, SequenceResult
from .api import CameraKind, SpeedLevel
from .camera import CameraFrame


if TYPE_CHECKING:
    _Future = asyncio.Future[None]
else:
    _Future = asyncio.Future  # Python 3.8 futures have no runtime generic subscription.

_Result = TypeVar('_Result')


class _RunWaiter(_Future):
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

    def completed(self, pending: 'asyncio.Future[SequenceResult]') -> None:
        if not self.done():
            self.set_result(None)


async def _drain(pending: 'asyncio.Future[_Result]') -> bool:
    """Wait through repeated caller cancellation; the run owns its result/error."""
    settled: 'asyncio.Future[None]' = asyncio.get_running_loop().create_future()

    def completed(worker: 'asyncio.Future[_Result]') -> None:
        if not settled.done():
            settled.set_result(None)

    # A completion-only signal keeps executor cancellation separate from cancellation
    # of this cleanup waiter. The executor future is never cancelled by its callers.
    pending.add_done_callback(completed)
    cancelled = False
    try:
        while not pending.done():
            try:
                await asyncio.shield(settled)
            except asyncio.CancelledError:
                cancelled = True
    finally:
        pending.remove_done_callback(completed)
    # Retrieve worker errors even when cancellation takes precedence for the caller.
    if not pending.cancelled():
        pending.exception()
    return cancelled


class AsyncManagedClient:
    """One active managed run, with nonblocking waits and scoped cancellation.

    Use async with, or await aclose(). The client binds to its first event loop.
    Cancelling an awaiting Task signals that execution and waits for cleanup before
    propagating CancelledError. cancel() requests an ordinary cancelled result.
    """

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk',
                 request_timeout: float = 0.5, poll_interval: float = 0.05,
                 heartbeat_interval: float = 0.4, lease_policy: LeasePolicy = 'fail') -> None:
        self._managed = ManagedClient(url, owner=owner, request_timeout=request_timeout,
                                      poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                      lease_policy=lease_policy)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending: Optional['asyncio.Future[SequenceResult]'] = None
        self._camera_pending: Set['asyncio.Future[CameraFrame]'] = set()
        self._closed = False

    def _event_loop(self) -> asyncio.AbstractEventLoop:
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError('Async managed client belongs to a different event loop')
        return loop

    async def run(self, action: ManagedAction, *, timeout: float = 30.0) -> ActionResult:
        """Await one action and its cleanup; timeout includes queueing and preparation."""
        result = await self.run_sequence((action,), policy='completed_only', timeout=timeout)
        if result.results:
            return result.results[-1]
        return ActionResult(result.phase, reason=result.reason)

    async def get_camera_frame(self, kind: CameraKind, *, timeout: float = 10.0) -> CameraFrame:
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

    async def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy,
                           timeout: float = 60.0) -> SequenceResult:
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
        waiter = _RunWaiter(execution.cancelled.set)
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
        if cancelled:
            raise asyncio.CancelledError()

    async def setSpeed(self, level: SpeedLevel = 'low', *, timeout: float = 30.0) -> ActionResult:
        return await self.run(SetSpeed(level), timeout=timeout)

    async def standUp(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('standUp'), timeout=timeout)

    async def standUpIfNot(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('standUpIfNot'), timeout=timeout)

    async def lieDown(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('lieDown'), timeout=timeout)

    async def lieDownIfNot(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('lieDownIfNot'), timeout=timeout)

    async def __aenter__(self) -> 'AsyncManagedClient':
        self._event_loop()
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        return self

    async def __aexit__(self, exception_type: Optional[Type[BaseException]],
                        exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        await self.aclose()
        return False
