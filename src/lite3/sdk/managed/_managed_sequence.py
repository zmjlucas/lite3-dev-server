"""Coordinate a managed sequence and preserve its step and cleanup evidence."""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple, cast

from .. import _records
from .._client import DevClientError
from .._completion_poll import CompletionPoll
from ._managed_holding import _Holding
from ._managed_lease import bounded_request
from ._managed_recovery import wait_for_stop
from ._managed_step import _StepRunner
from ._step_evidence import _Step
from ._managed_types import (
    ActionResult, DogAction, ManagedAction, ManagedPhase, SequenceResult,
    _Abort, _HeartbeatFailure, _capabilities,
)
from lite3.protocol.verification import Decision, ReasonCode, balance_lost, feedback_missing, reason_code
from .._diagnostics import report_decision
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
                raise _Abort('fault', 'Dog lost readiness or ownership',
                             reason_code('fault', dog.get('stop_reason_code')))
            sample_at = feedback.get('sample_monotonic')
            if balance_lost(feedback):
                raise _Abort('fault', 'Dog lost balance', ReasonCode.DOG_UNBALANCED)
            if not execution.strict and (feedback_missing(feedback) or
                                         (after is not None and (sample_at is None or sample_at <= after))):
                sequence = dog.get('sequence')
                if after is not None and sequence and not sequence['actions'][-1].get('reason_code'):
                    report_decision('DogAction [{}/{}]'.format(execution.step_index, len(execution.actions)),
                                    Decision.WARN, 'completed', ReasonCode.FEEDBACK_UNAVAILABLE,
                                    'No new standing sample after zero velocity', status=step.status)
                return
            if not feedback['fresh'] or not feedback['motion_ready']:
                raise _Abort('fault', feedback['reason'] or 'Fresh dog motion feedback is required',
                             ReasonCode.FEEDBACK_UNAVAILABLE)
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
            if balance_lost(feedback):
                raise _Abort('fault', 'Dog lost balance', ReasonCode.DOG_UNBALANCED)
            if not step.status['lease_active']:
                raise _Abort('fault', 'Dog lost ownership')
            if not (feedback['fresh'] and feedback['motion_ready']) and (execution.strict or not feedback_missing(feedback)):
                raise _Abort('fault', feedback['reason'] or 'Fresh dog motion feedback is required',
                             ReasonCode.FEEDBACK_UNAVAILABLE)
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
            cause = reason_code(phase, entry.get('reason_code'))
            if not results and cause is None and step.reason_code == ReasonCode.FEEDBACK_UNAVAILABLE:
                cause = step.reason_code
            results.append(ActionResult(cast(ManagedPhase, phase), entry['id'], entry['reason'], step.status,
                                        reason_code=cause))
        return results

    def _run_batch(self, step: _Step, execution: _Execution, actions: Sequence[DogAction],
                   continue_from: Optional[str] = None) -> List[ActionResult]:
        step.status = execution.request('status', _records.control_status)
        assert step.status is not None
        _capabilities(actions, step.status)
        previous = step.status['dog'].get('sequence')
        if not execution.strict and feedback_missing(step.status['dog']['feedback']):
            step.reason_code = ReasonCode.FEEDBACK_UNAVAILABLE
            execution.warn_missing_feedback(step.status)
        execution.check()
        payload = [_records.dog_action_parameters(
            action.name, action.speed, action.duration, timeout=action.timeout,
            preparation_timeout=(execution._owner._preparation_timeout if index
                                 else execution.deadline - execution.monotonic()))
            for index, action in enumerate(actions)]
        values: Dict[str, object] = {'actions': payload}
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
        execution.start_action()  # The server times each entry from activation and first output.
        poll = CompletionPoll(execution.completion_interval)
        while sequence['phase'] == 'running':
            poll.wait(execution)
            try:
                step.status = execution.request('status', _records.control_status, reconcile=True)
                execution.remaining_time()
            except (_Abort, DevClientError) as error:
                if execution.stage == 'cleanup' and not execution.cancelled.is_set():
                    raise _Abort('unknown', 'Could not confirm the batch timeout: {}'.format(error)) from error
                raise
            finally:
                renewal_error = execution.lease.error if execution.lease else None
                if renewal_error is not None and renewal_error.status == 409:
                    execution.lease_revoked()
            sequence = self._batch_evidence(step, actions, batch_id, ids)
            step.batch_status = step.status
            if renewal_error is not None and (renewal_error.status != 409 or sequence['phase'] == 'running'):
                raise _HeartbeatFailure(renewal_error)
        return self._batch_results(step, sequence)

    def _execute_shared(self, actions: Sequence[ManagedAction], execution: _Execution,
                        state: ControlStatus) -> SequenceResult:
        """Run multiple steps under one scoped lease and one renewal worker."""
        limit = self._batch_limit(actions, state)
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
                if index:
                    execution.prepare()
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
                    for entry in batch_results:
                        execution.record(entry)
                    active_batch = None
                    if not batch_results:
                        outcome = SequenceResult('unknown', tuple(results), 'Dog sequence returned no results')
                        break
                    last = batch_results[-1]
                    assert step.status is not None
                    if last.phase != 'completed' and not step.status['lease_active']:
                        if execution.stage != 'cleanup':
                            execution.start_cleanup()
                        execution.lease_revoked()
                        outcome = SequenceResult(last.phase, tuple(results), last.reason, reason_code=last.reason_code)
                        try:
                            wait_for_stop(step.status, execution, step.batch_id, step.batch_ids,
                                          None, terminal_phase=last.phase)
                            renewal_error = execution.wait_for_renewal()
                            if renewal_error is not None and renewal_error.status != 409:
                                raise renewal_error
                        except _Abort as error:
                            outcome = self._shared_cleanup_failure(results, error.phase, error.reason)
                        except DevClientError as error:
                            outcome = self._shared_cleanup_failure(results, 'unknown', str(error))
                        break
                    if last.phase != 'completed':
                        outcome = SequenceResult(last.phase, tuple(results), last.reason, reason_code=last.reason_code)
                        break
                    last_sequence = step.status['dog'].get('sequence')
                    assert last_sequence is not None
                    last_zeroed_at = last_sequence['zeroed_at']
                    last_sequence_id = last_sequence['id']
                    last_sequence_ids = tuple(item['id'] for item in last_sequence['actions'])
                    previous_dog = True
                else:
                    if previous_dog:
                        self._stationary(step, execution, after=last_zeroed_at)
                    result = self._steps._await_step(step, execution).for_action(action)
                    results.append(result)
                    index += 1
                    previous_dog = False
                    allowed = execution.record(result)
                    if step.status is not None and not step.status['lease_active'] and step.operation is None:
                        execution.observe_revocation(step.status)
                        if allowed:
                            outcome = SequenceResult('fault', tuple(results), 'Control was revoked',
                                                     reason_code=ReasonCode.CONTROL_UNAVAILABLE)
                            break
                    if not allowed:
                        outcome = SequenceResult(result.phase, tuple(results), result.reason, reason_code=result.reason_code)
                        break
                assert step.status is not None
                state = step.status
            if execution.retain_lease and (outcome is None or outcome.permits_holding):
                execution.start_cleanup()
                if previous_dog:
                    self._stationary(step, execution, after=last_zeroed_at)
                step.status = execution.request('status', _records.control_status)
                dog = step.status['dog']
                if (not step.status['lease_active'] or dog['phase'] != 'ready'
                        or not dog['feedback']['fresh'] or not dog['feedback']['standing']):
                    if (step.status['lease_active'] and dog['phase'] == 'ready' and not execution.strict
                            and feedback_missing(dog['feedback'])):
                        if not previous_dog and results and results[-1].reason_code != ReasonCode.FEEDBACK_UNAVAILABLE:
                            report_decision('SetHolding', Decision.WARN, 'commanded_unverified',
                                            ReasonCode.FEEDBACK_UNAVAILABLE, 'Standing hold unconfirmed', status=step.status)
                    else:
                        self._steps._prepare_dog(step, execution)
            if outcome is None:
                outcome = SequenceResult('completed', tuple(results))
        except _HeartbeatFailure as failure:
            outcome = self._shared_failure(step, active_batch, results, 'unknown',
                                           'Lease renewal failed: {}'.format(failure.error),
                                           outcome is not None or len(results) == len(actions))
        except _Abort as error:
            step.reason_code = error.reason_code or reason_code(error.phase)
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
                step.reason_code = reason_code(error_phase, error.code)
                outcome = self._shared_failure(step, active_batch, results, error_phase, str(error),
                                               outcome is not None or len(results) == len(actions))
        except BaseException as primary:
            execution.primary_error = primary
            outcome = self._shared_failure(step, active_batch, results, 'unknown', str(primary),
                                           outcome is not None or len(results) == len(actions))
        finally:
            if execution.stage != 'cleanup':
                execution.start_cleanup()
            execution.stop_renewal()
            try:
                if outcome is not None and outcome.permits_holding:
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
                            if not execution._owner._closed and outcome is not None and outcome.permits_holding:
                                assert execution.lease is not None
                                execution._owner._holding = _Holding(execution._owner, execution.token,
                                                                    execution.lease.sequence)
                                execution.token = None
                    if execution.token is not None:
                        try:
                            released = execution.release(reuse_interrupt=True)
                            if outcome is not None and outcome.phase != 'completed' and active_batch is not None:
                                self._reconcile_shared_batch(step, active_batch, released, results, batch_offset, outcome)
                                outcome = replace(outcome, results=tuple(results))
                            if outcome is not None:
                                outcome = self._recover_release(step, execution, released, results, outcome,
                                                                last_sequence_id, last_sequence_ids, last_zeroed_at)
                                if outcome.phase not in ('cancelled', 'unknown'):
                                    try:
                                        execution.check()
                                    except _Abort as interrupted:
                                        outcome = SequenceResult(interrupted.phase, tuple(results), interrupted.reason,
                                                                 cleanup_error=outcome.cleanup_error)
                        except DevClientError as error:
                            interrupt_error = None
                            conflict = (error.status == 409 or
                                        (isinstance(error.__cause__, DevClientError) and error.__cause__.status == 409))
                            if conflict and execution.lease is not None:
                                execution.lease.join_interrupt()
                                interrupt_error = execution.lease.interrupt_error
                            if (conflict and outcome is not None and outcome.phase != 'completed'
                                    and active_batch is not None and step.batch_id is not None):
                                try:
                                    observed = execution.lease.interrupt_status if execution.lease is not None else None
                                    if observed is None:
                                        observed = bounded_request(self._client, 'status', _records.control_status,
                                                               timeout=min(self._request_timeout, max(.001,
                                                                   execution.deadline - execution.monotonic())),
                                                               retry_budget=execution.remaining_time)
                                    self._reconcile_shared_batch(step, active_batch, observed, results,
                                                                 batch_offset, outcome)
                                    outcome = replace(outcome, results=tuple(results))
                                except DevClientError:
                                    pass
                            if outcome is not None and outcome.phase == 'unknown':
                                outcome = replace(outcome, results=tuple(results), cleanup_error=str(interrupt_error or error))
                            elif (outcome is not None and outcome.phase == 'cancelled' and error.status == 409
                                  and step.action_id is not None and step.operation is not None and results
                                  and results[-1].action_id == step.action_id):
                                outcome = self._recover_release(step, execution, None, results, outcome,
                                                                last_sequence_id, last_sequence_ids, last_zeroed_at)
                                if outcome.cleanup_error is not None:
                                    outcome = replace(outcome, cleanup_error='{}. {}'.format(error, outcome.cleanup_error))
                            elif outcome is not None:
                                try:
                                    execution.check()
                                except _Abort as interrupted:
                                    outcome = SequenceResult(interrupted.phase, tuple(results), interrupted.reason,
                                                             cleanup_error=str(interrupt_error or error))
                                else:
                                    if outcome.phase == 'completed':
                                        outcome = self._shared_cleanup_failure(results, 'unknown', str(interrupt_error or error))
                                    else:
                                        outcome = replace(outcome, cleanup_error=str(interrupt_error or error))
                finally:
                    execution.join_workers()
        assert outcome is not None
        return outcome

    def _recover_release(self, step: _Step, execution: _Execution, released: Optional[ControlStatus],
                         results: List[ActionResult], outcome: SequenceResult, sequence_id: Optional[str],
                         sequence_ids: Optional[Tuple[str, ...]], zeroed_at: Optional[float]) -> SequenceResult:
        """Observe release and retain the step evidence independently of stop recovery."""
        interrupted = outcome.phase in ('cancelled', 'unknown')
        try:
            if released is None:
                released = bounded_request(self._client, 'status', _records.control_status,
                                           timeout=min(self._request_timeout, execution.remaining_time()),
                                           retry_budget=execution.remaining_time)
                execution.remaining_time()
            if outcome.phase == 'completed':
                stopped = wait_for_stop(released, execution, sequence_id, sequence_ids, zeroed_at)
            else:
                if (step.action_id is not None and step.operation is not None and results
                        and results[-1].action_id == step.action_id and outcome.phase in ('timed_out', 'cancelled', 'unknown')):
                    try:
                        self._steps._wait_for_arm_stop(step, execution, released)
                    finally:
                        results[-1] = replace(results[-1], operation=step.operation, status=released)
                stopped = wait_for_stop(released, execution)
            if results and (outcome.phase == 'completed' or step.attempted):
                results[-1] = replace(results[-1], status=stopped)
        except _Abort as error:
            if interrupted:
                return replace(outcome, results=tuple(results), cleanup_error=error.reason)
            return self._shared_cleanup_failure(results, error.phase, error.reason)
        except DevClientError as error:
            if interrupted:
                return replace(outcome, results=tuple(results), cleanup_error=str(error))
            return self._shared_cleanup_failure(results, 'unknown', str(error))
        return replace(outcome, results=tuple(results))

    def _shared_failure(self, step: _Step, actions: Optional[Tuple[DogAction, ...]],
                        results: List[ActionResult], phase: ManagedPhase, reason: str,
                        step_result_recorded: bool) -> SequenceResult:
        if step_result_recorded:
            return SequenceResult(phase, tuple(results), reason, reason_code=step.reason_code)
        if not step.attempted:
            if phase == 'timed_out':
                results.append(step.result(phase, reason))
            return SequenceResult(phase, tuple(results), reason, reason_code=step.reason_code)
        if actions is not None and step.batch_id is not None and step.batch_status is not None:
            try:
                step.status = step.batch_status
                sequence = self._batch_evidence(step, actions, step.batch_id, step.batch_ids)
                results.extend(self._batch_results(step, sequence, (phase, reason)))
            except _Abort:
                results.append(step.result(phase, reason))
        else:
            results.append(step.result(phase, reason))
        return SequenceResult(phase, tuple(results), reason, reason_code=step.reason_code)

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
