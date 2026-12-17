"""Opt-in, bounded action execution over the HTTP transport.

Single actions use a private lease. Multi-step sequences retain one lease and
verify each action outcome. Adjacent dog actions can run together.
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
from .. import _public_types as public, _records
from lite3.protocol.verification import Decision, ReasonCode, decide, reason_code
from .._conversion import _action_result
from .._defaults import get_default_strict
from .._diagnostics import report_decision
from .._client import DevClient, DevClientError, _WaitDeadlineExpired
from ._managed_camera import ManagedCamera
from ._managed_execution import _Execution as _Execution, finish
from ._managed_holding import _Holding
from ._managed_lease import bounded_request
from ._managed_types import (
    ActionResult, ArmAction, LeasePolicy, ManagedAction, SetHolding,
    _EnableHolding, _number, _validate,
)
from ._observations import ManagedObservations

_Response = TypeVar('_Response')


class ManagedClient(ManagedCamera, ManagedObservations):
    """Run explicitly requested actions with bounded preparation, renewal and cleanup.

    Successful adjacent dog steps share a lease. The execution captures the process strict setting.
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
                except DevClientError as error:
                    features = self._client.compatibility
                    if error.code != 'incompatible_version' or not features or not features.camera:
                        raise
                except _WaitDeadlineExpired as error:
                    raise DevClientError('Timed out checking server compatibility', code='transport_error') from error
                self._observer.compatibility = self._client.compatibility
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

    def run(self, action: ManagedAction) -> public.ActionResult:
        """Prepare the action, submit it once, and wait for its result."""
        if isinstance(action, SetHolding):
            return self._set_holding(action.enabled, timeout=action.timeout)
        return self._reserve((action,)).run_action()

    def _set_holding(self, flag: bool, *, timeout: float = 30.0,
                     _preparation_deadline: Optional[float] = None, _strict: Optional[bool] = None,
                     _cancelled: Optional[threading.Event] = None) -> public.ActionResult:
        """Retain or release the lease without changing posture."""
        if type(flag) is not bool:
            raise ValueError('flag must be a boolean')
        if flag:
            return self.run(_EnableHolding(timeout=timeout))
        strict = get_default_strict() if _strict is None else _strict
        cancelled = _cancelled if _cancelled is not None else threading.Event()
        with self._condition:
            if self._closed or self._active is not None:
                raise RuntimeError('Managed client is closed or already executing')
            self._holding_release_cancel = cancelled
            try:
                if cancelled.is_set():
                    result = ActionResult('cancelled', reason='Managed execution was cancelled')
                elif _preparation_deadline is not None and time.monotonic() >= _preparation_deadline:
                    result = ActionResult('timed_out', reason='Managed preparation timeout elapsed',
                                          reason_code=ReasonCode.PREPARATION_TIMEOUT)
                else:
                    result = self._release_holding(deadline=time.monotonic() + timeout)
                    if cancelled.is_set():
                        result = replace(result, phase='cancelled', reason='Managed execution was cancelled')
                code = result.reason_code or reason_code(result.phase)
                decision = decide(result.phase, code, strict)
                report_decision('SetHolding', decision, result.phase, code, result.reason or result.cleanup_error)
                return finish(_action_result(replace(result, reason_code=code)), result.cleanup_error,
                              decision=decision if strict else Decision.PROCEED)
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
        try:
            status = bounded_request(self._client, 'control/release', _records.control_status,
                                     {'lease': holding.lease.token}, timeout=request_timeout)
        except DevClientError as error:
            if deadline is not None and time.monotonic() >= deadline:
                return ActionResult('timed_out', reason='Managed action timeout elapsed', cleanup_error=str(error))
            return ActionResult('unknown', cleanup_error=str(error))
        action_expired = deadline is not None and time.monotonic() >= deadline
        revision = status['dog']['stop_revision']
        while True:
            remaining = cleanup_deadline - time.monotonic()
            if remaining <= 0:
                reason = 'Managed cleanup timeout elapsed'
                return ActionResult('timed_out', reason=reason, status=status, cleanup_error=reason)
            dog = status['dog']
            if dog['error'] or dog['phase'] == 'error' or status['estop']:
                reason = dog['error'] or 'Dog stop recovery failed'
                return ActionResult('fault', reason=reason, status=status, cleanup_error=reason)
            if status['lease_active'] or dog['stop_revision'] != revision:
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
                    return ActionResult('unknown', status=status, cleanup_error=str(error))

    def run_sequence(self, actions: Sequence[ManagedAction]) -> public.SequenceResult:
        """Validate the steps and run them in order."""
        return self._reserve(actions).run_sequence()

    def _reserve(self, actions: Sequence[ManagedAction]) -> _Execution:
        """Reserve before scheduling, so cancellation also covers a queued worker."""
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
            execution = _Execution(self, steps, time.monotonic)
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
            result = self._release_holding()
            finish(_action_result(result), result.cleanup_error)

    def __enter__(self) -> 'ManagedClient':
        self._observe_sync(lambda: None)
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]],
                 exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        try:
            self.close()
        except public.CleanupError as error:
            if exception is not None:
                raise exception from error
            raise
        return False
