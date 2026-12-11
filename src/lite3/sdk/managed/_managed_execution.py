"""Own reservation, deadlines, lease lifetime and outcomes for one managed run."""
from __future__ import annotations

from dataclasses import replace
import threading
from typing import TYPE_CHECKING, Callable, List, Mapping, Optional, Tuple, TypeVar

from .. import _records
from .._client import DevClientError
from .._defaults import get_default_completion_frequency
from .._logging import flush_diagnostics
from ._managed_lease import _Lease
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


class _Execution:
    """Own one reserved execution and the lease and workers created for it."""

    def __init__(self, owner: 'ManagedClient', actions: Tuple[ManagedAction, ...], timeout: float,
                 monotonic: Callable[[], float], policy: _Policy) -> None:
        self._owner = owner
        self.actions = actions
        self.monotonic = monotonic
        self.policy = policy
        self.completion_frequency = get_default_completion_frequency()
        self.completion_interval: float = (1.0 / self.completion_frequency if owner._completion_poll_override is None
                                           else owner._completion_poll_override)
        self.deadline: float = self.monotonic() + timeout
        self.cancelled = threading.Event()
        self.token: Optional[str] = None
        self.lease: Optional['_Lease'] = None
        self.holding: Optional['_Holding'] = owner._holding
        self.retain_lease: bool = self.holding is not None or isinstance(actions[0], _EnableHolding)
        self._steps = _StepRunner(self)
        self._sequences = _SequenceRunner(self, self._steps)

    def run(self) -> SequenceResult:
        try:
            if (not all(isinstance(action, Stall) for action in self.actions)
                    and not self.cancelled.is_set() and self.monotonic() < self.deadline):
                try:
                    self._owner._check_compatibility(
                        timeout=min(self._owner._request_timeout, max(.001, self.deadline - self.monotonic())))
                except DevClientError as error:
                    if error.code == 'incompatible_version':
                        raise
                    try:
                        self.check()
                    except _Abort as interrupted:
                        return SequenceResult(interrupted.phase, (), interrupted.reason)
                    finally:
                        flush_diagnostics(0.05)
                    return SequenceResult('unknown', (), str(error))
            result = self._execute()
            if len(self.actions) == 1 and isinstance(self.actions[0], Stall):
                stall_result = result.results[-1] if result.results else ActionResult(result.phase, reason=result.reason)
                result = replace(result, _single_result=stall_result)
            if self.holding is not None and result.phase not in ('completed', 'commanded_unverified',
                                                                  'commanded_out_of_tolerance'):
                with self._owner._condition:
                    if self._owner._holding is self.holding:
                        try:
                            self._owner._release_holding()
                        except DevClientError as error:
                            if error.status != 409:
                                single = result._single_result
                                if single is not None:
                                    single = replace(single, cleanup_error=str(error))
                                result = replace(result, cleanup_error=str(error), _single_result=single)
            return result
        finally:
            self.abandon()

    def cancel(self) -> None:
        self.cancelled.set()

    def abandon(self) -> None:
        self._owner._end(self)

    def stop_renewal(self) -> None:
        if self.lease is not None:
            self.lease.request_stop()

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
            return self._owner._client._request('control/release', _records.control_status,
                                               {'lease': self.token}, timeout=self._owner._request_timeout)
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
        if self.monotonic() >= self.deadline:
            raise _Abort('timed_out', 'Managed execution deadline elapsed')

    def pause(self, interval: float) -> None:
        self.check()
        self.cancelled.wait(min(interval, max(0.0, self.deadline - self.monotonic())))
        self.check()

    def request(self, path: str, validate: Callable[[object], _Response],
                 body: Optional[Mapping[str, object]] = None) -> _Response:
        self.check()
        remaining = self.deadline - self.monotonic()
        return self._owner._client._request(path, validate, body,
                                            timeout=min(self._owner._request_timeout, max(0.001, remaining)))

    def _execute(self) -> SequenceResult:
        steps = self.actions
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
            state = self.request('status', _records.control_status)
            self.check()
            _capabilities(steps, state)
            if len(steps) > 1 or isinstance(steps[0], StandStill) or self.retain_lease:
                return self._sequences._execute_shared(steps, self, state)
            for action in steps:
                self.check()
                result, observed, terminal_observed = self._steps._run_step(action, self)
                if observed is not None:
                    results.append(observed)
                if (not terminal_observed or self.cancelled.is_set() or result.cleanup_error is not None or
                        not self.policy.allows(result.phase)):
                    return SequenceResult(result.phase, tuple(results), result.reason, result.cleanup_error,
                                          _single_result=result,
                                          _stopped_by_policy=(terminal_observed and not self.cancelled.is_set() and
                                                              result.cleanup_error is None and
                                                              not self.policy.allows(result.phase) and
                                                              result.phase not in ('unknown', 'timed_out')))
            return SequenceResult('completed', tuple(results))
        except _Abort as error:
            return SequenceResult(error.phase, tuple(results), error.reason)
        except DevClientError as error:
            if error.code == 'incompatible_version':
                raise
            try:
                self.check()
            except _Abort as interrupted:
                return SequenceResult(interrupted.phase, tuple(results), interrupted.reason)
            return SequenceResult('unknown', tuple(results), str(error))
        finally:
            # The lease cleanup is complete. Let a ready diagnostic reach the
            # terminal before the caller handles the returned result.
            flush_diagnostics(0.05)
