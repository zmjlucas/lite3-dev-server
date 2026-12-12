"""Own reservation, deadlines, lease lifetime and outcomes for one managed run."""
from __future__ import annotations

from dataclasses import replace
import threading
import time
from typing import TYPE_CHECKING, Callable, List, Mapping, Optional, Tuple, TypeVar

from .. import _public_types as public, _records
from .._client import DevClientError
from .._conversion import _action_result, _sequence_result
from .._defaults import get_default_completion_frequency
from .._logging import flush_diagnostics
from ._managed_lease import _Lease, bounded_request
from ._managed_sequence import _SequenceRunner
from ._managed_step import _Step, _StepRunner
from ._policy import _Policy
from ._managed_types import (
    ActionResult, ManagedAction, SequenceResult, StandStill, Stall, _Abort, _capabilities, _EnableHolding,
    _HeartbeatFailure,
)
from lite3.protocol.wire import ControlStatus

if TYPE_CHECKING:
    from ._managed import ManagedClient
    from ._managed_holding import _Holding

_Response = TypeVar('_Response')
_Result = TypeVar('_Result', public.ActionResult, public.SequenceResult)


def finish(result: _Result, cleanup_error: Optional[str], primary: Optional[BaseException] = None) -> _Result:
    """Report a cleanup failure once, with the result for the caller's API."""
    if cleanup_error is not None:
        failure = public.CleanupError(cleanup_error, result)
        if primary is not None:
            raise primary from failure
        raise failure
    if primary is not None:
        raise primary
    return result


class _Execution:
    """Own one reserved execution and the lease and workers created for it."""

    def __init__(self, owner: 'ManagedClient', actions: Tuple[ManagedAction, ...],
                 monotonic: Callable[[], float], policy: _Policy) -> None:
        self._owner = owner
        self.actions = actions
        self.monotonic = monotonic
        self.policy = policy
        self.completion_frequency = get_default_completion_frequency()
        self.completion_interval: float = (1.0 / self.completion_frequency if owner._completion_poll_override is None
                                           else owner._completion_poll_override)
        self.deadline: float = self.monotonic() + owner._preparation_timeout
        self.stage: str = 'preparation'
        self.cancelled: threading.Event = threading.Event()
        self.primary_error: Optional[BaseException] = None
        self._preparation_status: Optional[ControlStatus] = None
        self.token: Optional[str] = None
        self.lease: Optional['_Lease'] = None
        self.holding: Optional['_Holding'] = owner._holding
        self.retain_lease: bool = self.holding is not None or isinstance(actions[0], _EnableHolding)
        self._steps = _StepRunner(self)
        self._sequences = _SequenceRunner(self, self._steps)

    def run_action(self) -> public.ActionResult:
        outcome = self._run()
        if outcome.results:
            action = outcome.results[-1]
            if outcome.cleanup_error is None and outcome.phase != action.phase:
                action = replace(action, phase=outcome.phase, reason=outcome.reason)
        else:
            action = ActionResult(outcome.phase, reason=outcome.reason, status=self._preparation_status)
        return finish(_action_result(action), outcome.cleanup_error, self.primary_error)

    def run_sequence(self) -> public.SequenceResult:
        outcome = self._run()
        return finish(_sequence_result(outcome, len(self.actions)), outcome.cleanup_error, self.primary_error)

    def _run(self) -> SequenceResult:
        try:
            result = self._execute()
            if self.holding is not None and not result.permits_holding:
                with self._owner._condition:
                    if self._owner._holding is self.holding:
                        cleanup = self._owner._release_holding()
                        if cleanup.cleanup_error:
                            result = replace(result, cleanup_error=cleanup.cleanup_error)
            return result
        finally:
            self.abandon()

    def prepare(self) -> None:
        self.stage = 'preparation'
        self.deadline = self.monotonic() + self._owner._preparation_timeout

    def start_action(self, timeout: float = float('inf')) -> None:
        self.stage = 'action'
        self.deadline = self.monotonic() + timeout

    def start_cleanup(self) -> None:
        self.stage = 'cleanup'
        self.deadline = self.monotonic() + self._owner._cleanup_timeout

    def cancel(self) -> None:
        self.cancelled.set()

    def abandon(self) -> None:
        self._owner._end(self)

    def stop_renewal(self) -> None:
        if self.lease is not None:
            self.lease.request_stop()

    def lease_revoked(self) -> None:
        """Discard a revoked lease before any further status reads or acquisition."""
        self.stop_renewal()
        self.token = None
        if self.holding is not None:
            with self._owner._condition:
                self._owner._holding = None
            self.holding = None

    def wait_for_renewal(self) -> Optional[DevClientError]:
        if self.lease is None:
            return None
        while self.lease.is_alive():
            self.check()
            self.lease.join(.01)
        return self.lease.error

    def release(self, *, reuse_interrupt: bool = False) -> ControlStatus:
        assert self.token is not None
        interrupt_error: Optional[DevClientError] = None
        if reuse_interrupt and self.lease is not None:
            self.lease.join_interrupt()
            if self.lease.interrupt_status is not None:
                return self.lease.interrupt_status
            interrupt_error = self.lease.interrupt_error
        try:
            remaining = max(.001, self.deadline - self.monotonic())
            return bounded_request(self._owner._client, 'control/release', _records.control_status,
                                   {'lease': self.token}, timeout=min(self._owner._request_timeout, remaining))
        except DevClientError as error:
            if (error.status == 409 and interrupt_error is not None
                    and interrupt_error.status != 409):
                raise interrupt_error from error
            raise

    def join_workers(self) -> None:
        if self.lease is not None:
            self.lease.join()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise _Abort('cancelled', 'Managed execution was cancelled')
        self.remaining_time()

    def remaining_time(self) -> float:
        remaining = self.deadline - self.monotonic()
        if remaining <= 0:
            raise _Abort('timed_out', 'Managed {} timeout elapsed'.format(self.stage))
        return remaining

    def retry_budget(self, *, reconcile: bool = False) -> float:
        if self.stage == 'cleanup':
            return self.remaining_time()
        self.check()
        error = self.lease.error if self.lease is not None else None
        if error is not None:
            if not reconcile or error.status != 409:
                raise _HeartbeatFailure(error)
            self.start_cleanup()
        return self.remaining_time()

    def pause(self, interval: float) -> None:
        self.check()
        self.cancelled.wait(min(interval, max(0.0, self.deadline - self.monotonic())))
        self.check()

    def request(self, path: str, validate: Callable[[object], _Response],
                 body: Optional[Mapping[str, object]] = None, *, reconcile: bool = False) -> _Response:
        self.check()
        remaining = self.retry_budget(reconcile=True) if reconcile else self.remaining_time()
        budget: Callable[[], float] = (lambda: self.retry_budget(reconcile=True)) if reconcile else self.retry_budget
        return bounded_request(self._owner._client, path, validate, body,
                               timeout=min(self._owner._request_timeout, remaining), retry_budget=budget)

    def poll_cleanup(self, path: str, validate: Callable[[object], _Response],
                     body: Optional[Mapping[str, object]] = None) -> _Response:
        """Keep observing a required stop after the caller cancels the action."""
        time.sleep(min(self._owner._poll_interval, self.remaining_time()))
        result = bounded_request(self._owner._client, path, validate, body,
                                 timeout=min(self._owner._request_timeout, self.remaining_time()),
                                 retry_budget=self.remaining_time)
        self.remaining_time()
        return result

    def _execute(self) -> SequenceResult:
        results: List[ActionResult] = []
        while len(results) < len(self.actions):
            steps = self.actions[len(results):]
            outcome = self._segment(steps)
            results.extend(outcome.results)
            if (outcome.phase != 'timed_out' or outcome.cleanup_error or not outcome.results
                    or outcome.results[-1].phase != 'timed_out' or self.cancelled.is_set()):
                return replace(outcome, results=tuple(results))
            if not self.policy.allows('timed_out'):
                return replace(outcome, results=tuple(results), _stopped_by_policy=True)
            self.token = None
            self.lease = None
            self.holding = self._owner._holding
            self.prepare()
        return SequenceResult('completed', tuple(results))

    def _segment(self, steps: Tuple[ManagedAction, ...]) -> SequenceResult:
        results: List[ActionResult] = []
        try:
            if all(isinstance(action, Stall) for action in steps):
                if self.holding is not None:
                    self.lease = self.holding.lease
                for action in steps:
                    self.check()
                    step = _Step(action)
                    try:
                        result = self._steps._submit(step, self)
                    except _Abort as error:
                        if step.attempted:
                            results.append(step.result(error.phase, error.reason))
                        raise
                    except _HeartbeatFailure as failure:
                        reason = 'Lease renewal failed: {}'.format(failure.error)
                        results.append(step.result('unknown', reason))
                        return SequenceResult('unknown', tuple(results), reason)
                    assert result is not None
                    results.append(result)
                    if not self.policy.allows(result.phase):
                        return SequenceResult(result.phase, tuple(results), result.reason, _stopped_by_policy=True)
                return SequenceResult('completed', tuple(results))
            self.check()
            self._owner._check_compatibility(timeout=self.remaining_time())
            self.check()
            state = self.request('status', _records.control_status)
            self._preparation_status = state
            self.check()
            _capabilities(steps, state)
            if len(self.actions) > 1 or isinstance(steps[0], StandStill) or self.retain_lease:
                return self._sequences._execute_shared(steps, self, state)
            self.check()
            result, observed, terminal_observed = self._steps._run_step(steps[0], self)
            if observed is not None:
                results.append(observed)
            elif result.status is not None:
                self._preparation_status = result.status
            if not terminal_observed or self.cancelled.is_set() or result.cleanup_error is not None:
                return SequenceResult(result.phase, tuple(results), result.reason, result.cleanup_error)
            if not self.policy.allows(result.phase):
                return SequenceResult(result.phase, tuple(results), result.reason,
                                      _stopped_by_policy=result.phase not in ('unknown', 'timed_out'))
            return SequenceResult('completed', tuple(results))
        except _Abort as error:
            if error.phase == 'timed_out' and not results:
                results.append(ActionResult('timed_out', reason=error.reason))
            return SequenceResult(error.phase, tuple(results), error.reason)
        except DevClientError as error:
            if error.code == 'incompatible_version':
                raise
            try:
                self.check()
            except _Abort as interrupted:
                if interrupted.phase == 'timed_out' and not results:
                    results.append(ActionResult('timed_out', reason=interrupted.reason))
                return SequenceResult(interrupted.phase, tuple(results), interrupted.reason)
            return SequenceResult('unknown', tuple(results), str(error))
        finally:
            # The lease cleanup is complete. Let a ready diagnostic reach the
            # terminal before the caller handles the returned result.
            flush_diagnostics(0.05)
