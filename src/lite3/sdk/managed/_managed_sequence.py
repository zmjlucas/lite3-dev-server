"""Coordinate a managed sequence and preserve its step and cleanup evidence."""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple, cast

from .. import _records
from .._client import DevClientError
from .._completion_poll import CompletionPoll
from ._managed_holding import _Holding
from ._managed_step import _Step, _StepRunner
from ._managed_types import (
    ActionResult, DogAction, ManagedAction, ManagedPhase, SequenceResult,
    _Abort, _HeartbeatFailure, SetAutonomous, ToggleCrawl, _capabilities,
)
from lite3.protocol.wire import ControlStatus, DogSequenceStatus

if TYPE_CHECKING:
    from ._managed_execution import _Execution


class _SequenceRunner:
    """Run ordered steps under the execution's shared lease."""

    def __init__(self, execution: _Execution, steps: _StepRunner) -> None:
        owner = execution._owner
        self._steps = steps
        self._client = owner._client
        self._request_timeout = owner._request_timeout
        self._poll_interval = owner._poll_interval

    @staticmethod
    def _batch_limit(steps: Sequence[ManagedAction], state: ControlStatus) -> int:
        if not any(isinstance(action, DogAction) for action in steps):
            return 0
        capabilities = state['dog'].get('capabilities')
        maximum = capabilities.get('max_sequence_actions') if capabilities else None
        if maximum is None or maximum < 1 or state.get('server_monotonic') is None:
            raise _Abort('fault', 'Target does not support continuous dog action sequences')
        return min(maximum, 128)

    def _stationary(self, step: _Step, execution: _Execution, after: Optional[float] = None) -> None:
        """Wait for fresh stationary feedback before a non-dog step or new start."""
        while True:
            step.check(execution)
            assert step.status is not None
            dog = step.status['dog']
            feedback = dog['feedback']
            if not step.status['lease_active'] or dog['phase'] != 'ready':
                raise _Abort('fault', 'Dog lost readiness or ownership')
            if not feedback['fresh'] or not feedback['motion_ready']:
                raise _Abort('fault', feedback['reason'] or 'Fresh dog motion feedback is required')
            sample_at = feedback.get('sample_monotonic')
            if feedback['standing'] and (after is None or (sample_at is not None and sample_at > after)):
                return
            execution.pause(self._poll_interval)
            step.status = execution.request('status', _records.control_status)

    def _ready_for_batch(self, step: _Step, execution: _Execution, continuing: bool) -> None:
        assert step.status is not None
        dog = step.status['dog']
        if dog['phase'] != 'ready':
            self._steps._prepare_dog(step, execution)
        elif continuing:
            feedback = dog['feedback']
            if (not step.status['lease_active'] or not feedback['fresh'] or
                    not feedback['motion_ready']):
                raise _Abort('fault', feedback['reason'] or 'Fresh dog motion feedback is required')
        else:
            self._stationary(step, execution)

    @staticmethod
    def _batch_evidence(step: _Step, actions: Sequence[DogAction],
                        batch_id: Optional[str], action_ids: Optional[Tuple[str, ...]]) -> DogSequenceStatus:
        assert step.status is not None
        sequence = step.status['dog'].get('sequence')
        if sequence is None or (batch_id is not None and sequence['id'] != batch_id):
            raise _Abort('unknown', 'Acknowledged dog sequence is missing or superseded')
        entries = sequence['actions']
        ids = tuple(entry['id'] for entry in entries)
        if (len(entries) != len(actions) or len(set(ids)) != len(ids) or
                (action_ids is not None and ids != action_ids)):
            raise _Abort('unknown', 'Dog sequence acknowledgement has unexpected action IDs')
        for entry, action in zip(entries, actions):
            values = _records.dog_action_parameters(action.name, action.speed, action.duration)
            if (entry['name'], entry['speed'], entry['duration']) != (
                    action.name, values['speed'], action.duration):
                raise _Abort('unknown', 'Dog sequence acknowledgement has unexpected actions')
        phases = [entry['phase'] for entry in entries]
        completed = 0
        while completed < len(phases) and phases[completed] == 'completed':
            completed += 1
        remaining = phases[completed:]
        if sequence['phase'] == 'completed':
            valid = not remaining and sequence['zeroed_at'] is not None
        else:
            valid = (bool(remaining) and remaining[0] == sequence['phase'] and
                     all(phase == 'queued' for phase in remaining[1:]) and sequence['zeroed_at'] is None)
        if not valid:
            raise _Abort('unknown', 'Dog sequence acknowledgement has inconsistent progress')
        return sequence

    @staticmethod
    def _batch_results(step: _Step, sequence: DogSequenceStatus,
                       interrupted: Optional[Tuple[ManagedPhase, str]] = None) -> List[ActionResult]:
        results: List[ActionResult] = []
        for entry in sequence['actions']:
            phase = entry['phase']
            if phase == 'queued':
                break
            if phase in ('running', 'cancelled') and interrupted is not None:
                results.append(ActionResult(interrupted[0], entry['id'], interrupted[1], step.status))
                break
            if phase == 'running':
                break
            if phase == 'fault' and entry['reason'] == 'sequence_deadline_elapsed':
                results.append(ActionResult('timed_out', entry['id'], entry['reason'], step.status))
                break
            results.append(ActionResult(cast(ManagedPhase, phase), entry['id'], entry['reason'], step.status))
        return results

    def _run_batch(self, step: _Step, execution: _Execution, actions: Sequence[DogAction],
                   continue_from: Optional[str] = None) -> List[ActionResult]:
        step.status = execution.request('status', _records.control_status)
        assert step.status is not None
        _capabilities(actions, step.status)
        previous = step.status['dog'].get('sequence')
        payload = [_records.dog_action_parameters(action.name, action.speed, action.duration)
                   for action in actions]
        server_time = step.status.get('server_monotonic')
        if server_time is None:
            raise _Abort('fault', 'Target does not expose its monotonic clock')
        execution.check()
        deadline = server_time + min(3600.0, execution.deadline - execution.monotonic())
        values: Dict[str, object] = {'actions': payload, 'deadline_monotonic': deadline}
        if continue_from is not None:
            values['continue_from'] = continue_from
        step.attempted = True
        step.status = self._steps._motion(step, execution, 'dog/action/sequence', values)
        sequence = self._batch_evidence(step, actions, None, None)
        if previous is not None and sequence['id'] == previous['id']:
            raise _Abort('unknown', 'Dog sequence submission did not acknowledge a new operation')
        batch_id = sequence['id']
        ids = tuple(entry['id'] for entry in sequence['actions'])
        step.action_id = sequence['actions'][0]['id']
        step.batch_id, step.batch_ids, step.batch_status = batch_id, ids, step.status
        step.check(execution)
        poll = CompletionPoll(execution.completion_interval)
        while sequence['phase'] == 'running':
            poll.wait(execution)
            step.check(execution)
            step.status = execution.request('status', _records.control_status)
            sequence = self._batch_evidence(step, actions, batch_id, ids)
            step.batch_status = step.status
            step.check(execution)
        return self._batch_results(step, sequence)

    def _wait_shared_stop(self, status: ControlStatus, execution: _Execution,
                          sequence_id: Optional[str], sequence_ids: Optional[Tuple[str, ...]],
                          zeroed_at: Optional[float]) -> ControlStatus:
        stop_revision = status['dog'].get('stop_revision')
        while True:
            execution.check()
            dog = status['dog']
            if dog['error'] or dog['phase'] == 'error' or status['estop']:
                raise _Abort('fault', dog['error'] or 'Dog stop recovery failed or was interrupted')
            sequence = dog.get('sequence')
            if (status['lease_active'] or
                    (stop_revision is not None and dog.get('stop_revision') != stop_revision) or
                    (sequence_id is not None and
                     (sequence is None or sequence['id'] != sequence_id or sequence['phase'] != 'completed' or
                      tuple(item['id'] for item in sequence['actions']) != sequence_ids or
                      sequence['zeroed_at'] != zeroed_at))):
                raise _Abort('unknown', 'Dog stop recovery was superseded by another controller')
            if dog['phase'] == 'disarmed':
                return status
            if dog['phase'] != 'stopping':
                raise _Abort('unknown', 'Dog stop recovery was superseded by another controller')
            execution.pause(self._poll_interval)
            status = execution.request('status', _records.control_status)

    def _execute_shared(self, actions: Sequence[ManagedAction], execution: _Execution,
                        state: ControlStatus) -> SequenceResult:
        """Run multiple steps under one scoped lease and one renewal worker."""
        limit = self._batch_limit(actions, state)
        if not execution.policy.allows('completed'):
            limit = min(limit, 1)
        results: List[ActionResult] = []
        step = _Step(actions[0])
        active_batch: Optional[Tuple[DogAction, ...]] = None
        batch_offset = 0
        outcome: Optional[SequenceResult] = None
        previous_dog = False
        last_zeroed_at: Optional[float] = None
        last_sequence_id: Optional[str] = None
        last_sequence_ids: Optional[Tuple[str, ...]] = None
        try:
            self._steps._acquire(step, execution, interrupt_release=True)
            index = 0
            while index < len(actions):
                action = actions[index]
                step = _Step(action)
                step.status = state
                step.check(execution)
                # A prior step can change posture, capability or stop state.
                step.status = execution.request('status', _records.control_status)
                _capabilities((action,), step.status)
                if isinstance(action, DogAction):
                    batch: List[DogAction] = []
                    while index < len(actions) and isinstance(actions[index], DogAction) and len(batch) < limit:
                        batch.append(cast(DogAction, actions[index]))
                        index += 1
                    active_batch = tuple(batch)
                    batch_offset = len(results)
                    server_time = step.status.get('server_monotonic') if step.status is not None else None
                    continuing = bool(previous_dog and last_sequence_id is not None and last_zeroed_at is not None
                                      and server_time is not None and 0 <= server_time - last_zeroed_at <= 2.0)
                    if previous_dog and not continuing:
                        self._stationary(step, execution, after=last_zeroed_at)
                    else:
                        self._ready_for_batch(step, execution, continuing)
                    batch_results = self._run_batch(step, execution, active_batch,
                                                    last_sequence_id if continuing else None)
                    results.extend(batch_results)
                    batch_size = len(active_batch)
                    active_batch = None
                    if not batch_results:
                        outcome = SequenceResult('unknown', tuple(results), 'Dog sequence returned no results')
                        break
                    last = batch_results[-1]
                    if last.phase != 'completed':
                        if not execution.policy.allows(last.phase):
                            outcome = SequenceResult(last.phase, tuple(results), last.reason,
                                                     _stopped_by_policy=last.phase not in ('unknown', 'timed_out'))
                            break
                        index -= batch_size - len(batch_results)
                        previous_dog = False
                        state = step.status
                        continue
                    assert step.status is not None
                    last_sequence = step.status['dog'].get('sequence')
                    assert last_sequence is not None
                    last_zeroed_at = last_sequence['zeroed_at']
                    last_sequence_id = last_sequence['id']
                    last_sequence_ids = tuple(item['id'] for item in last_sequence['actions'])
                    previous_dog = True
                    if not execution.policy.allows(last.phase):
                        outcome = SequenceResult(last.phase, tuple(results), last.reason, _stopped_by_policy=True)
                        break
                else:
                    if previous_dog:
                        self._stationary(step, execution, after=last_zeroed_at)
                    result = self._steps._submit(step, execution)
                    poll = CompletionPoll(execution.completion_interval)
                    while result is None:
                        poll.wait(execution)
                        step.check(execution)
                        result = self._steps._read(step, execution)
                    if isinstance(action, (SetAutonomous, ToggleCrawl)) and result.phase == 'completed':
                        reason = ('Crawl toggle sent; body height is not observable'
                                  if isinstance(action, ToggleCrawl)
                                  else 'Mode command sent; physical mode is not observable')
                        result = replace(result, phase='commanded_unverified', reason=reason)
                    results.append(result)
                    index += 1
                    previous_dog = False
                    if not execution.policy.allows(result.phase):
                        outcome = SequenceResult(result.phase, tuple(results), result.reason,
                                                 _stopped_by_policy=result.phase not in ('unknown', 'timed_out'))
                        break
                assert step.status is not None
                state = step.status
            if execution.retain_lease and (outcome is None or outcome.phase in
                                           ('completed', 'commanded_unverified', 'commanded_out_of_tolerance')):
                if previous_dog:
                    self._stationary(step, execution, after=last_zeroed_at)
                step.status = execution.request('status', _records.control_status)
                dog = step.status['dog']
                if (not step.status['lease_active'] or dog['phase'] != 'ready'
                        or not dog['feedback']['fresh'] or not dog['feedback']['standing']):
                    self._steps._prepare_dog(step, execution)
            if outcome is None:
                outcome = SequenceResult('completed', tuple(results))
        except _HeartbeatFailure as failure:
            outcome = self._shared_failure(step, active_batch, results, 'unknown',
                                           'Lease renewal failed: {}'.format(failure.error),
                                           outcome is not None or len(results) == len(actions))
        except _Abort as error:
            outcome = self._shared_failure(step, active_batch, results, error.phase, error.reason,
                                           outcome is not None or len(results) == len(actions))
        except DevClientError as error:
            if error.code == 'incompatible_version' and execution.token is None:
                raise
            try:
                execution.check()
            except _Abort as interrupted:
                outcome = self._shared_failure(step, active_batch, results, interrupted.phase, interrupted.reason,
                                               outcome is not None or len(results) == len(actions))
            else:
                error_phase: ManagedPhase = 'fault' if error.status in (400, 403, 409, 423) else 'unknown'
                outcome = self._shared_failure(step, active_batch, results, error_phase, str(error),
                                               outcome is not None or len(results) == len(actions))
        finally:
            execution.stop_renewal()
            try:
                if outcome is not None and outcome.phase in ('completed', 'commanded_unverified',
                                                              'commanded_out_of_tolerance'):
                    try:
                        renewal_error = execution.wait_for_renewal()
                    except _Abort as error:
                        outcome = SequenceResult(error.phase, tuple(results), error.reason)
                    else:
                        if renewal_error is not None:
                            reason = 'Lease renewal failed: {}'.format(renewal_error)
                            outcome = SequenceResult('unknown', tuple(results), reason)
            finally:
                try:
                    if execution.retain_lease and execution.token is not None:
                        with execution._owner._condition:
                            execution._owner._holding = None
                            if (not execution._owner._closed and outcome is not None
                                    and outcome.phase in ('completed', 'commanded_unverified',
                                                          'commanded_out_of_tolerance')):
                                assert execution.lease is not None
                                execution._owner._holding = _Holding(execution._owner, execution.token,
                                                                    execution.lease.sequence)
                                execution.token = None
                    if execution.token is not None:
                        try:
                            released = execution.release(reuse_interrupt=True)
                            if outcome is not None and outcome.phase != 'completed' and active_batch is not None:
                                self._reconcile_shared_batch(step, active_batch, released, results, batch_offset, outcome)
                                outcome = SequenceResult(outcome.phase, tuple(results), outcome.reason)
                            if outcome is not None and outcome.phase == 'completed':
                                released = self._wait_shared_stop(released, execution, last_sequence_id,
                                                                  last_sequence_ids, last_zeroed_at)
                                if results:
                                    results[-1] = replace(results[-1], status=released)
                                outcome = replace(outcome, results=tuple(results))
                            if outcome is not None:
                                try:
                                    execution.check()
                                except _Abort as interrupted:
                                    outcome = SequenceResult(interrupted.phase, tuple(results), interrupted.reason,
                                                             cleanup_error=outcome.cleanup_error)
                        except _Abort as error:
                            if outcome is not None and outcome.phase == 'completed':
                                outcome = self._shared_cleanup_failure(results, error.phase, error.reason)
                        except DevClientError as error:
                            interrupt_error = None
                            conflict = (error.status == 409 or
                                        (isinstance(error.__cause__, DevClientError) and error.__cause__.status == 409))
                            known_dog_stop = (conflict and step.batch_id is not None and step.status is not None and
                                              not step.status['lease_active'] and bool(results) and
                                              results[-1].phase in ('fault', 'cancelled'))
                            if conflict and execution.lease is not None:
                                execution.lease.join_interrupt()
                                interrupt_error = execution.lease.interrupt_error
                            if (conflict and outcome is not None and outcome.phase != 'completed'
                                    and active_batch is not None and step.batch_id is not None):
                                try:
                                    observed = execution.lease.interrupt_status if execution.lease is not None else None
                                    if observed is None:
                                        observed = self._client._request('status', _records.control_status,
                                                                         timeout=self._request_timeout)
                                    self._reconcile_shared_batch(step, active_batch, observed, results,
                                                                 batch_offset, outcome)
                                    outcome = SequenceResult(outcome.phase, tuple(results), outcome.reason)
                                except DevClientError:
                                    pass
                            if outcome is not None:
                                try:
                                    execution.check()
                                except _Abort as interrupted:
                                    cleanup_error = None if conflict and interrupt_error is None else str(interrupt_error or error)
                                    outcome = SequenceResult(interrupted.phase, tuple(results), interrupted.reason,
                                                             cleanup_error=cleanup_error)
                                else:
                                    if outcome.phase == 'completed':
                                        outcome = self._shared_cleanup_failure(results, 'unknown', str(interrupt_error or error))
                                    elif ((outcome._stopped_by_policy and not known_dog_stop) or not conflict or
                                          (interrupt_error is not None and interrupt_error.status != 409)):
                                        if outcome._stopped_by_policy:
                                            outcome = replace(outcome, phase='unknown', _stopped_by_policy=False,
                                                              cleanup_error=str(interrupt_error or error))
                                        else:
                                            outcome = replace(outcome, cleanup_error=str(interrupt_error or error))
                finally:
                    execution.join_workers()
        assert outcome is not None
        if len(actions) == 1 and results:
            result = results[-1]
            if outcome.phase != result.phase or outcome.cleanup_error:
                result = replace(result, phase=outcome.phase, reason=outcome.reason,
                                 cleanup_error=outcome.cleanup_error)
            outcome = replace(outcome, _single_result=result)
        return outcome

    def _shared_failure(self, step: _Step, actions: Optional[Tuple[DogAction, ...]],
                        results: List[ActionResult], phase: ManagedPhase, reason: str,
                        step_result_recorded: bool) -> SequenceResult:
        if step_result_recorded:
            return SequenceResult(phase, tuple(results), reason)
        if not step.attempted:
            return SequenceResult(phase, tuple(results), reason)
        if actions is not None and step.batch_id is not None and step.batch_status is not None:
            try:
                step.status = step.batch_status
                sequence = self._batch_evidence(step, actions, step.batch_id, step.batch_ids)
                results.extend(self._batch_results(step, sequence, (phase, reason)))
            except _Abort:
                results.append(step.result(phase, reason))
        else:
            results.append(step.result(phase, reason))
        return SequenceResult(phase, tuple(results), reason)

    def _reconcile_shared_batch(self, step: _Step, actions: Tuple[DogAction, ...],
                                observed: ControlStatus, results: List[ActionResult],
                                offset: int, outcome: SequenceResult) -> None:
        if step.batch_id is None or step.batch_ids is None:
            return
        step.status = observed
        try:
            sequence = self._batch_evidence(step, actions, step.batch_id, step.batch_ids)
        except _Abort:
            step.status = step.batch_status
            return
        reconciled = self._batch_results(step, sequence, (outcome.phase, outcome.reason or 'Execution interrupted'))
        if reconciled:
            results[offset:] = reconciled

    @staticmethod
    def _shared_cleanup_failure(results: List[ActionResult], phase: ManagedPhase, reason: str) -> SequenceResult:
        return SequenceResult(phase, tuple(results), reason, cleanup_error=reason)
