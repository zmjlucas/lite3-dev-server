"""Opt-in, bounded action execution over the HTTP transport.

Single actions use a private lease. Multi-step sequences retain one lease and
apply a policy to each action outcome. Adjacent dog actions can run together.
Software completion retains evidence about unverified physical stopping.
"""
import asyncio
from contextvars import copy_context
from dataclasses import replace
import threading
import time
from types import TracebackType
from typing import Callable, Literal, Optional, Sequence, Type, TypeVar

from ._async_utils import drain
from .._camera import CameraClient
from .. import _records
from .._client import DevClient, DevClientError, _WaitDeadlineExpired
from ._managed_camera import ManagedCamera
from ._managed_execution import _Execution as _Execution
from ._managed_holding import _Holding
from ._managed_lease import _Lease as _Lease, bounded_request
from ._managed_step import _Step as _Step
from ._policy import Allow, Disallow, COMPLETED, _DEFAULT_POLICY
from ._managed_types import (
    ActionResult as ActionResult, ArmAction as ArmAction, ArmJog as ArmJog,
    DogAction as DogAction, DogPosture as DogPosture, StandStill as StandStill, Stall as Stall,
    LeasePolicy as LeasePolicy,
    SetHolding as SetHolding,
    ManagedAction as ManagedAction, ManagedPhase as ManagedPhase,
    SequencePolicy as SequencePolicy, SequenceResult as SequenceResult,
    _Abort as _Abort, SetAdaptiveElasticity as SetAdaptiveElasticity, _EnableHolding as _EnableHolding,
    _HeartbeatFailure as _HeartbeatFailure, _POSTURE_PATHS as _POSTURE_PATHS,
    SetAutonomous as SetAutonomous, ToggleCrawl as ToggleCrawl,
    _TERMINAL as _TERMINAL,
    _arm_parameters as _arm_parameters, _available as _available, _capabilities as _capabilities,
    _number as _number, _validate as _validate,
)
from ._observations import ManagedObservations

_Response = TypeVar('_Response')


class ManagedClient(ManagedCamera, ManagedObservations):
    """Run explicitly requested actions with bounded preparation, renewal and cleanup.

    Successful adjacent dog steps share a lease. The sequence policy controls continuation.
    Use lease_policy='wait' to wait for another owner under the preparation budget.
    cancel() signals the current call, and close() waits for its scoped cleanup.
    Use one active call per client. A new explicit call can start a new execution;
    an interrupted call never resumes itself.
    """

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk',
                 request_timeout: float = 0.5, poll_interval: Optional[float] = None,
                 heartbeat_interval: float = 0.4, lease_policy: LeasePolicy = 'fail',
                 preparation_timeout: float = 30., cleanup_timeout: float = 30., read_retries: int = 1) -> None:
        if (not isinstance(owner, str) or not owner.strip() or len(owner) > 80 or
                any(ord(char) < 32 for char in owner)):
            raise ValueError('owner must be a short nonempty label')
        _number(request_timeout, 'request_timeout', 1.0)
        if poll_interval is not None:
            _number(poll_interval, 'poll_interval', 0.5)
        _number(heartbeat_interval, 'heartbeat_interval', 0.5)
        if lease_policy not in ('fail', 'wait'):
            raise ValueError('lease_policy must be fail or wait')
        self._client = DevClient(url, timeout=request_timeout, read_retries=read_retries)
        # Serial observations can take longer than the motion heartbeat budget.
        # A separate observer cannot alter the action client's ownership state.
        self._observer = DevClient(url, timeout=5.0, read_retries=read_retries)
        self._camera = CameraClient(url)
        _number(preparation_timeout, 'preparation_timeout')
        _number(cleanup_timeout, 'cleanup_timeout')
        self._preparation_timeout = preparation_timeout
        self._cleanup_timeout = cleanup_timeout
        self._owner = owner
        self._request_timeout = request_timeout
        self._poll_interval = 0.05 if poll_interval is None else poll_interval
        self._completion_poll_override = poll_interval
        self._heartbeat_interval = heartbeat_interval
        self._lease_policy = lease_policy
        self._condition = threading.Condition()
        self._version_lock = threading.Lock()
        self._version_checked = False
        self._active: Optional[_Execution] = None
        self._holding: Optional[_Holding] = None
        self._holding_release_cancel: Optional[threading.Event] = None
        self._camera_active = 0
        self._observations_active = 0
        self._closed = False

    def _check_compatibility(self, timeout: Optional[float] = None) -> None:
        deadline = None if timeout is None else time.monotonic() + timeout
        if timeout is None:
            self._version_lock.acquire()
        elif not self._version_lock.acquire(timeout=timeout):
            raise DevClientError('Timed out checking server compatibility', code='transport_error')
        try:
            if not self._version_checked:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise DevClientError('Timed out checking server compatibility', code='transport_error')
                request_timeout = None if remaining is None else min(self._request_timeout, remaining)
                try:
                    self._client._request('status', lambda _: None, timeout=request_timeout,
                                          deadline=deadline, check_version=True)
                except _WaitDeadlineExpired as error:
                    raise DevClientError('Timed out checking server compatibility', code='transport_error') from error
                self._version_checked = True
        finally:
            self._version_lock.release()

    def _observe_sync(self, operation: Callable[[], _Response]) -> _Response:
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
            self._observations_active += 1
        try:
            self._check_compatibility()
            return operation()
        finally:
            with self._condition:
                self._observations_active -= 1
                self._condition.notify_all()

    async def _observe(self, operation: Callable[[], _Response]) -> _Response:
        loop = asyncio.get_running_loop()
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
            self._observations_active += 1

        def finished() -> None:
            with self._condition:
                self._observations_active -= 1
                self._condition.notify_all()

        def read() -> _Response:
            try:
                self._check_compatibility()
                return operation()
            finally:
                finished()

        try:
            context = copy_context()
            pending = loop.run_in_executor(None, context.run, read)
        except BaseException:
            finished()
            raise
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            await drain(pending)
            raise

    def run(self, action: ManagedAction) -> ActionResult:
        """Prepare the action, submit it once, and wait for its result."""
        if isinstance(action, SetHolding):
            return self._set_holding(action.enabled, timeout=action.timeout)
        result = self.run_sequence((action,), policy=Allow(COMPLETED))
        if result._single_result is not None:
            return result._single_result
        if result.results:
            return result.results[-1]
        return ActionResult(result.phase, reason=result.reason)

    def _set_holding(self, flag: bool, *, timeout: float = 30.0,
                     _preparation_deadline: Optional[float] = None,
                     _cancelled: Optional[threading.Event] = None) -> ActionResult:
        """Keep the dog standing between actions until holding is disabled."""
        if type(flag) is not bool:
            raise ValueError('flag must be a boolean')
        if flag:
            return self.run(_EnableHolding(timeout=timeout))
        cancelled = _cancelled if _cancelled is not None else threading.Event()
        with self._condition:
            if self._closed or self._active is not None:
                raise RuntimeError('Managed client is closed or already executing')
            self._holding_release_cancel = cancelled
            try:
                if cancelled.is_set():
                    return ActionResult('cancelled', reason='Managed execution was cancelled')
                if _preparation_deadline is not None and time.monotonic() >= _preparation_deadline:
                    return ActionResult('timed_out', reason='Managed preparation timeout elapsed')
                deadline = time.monotonic() + timeout
                try:
                    result = self._release_holding(deadline=deadline)
                except DevClientError as error:
                    if cancelled.is_set():
                        return ActionResult('cancelled', reason='Managed execution was cancelled',
                                            cleanup_error=str(error))
                    if time.monotonic() >= deadline:
                        return ActionResult('timed_out', reason='Managed execution deadline elapsed',
                                            cleanup_error=str(error))
                    raise
                if cancelled.is_set():
                    return replace(result, phase='cancelled', reason='Managed execution was cancelled')
                return result
            finally:
                self._holding_release_cancel = None

    def _release_holding(self, *, deadline: Optional[float] = None) -> ActionResult:
        holding, self._holding = self._holding, None
        if holding is None:
            return ActionResult('completed')
        holding.lease.request_stop()
        cleanup_deadline = time.monotonic() + self._cleanup_timeout
        request_deadline = min(deadline, cleanup_deadline) if deadline is not None else cleanup_deadline
        holding.lease.join()
        request_timeout = min(self._request_timeout, max(.001, request_deadline - time.monotonic()))
        status = bounded_request(self._client, 'control/release', _records.control_status,
                                 {'lease': holding.lease.token}, timeout=request_timeout)
        action_expired = deadline is not None and time.monotonic() >= deadline
        revision = status['dog'].get('stop_revision')
        while True:
            remaining = cleanup_deadline - time.monotonic()
            if remaining <= 0:
                reason = 'Managed cleanup timeout elapsed'
                return ActionResult('timed_out', reason=reason, status=status, cleanup_error=reason)
            dog = status['dog']
            if dog['error'] or dog['phase'] == 'error' or status['estop']:
                reason = dog['error'] or 'Dog stop recovery failed'
                return ActionResult('fault', reason=reason, status=status, cleanup_error=reason)
            if status['lease_active'] or dog.get('stop_revision') != revision:
                reason = 'Dog stop recovery was superseded by another controller'
                return ActionResult('unknown', reason=reason, status=status, cleanup_error=reason)
            if dog['phase'] == 'disarmed':
                return ActionResult('timed_out' if action_expired else 'completed', status=status,
                                    reason='Managed action timeout elapsed' if action_expired else None)
            time.sleep(min(self._poll_interval, remaining))
            try:
                status = bounded_request(self._client, 'status', _records.control_status,
                                         timeout=min(self._request_timeout,
                                                     max(.001, cleanup_deadline - time.monotonic())),
                                         deadline=cleanup_deadline)
            except DevClientError as error:
                if error.status is not None or error.code != 'transport_error' or time.monotonic() < cleanup_deadline:
                    raise

    def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy = _DEFAULT_POLICY) -> SequenceResult:
        """Validate every step first; advance when the policy allows its result."""
        return self._reserve(actions, policy).run()

    def _reserve(self, actions: Sequence[ManagedAction], policy: SequencePolicy) -> _Execution:
        """Reserve before scheduling, so cancellation also covers a queued worker."""
        if not isinstance(policy, (Allow, Disallow)):
            raise ValueError('policy must be Allow or Disallow')
        steps = tuple(actions)
        if not steps:
            raise ValueError('actions must contain at least one step')
        for action in steps:
            _validate(action)
        steps = tuple(replace(action, targets=dict(action.targets)) if isinstance(action, ArmAction) else action
                      for action in steps)
        for action in steps:
            _validate(action)
        with self._condition:
            if self._closed or self._active is not None:
                raise RuntimeError('Managed client is closed or already executing')
            execution = _Execution(self, steps, time.monotonic, policy)
            self._active = execution
        return execution

    def _end(self, execution: _Execution) -> None:
        with self._condition:
            if self._active is execution:
                self._active = None
                self._condition.notify_all()

    def cancel(self) -> None:
        """Request cancellation of the current call; cleanup uses only its lease."""
        holding_release = self._holding_release_cancel
        if holding_release is not None:
            holding_release.set()
            return
        with self._condition:
            if self._active is not None:
                self._active.cancel()

    def close(self) -> None:
        """Cancel active motion and wait for cleanup, camera and observation requests."""
        with self._condition:
            self._closed = True
            if self._active is not None:
                self._active.cancel()
            while self._active is not None or self._camera_active or self._observations_active:
                self._condition.wait()
            self._release_holding()

    def __enter__(self) -> 'ManagedClient':
        self._observe_sync(lambda: None)
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]],
                 exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        self.close()
        return False
