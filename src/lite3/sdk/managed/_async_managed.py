"""Awaitable managed actions backed by the shared bounded execution engine."""
import asyncio
from contextvars import copy_context
from functools import partial
import sys
import threading
import time
from types import TracebackType
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional, Sequence, Set, Type, TypeVar, Union

from .._public_types import ActionResult, CleanupError, SequenceResult
from ._managed import ManagedClient
from ._managed_execution import _Execution
from ._managed_types import LeasePolicy, ManagedAction, SequencePolicy, SetHolding, _EnableHolding
from ._async_utils import drain as _drain
from ._policy import Allow, COMPLETED, _DEFAULT_POLICY
from ._observations import ManagedObservations
from lite3.protocol.wire import CameraKind, CameraSourceCatalog
from .._camera import CameraClientError, CameraFrame, _camera_timeout


if TYPE_CHECKING:
    _Future = asyncio.Future[None]
else:
    _Future = asyncio.Future  # Python 3.8 futures have no runtime generic subscription.

_Result = TypeVar('_Result')
_Outcome = TypeVar('_Outcome', ActionResult, SequenceResult)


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

    def completed(self, pending: 'asyncio.Future[_Result]') -> None:
        if not self.done():
            self.set_result(None)

    async def wait(self, pending: 'asyncio.Future[_Result]') -> _Result:
        pending.add_done_callback(self.completed)
        try:
            await self
            return pending.result()
        except asyncio.CancelledError as cancelled:
            self._cancel_execution()
            await _drain(pending)
            error = None if pending.cancelled() else pending.exception()
            if isinstance(error, CleanupError):
                raise cancelled from error
            raise
        finally:
            pending.remove_done_callback(self.completed)


class AsyncManagedClient(ManagedObservations):
    """One active managed run, with nonblocking waits and scoped cancellation.

    Use async with, or await aclose(). The client binds to its first event loop.
    Cancelling an awaiting Task signals that execution and waits for cleanup before
    propagating CancelledError. cancel() requests an ordinary cancelled result.
    """

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk',
                 request_timeout: float = 0.5, poll_interval: Optional[float] = None,
                 heartbeat_interval: float = 0.4, lease_policy: LeasePolicy = 'fail',
                 preparation_timeout: float = 30., cleanup_timeout: float = 30., read_retries: int = 1) -> None:
        self._managed = ManagedClient(url, owner=owner, request_timeout=request_timeout,
                                      poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                      lease_policy=lease_policy, preparation_timeout=preparation_timeout,
                                      cleanup_timeout=cleanup_timeout, read_retries=read_retries)
        self._observer = self._managed._observer
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending: Optional[Union['asyncio.Future[ActionResult]', 'asyncio.Future[SequenceResult]']] = None
        self._holding_pending: Optional['asyncio.Future[ActionResult]'] = None
        self._holding_cancel: Optional[threading.Event] = None
        self._camera_pending: Set['asyncio.Future[CameraFrame]'] = set()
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

    async def run(self, action: ManagedAction) -> ActionResult:
        """Await the action with its configured timeout and finish cleanup."""
        if isinstance(action, SetHolding):
            return await self._set_holding(action.enabled, timeout=action.timeout)
        return await self._execute((action,), Allow(COMPLETED), _Execution.run_action)

    async def _set_holding(self, flag: bool, *, timeout: float) -> ActionResult:
        """Keep the dog standing between actions while the client is open."""
        if type(flag) is not bool:
            raise ValueError('flag must be a boolean')
        if flag:
            return await self.run(_EnableHolding(timeout=timeout))
        loop = self._event_loop()
        if self._closed or self._pending is not None or self._holding_pending is not None:
            raise RuntimeError('Async managed client is closed or already executing')
        deadline = time.monotonic() + self._managed._preparation_timeout
        cancelled = threading.Event()
        pending = loop.run_in_executor(None, partial(self._managed._set_holding, False, timeout=timeout,
                                                     _preparation_deadline=deadline, _cancelled=cancelled))
        self._holding_pending = pending
        self._holding_cancel = cancelled
        try:
            return await _RunWaiter(cancelled.set).wait(pending)
        finally:
            self._holding_pending = None
            self._holding_cancel = None

    async def get_camera_frame(self, kind: Optional[CameraKind] = None, *, source_id: Optional[str] = None,
                               timeout: float = 10.0) -> CameraFrame:
        """Read a named camera without blocking the event loop."""
        loop = self._event_loop()
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        timeout = _camera_timeout(timeout)
        deadline = time.monotonic() + timeout
        context = copy_context()
        pending = loop.run_in_executor(None, context.run,
                                       partial(self._managed.get_camera_frame, kind, source_id=source_id,
                                               timeout=timeout, _deadline=deadline))
        self._camera_pending.add(pending)

        def completed(worker: 'asyncio.Future[CameraFrame]') -> None:
            self._camera_pending.discard(worker)
            if not worker.cancelled():
                worker.exception()

        pending.add_done_callback(completed)
        try:
            try:
                return await asyncio.wait_for(asyncio.shield(pending), max(0.0, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                raise CameraClientError('Timed out waiting for the camera frame') from None
            except asyncio.CancelledError:
                await _drain(pending)
                raise
        finally:
            if pending.done():
                self._camera_pending.discard(pending)

    async def camera_sources(self) -> CameraSourceCatalog:
        """Read the camera source catalog without blocking the event loop."""
        return await self._observe(self._managed.camera_sources)

    async def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy = _DEFAULT_POLICY) -> SequenceResult:
        """Await steps in order and apply the outcome policy."""
        return await self._execute(actions, policy, _Execution.run_sequence)

    async def _execute(self, actions: Sequence[ManagedAction], policy: SequencePolicy,
                       run: Callable[[_Execution], _Outcome]) -> _Outcome:
        loop = self._event_loop()
        if self._closed or self._pending is not None or self._holding_pending is not None:
            raise RuntimeError('Async managed client is closed or already executing')
        execution = self._managed._reserve(actions, policy)
        try:
            context = copy_context()
            pending = loop.run_in_executor(None, context.run, run, execution)
        except BaseException:
            execution.abandon()
            raise
        self._pending = pending
        try:
            return await _RunWaiter(execution.cancel).wait(pending)
        finally:
            execution.abandon()
            self._pending = None

    def cancel(self) -> None:
        """Thread-safe request for the active run to return a cancelled outcome."""
        holding_cancel = self._holding_cancel
        if holding_cancel is not None:
            holding_cancel.set()
        self._managed.cancel()

    async def aclose(self) -> None:
        """Reject new calls, cancel active work and await its scoped cleanup."""
        loop = self._event_loop()
        self._closed = True
        holding_pending = self._holding_pending
        cancelled = await _drain(holding_pending) if holding_pending is not None else None
        self.cancel()
        pending = self._pending
        if pending is not None:
            cancelled = await _drain(pending) or cancelled
        for camera in tuple(self._camera_pending):
            cancelled = await _drain(camera) or cancelled
        for observation in tuple(self._observation_pending):
            cancelled = await _drain(observation) or cancelled
        try:
            if self._managed._holding is None:
                self._managed.close()
            else:
                cleanup = loop.run_in_executor(None, self._managed.close)
                cancelled = await _drain(cleanup) or cancelled
                cleanup.result()
        except CleanupError as error:
            if cancelled is not None:
                raise cancelled from error
            raise
        if cancelled is not None:
            raise cancelled

    async def __aenter__(self) -> 'AsyncManagedClient':
        self._event_loop()
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        await self._observe(lambda: None)
        if self._closed:
            raise RuntimeError('Async managed client is closed')
        return self

    async def __aexit__(self, exception_type: Optional[Type[BaseException]],
                        exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        try:
            await self.aclose()
        except CleanupError as error:
            if exception is not None:
                raise exception from error
            raise
        return False
