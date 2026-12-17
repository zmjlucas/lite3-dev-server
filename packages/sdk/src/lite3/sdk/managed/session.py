"""Exclusive sessions. The engine owns the lease, deadline and recovery."""
from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import replace
import threading
import time
from typing import cast, Any, Coroutine, Callable, ContextManager, Iterator, List, Optional, Tuple

from .. import api, _records
from ..devices import ArmCommands, Dog, Params, action
from ..settings import ExecutionSettings, readiness, requirements
from .._public_types import ActionResult, DogAction, SequenceResult, _wire_action, CleanupError
from ._async_utils import drain, run_blocking
from ._managed_lease import bounded_request

SettingsScope = Callable[[], ContextManager[None]]


class WaitCancelled(InterruptedError):
    """The operation may still be running. Call pending_result to inspect it."""


class ControlBusyError(RuntimeError):
    """An active session or operation prevents another submission."""


class _Session:
    """Blocking lease operations run outside the client event loop."""

    def __init__(self, robot: Any, settings: ExecutionSettings) -> None:
        self._robot = robot
        self.settings = settings
        self._step_settings = ContextVar('step_settings', default=settings)
        self._engine = robot._engine
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='lite3-operation')
        self._pending: Optional[Future[Any]] = None
        self._interrupted = threading.Event()
        self._ending = threading.Event()
        self._closed = False

    def check_requirements(self, constraints: Params) -> SettingsScope:
        """Check a sequence once and apply its limits only while this runner executes."""
        settings = replace(self.settings, constraints=requirements(self.settings.constraints, constraints))

        @contextmanager
        def scope() -> Iterator[None]:
            token = self._step_settings.set(settings)
            try:
                yield
            finally:
                self._step_settings.reset(token)

        return scope

    @property
    def active(self) -> bool:
        hold = self._engine._holding
        return bool(not self._ending.is_set() and self._robot._session is self and hold and not hold.lease.error)

    def acquire(self) -> None:
        with self._engine._condition:
            if self._ending.is_set() or self._robot._session is not None:
                raise ControlBusyError('A session is already active or closed')
            self._robot._session = self
        try:
            with self.settings.scope():
                self._engine._set_holding(True)
            if not self.active:
                raise RuntimeError('Control unavailable')
        except BaseException:
            self.stop_and_release()
            raise

    def _require(self) -> None:
        if not self.active:
            raise RuntimeError('Take control again before sending commands')
        if self._pending is not None:
            raise ControlBusyError('Confirm the pending operation before continuing')

    def _perform(self, steps: List[Tuple[str, Params]], batch: bool) -> Any:
        settings = self._step_settings.get()

        def send() -> Any:
            with settings.scope():
                actions = []
                for name, args in steps:
                    step = action(name, args)
                    if isinstance(step, DogAction):
                        args = _records.dog_action_parameters(step.name, step.speed, step.duration)
                    if name != 'sequence.wait':
                        readiness(self._engine, name, args, settings).require()
                    actions.append(_wire_action(step))
                with self._engine._condition:
                    if not self.active:
                        raise RuntimeError('Control session ended before submission')
                    execution = self._engine._reserve(actions)
                return execution.run_sequence() if batch else execution.run_action()
        with self._lock:
            self._require()
            self._pending = self._pool.submit(self._robot._record_call, steps, settings, send)
        while not self._pending.done():
            if self._interrupted.wait(.01):
                if self._robot._recorder:
                    self._robot._recorder.event('cancel_wait')
                raise WaitCancelled('Waiting cancelled. Check the pending operation before continuing.')
        return self.pending_result()

    def _submit(self, name: str, args: Params) -> ActionResult:
        return cast(ActionResult, self._perform([(name, args)], False))

    def wait(self, seconds: float) -> ActionResult:
        return self._submit('sequence.wait', dict(duration=seconds, timeout=seconds + 1))

    def continuous(self, steps: List[Tuple[str, Params]]) -> SequenceResult:
        from ..devices import DIRECTIONS
        if not steps or any(name not in ('dog.' + method for method in DIRECTIONS) for name, _ in steps):
            raise ValueError('Only adjacent timed movements can be continuous')
        return cast(SequenceResult, self._perform(steps, True))

    def _drive(self, path: str, args: Params) -> api.ControlStatus:
        with self._lock:
            self._require()
            engine = self._engine
            lease = engine._holding.lease

            def write(route: str, values: Params) -> Any:
                body = _records.owned_request_body(route, values, lease.token, lease.sequence + 1,
                                                   strict=self.settings.strict)
                lease.sequence += 1
                return bounded_request(engine._client, route, _records.control_status, body,
                                       timeout=engine._request_timeout)

            def send() -> api.ControlStatus:
                if path == 'dog/velocity':
                    readiness(engine, 'dog.velocity', args, self.settings).require()
                if self._ending.is_set():
                    raise RuntimeError('Control session ended before input')
                status = write(path, args)
                return _records.from_wire(api.ControlStatus, status)
            return cast(api.ControlStatus, self._robot._record_call([(path.replace('/', '.').replace('-', '_'), args)], self.settings, send))

    def prepare_drive(self) -> api.ControlStatus:
        """Prepare the drive mode before accepting any held key."""
        status = self._drive('dog/prepare-drive', {})
        end = time.monotonic() + self._engine._preparation_timeout
        while status.dog.phase == 'preparing' and time.monotonic() < end:
            time.sleep(self._engine._poll_interval)
            status = _records.from_wire(api.ControlStatus, self._engine._observer.status())
        if status.dog.phase != 'ready' or not status.lease_active:
            raise RuntimeError('Drive mode is unavailable')
        return status

    def pending_result(self) -> Any:
        pending = self._pending
        if pending is None:
            raise RuntimeError('No operation is pending')
        try:
            return pending.result()
        finally:
            with self._lock:
                if self._pending is pending:
                    self._pending = None

    def stop_and_release(self) -> Optional[ActionResult]:
        self._ending.set()
        with self._lock:
            if self._closed or self._robot._session is not self:
                return None
            self._closed = True
            self._engine.cancel()
        self._pool.shutdown(wait=True)
        try:
            result = cast(ActionResult, self._engine._set_holding(False))
            if self._robot._recorder:
                self._robot._recorder.event('cleanup', result=result)
            return result
        except Exception as error:
            if self._robot._recorder:
                self._robot._recorder.event('cleanup', result=getattr(error, 'result', None), error=str(error))
            raise
        finally:
            self._robot._session = None


class Control:
    """Use a single lease for explicitly submitted arm and dog operations."""

    def __init__(self, robot: Any, settings: ExecutionSettings) -> None:
        self._control = _Session(robot, settings)
        self._busy = False
        self.dog: Dog[Coroutine[Any, Any, ActionResult], Coroutine[Any, Any, api.ControlStatus]] = Dog(self)
        self.arm: ArmCommands[Coroutine[Any, Any, ActionResult]] = ArmCommands(self._submit)

    @property
    def active(self) -> bool:
        return self._control.active

    @property
    def settings(self) -> ExecutionSettings:
        return self._control.settings

    def check_requirements(self, constraints: Params) -> SettingsScope:
        return self._control.check_requirements(constraints)

    async def _call(self, operation: Any, *args: Any) -> Any:
        if self._busy:
            raise ControlBusyError('An operation is already in progress')
        self._control._interrupted.clear()
        self._busy = True
        try:
            future = asyncio.get_running_loop().run_in_executor(None, copy_context().run, operation, *args)
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError as cancelled:
                self._control._ending.set()
                self._control._engine.cancel()
                await drain(future)
                try:
                    await self.stop_and_release()
                except BaseException as cleanup:
                    raise cancelled from cleanup
                if not future.cancelled() and isinstance(error := future.exception(), CleanupError):
                    raise cancelled from error
                raise
        finally:
            self._busy = False

    async def __aenter__(self) -> Control:
        await self._call(self._control.acquire)
        return self

    async def _submit(self, name: str, args: Params) -> ActionResult:
        return cast(ActionResult, await self._call(self._control._submit, name, args))

    async def _drive(self, path: str, args: Params) -> api.ControlStatus:
        return cast(api.ControlStatus, await self._call(self._control._drive, path, args))

    async def prepare_drive(self) -> api.ControlStatus:
        return cast(api.ControlStatus, await self._call(self._control.prepare_drive))

    async def continuous(self, steps: List[Tuple[str, Params]]) -> SequenceResult:
        return cast(SequenceResult, await self._call(self._control.continuous, steps))

    async def wait(self, seconds: float) -> ActionResult:
        return cast(ActionResult, await self._call(self._control.wait, seconds))

    def cancel_wait(self) -> None:
        # The operation can start before submit() returns its pending Future.
        if self._busy:
            self._control._interrupted.set()

    async def pending_result(self) -> ActionResult | SequenceResult:
        return cast(ActionResult | SequenceResult, await self._call(self._control.pending_result))

    async def stop_and_release(self) -> Optional[ActionResult]:
        return await run_blocking(self._control.stop_and_release)

    async def __aexit__(self, kind: Any, error: BaseException | None, trace: Any) -> None:
        try:
            await self.stop_and_release()
        except BaseException as cleanup:
            if error is not None:
                raise error from cleanup
            raise
