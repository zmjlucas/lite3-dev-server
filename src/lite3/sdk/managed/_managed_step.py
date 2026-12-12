"""Submit one managed step and retain its outcome and cleanup evidence."""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Dict, Mapping, Optional, Tuple, cast

from .. import _records
from .._client import DevClientError
from .._completion_poll import CompletionPoll
from .._diagnostics import report_arm_skip
from ._managed_recovery import wait_for_stop
from ._managed_lease import _Lease
from ._managed_types import (
    ActionResult, ArmAction, ArmJog, DogAction, DogPosture, ManagedAction, ManagedPhase, SetHolding, StandStill, Stall,
    _Abort, SetAdaptiveElasticity, _EnableHolding, _HeartbeatFailure, _POSTURE_PATHS, SetAutonomous, ToggleCrawl,
    _TERMINAL, _arm_parameters, _capabilities,
)
from lite3.protocol.wire import ArmHardwareOperation, ArmJoint, ArmOperation, ControlStatus

if TYPE_CHECKING:
    from ._managed_execution import _Execution


class _Step:
    def __init__(self, action: ManagedAction) -> None:
        self.action = action
        self.attempted = False
        self.action_id: Optional[str] = None
        self.status: Optional[ControlStatus] = None
        self.operation: Optional[ArmOperation] = None
        self.arm_operation_kind: Optional[str] = None
        self.batch_id: Optional[str] = None
        self.batch_ids: Optional[Tuple[str, ...]] = None
        self.batch_status: Optional[ControlStatus] = None

    def check(self, execution: '_Execution') -> None:
        execution.check()
        error = execution.lease.error if execution.lease else None
        if error is not None:
            raise _HeartbeatFailure(error)

    def result(self, phase: ManagedPhase, reason: Optional[str] = None) -> ActionResult:
        return ActionResult(phase, self.action_id, reason, self.status, self.operation)

    def dog_terminal(self) -> bool:
        if not isinstance(self.action, DogAction) or self.status is None or self.action_id is None:
            return False
        action = self.status['dog']['action']
        return action is not None and action['id'] == self.action_id and action['phase'] in _TERMINAL


class _StepRunner:
    """Run and reconcile individual actions for one reserved execution."""

    def __init__(self, execution: _Execution) -> None:
        owner = execution._owner
        self._client = owner._client
        self._owner = owner._owner
        self._poll_interval = owner._poll_interval
        self._heartbeat_interval = owner._heartbeat_interval
        self._renewal_timeout = min(owner._request_timeout, owner._cleanup_timeout)
        self._lease_policy = owner._lease_policy

    def _acquire(self, step: _Step, execution: _Execution, interrupt_release: bool = False,
                 release_on_failure: bool = True) -> None:
        if execution.holding is not None:
            holding = execution.holding.lease
            step.status = execution.request('status', _records.control_status)
            _capabilities((step.action,), step.status)
            holding.request_stop()
            holding.join()
            execution.token = holding.token
            if holding.error is not None:
                raise _HeartbeatFailure(holding.error)
            if not step.status['lease_active']:
                raise _Abort('fault', 'Holding lost its control lease')
            execution.lease = _Lease(self._client, holding.token, execution, self._heartbeat_interval,
                                     self._renewal_timeout, interrupt_release, release_on_failure)
            execution.lease.sequence = holding.sequence
            execution.lease.start()
            return
        while True:
            step.status = execution.request('status', _records.control_status)
            execution.check()
            _capabilities((step.action,), step.status)
            operation = step.status['arm'].get('hardware_operation')
            elasticity = step.status['arm'].get('elasticity_operation')
            stopping = (step.status['dog']['phase'] == 'stopping' or
                        (operation is not None and operation['phase'] in ('preflight', 'moving', 'stopping')) or
                        (elasticity is not None and elasticity['phase'] in ('preflight', 'moving', 'stopping')))
            if step.status['lease_active']:
                if self._lease_policy == 'fail':
                    raise _Abort('fault', 'Another controller holds the lease')
            elif not stopping:
                try:
                    reply = execution.request('control/acquire', _records.acquire, {'owner': self._owner})
                except DevClientError as error:
                    if error.status != 409:
                        raise
                    # A rejected acquisition created no capability. Re-read occupancy
                    # to distinguish a competing owner from stop recovery.
                else:
                    execution.token = reply['lease']
                    step.status = reply['status']
                    execution.check()
                    _capabilities((step.action,), step.status)
                    execution.lease = _Lease(self._client, execution.token, execution,
                                        self._heartbeat_interval, self._renewal_timeout,
                                        interrupt_release, release_on_failure)
                    execution.lease.start()
                    return
            execution.pause(self._poll_interval)

    def _motion(self, step: _Step, execution: _Execution, path: str,
                values: Optional[Mapping[str, object]] = None) -> ControlStatus:
        step.check(execution)
        assert execution.lease is not None
        sequence = execution.lease.sequence + 1
        try:
            body = _records.owned_request_body(path, values or {}, execution.lease.token, sequence)
        except (TypeError, ValueError) as error:
            raise _Abort('fault', str(error)) from None
        execution.lease.sequence = sequence
        try:
            return execution.request(path, _records.control_status, body)
        except DevClientError as error:
            uncertain_ack = error.status is None or 500 <= error.status < 600
            if step.attempted and uncertain_ack and not execution.cancelled.is_set():
                raise _Abort('unknown', str(error)) from error
            raise

    def _prepare_dog(self, step: _Step, execution: _Execution) -> None:
        step.status = self._motion(step, execution, 'dog/stand-up-if-not')
        while True:
            step.check(execution)
            assert step.status is not None
            _capabilities((step.action,), step.status)
            dog = step.status['dog']
            if (dog['phase'] == 'ready' and dog['actions_enabled'] and
                    dog['feedback']['fresh'] and dog['feedback']['standing']):
                return
            if dog['phase'] not in ('preparing', 'ready') or not step.status['lease_active']:
                raise _Abort('fault', 'Dog preparation lost readiness or ownership')
            execution.pause(self._poll_interval)
            step.check(execution)
            step.status = execution.request('status', _records.control_status)

    def _submit(self, step: _Step, execution: _Execution) -> Optional[ActionResult]:
        action = step.action
        assert not isinstance(action, SetHolding)  # Holding is handled before execution.
        if isinstance(action, (Stall, StandStill)):
            if isinstance(action, StandStill):
                self._prepare_dog(step, execution)
            step.check(execution)
            step.attempted = True
            execution.start_action()
            end = execution.monotonic() + min(action.duration, action.timeout)
            while True:
                step.check(execution)
                if isinstance(action, StandStill):
                    assert step.status is not None
                    dog = step.status['dog']
                    if (not step.status['lease_active'] or dog['phase'] != 'ready'
                            or not dog['feedback']['fresh'] or not dog['feedback']['standing']):
                        raise _Abort('fault', 'Dog lost standing readiness or ownership')
                remaining = end - execution.monotonic()
                if remaining <= 0:
                    if action.duration > action.timeout:
                        return step.result('timed_out', 'Managed action timeout elapsed')
                    return step.result('completed')
                execution.pause(min(self._poll_interval, remaining))
                if isinstance(action, StandStill):
                    step.status = execution.request('status', _records.control_status)
        elif isinstance(action, _EnableHolding):
            step.check(execution)
            step.attempted = True
            execution.start_action(action.timeout)
            self._prepare_dog(step, execution)
            return step.result('completed')
        elif isinstance(action, ToggleCrawl):
            assert step.status is not None
            execution.check()
            execution.start_action(action.timeout)
            previous_crawl = step.status['dog'].get('crawl_action')
            step.attempted = True
            step.status = self._motion(step, execution, 'dog/toggle-crawl')
            accepted_crawl = step.status['dog'].get('crawl_action')
            if (accepted_crawl is None or not accepted_crawl['id'] or
                    (previous_crawl is not None and accepted_crawl['id'] == previous_crawl['id'])):
                raise _Abort('unknown', 'Crawl submission did not acknowledge a new operation')
            step.action_id = accepted_crawl['id']
        elif isinstance(action, SetAutonomous):
            assert step.status is not None
            execution.check()
            execution.start_action(action.timeout)
            previous_mode = step.status['dog'].get('autonomous_action')
            step.attempted = True
            step.status = self._motion(step, execution, 'dog/set-autonomous', {'enabled': action.enabled})
            accepted_mode = step.status['dog'].get('autonomous_action')
            if (accepted_mode is None or not accepted_mode['id'] or accepted_mode['enabled'] is not action.enabled or
                    (previous_mode is not None and accepted_mode['id'] == previous_mode['id'])):
                raise _Abort('unknown', 'Autonomous mode submission did not acknowledge a new matching operation')
            step.action_id = accepted_mode['id']
        elif isinstance(action, DogPosture):
            assert step.status is not None
            execution.check()
            execution.start_action(action.timeout)
            previous_posture = step.status['dog'].get('posture_action')
            step.attempted = True
            step.status = self._motion(step, execution, _POSTURE_PATHS[action.name])
            accepted_posture = step.status['dog'].get('posture_action')
            if (accepted_posture is None or not accepted_posture['id'] or
                    accepted_posture['name'] != action.name or
                    (previous_posture is not None and accepted_posture['id'] == previous_posture['id'])):
                raise _Abort('unknown', 'Posture submission did not acknowledge a new matching operation')
            step.action_id = accepted_posture['id']
        elif isinstance(action, DogAction):
            self._prepare_dog(step, execution)
            step.status = execution.request('status', _records.control_status)
            _capabilities((action,), step.status)
            previous = step.status['dog']['action']
            values = _records.dog_action_parameters(action.name, action.speed, action.duration, timeout=action.timeout,
                                                    preparation_timeout=execution.deadline - execution.monotonic())
            step.attempted = True
            step.status = self._motion(step, execution, 'dog/action', values)
            accepted = step.status['dog']['action']
            if (accepted is None or not accepted['id'] or
                    (previous is not None and accepted['id'] == previous['id']) or
                    (accepted['name'], accepted['speed'], accepted['duration']) !=
                    (action.name, values['speed'], action.duration)):
                raise _Abort('unknown', 'Dog submission did not acknowledge a new matching action')
            step.action_id = accepted['id']
            execution.start_action()  # The server times preparation and the first dog output.
        elif isinstance(action, SetAdaptiveElasticity):
            assert step.status is not None
            execution.check()
            execution.start_action(action.timeout)
            previous_elasticity = step.status['arm'].get('elasticity_operation')
            step.arm_operation_kind = 'adaptive_elasticity'
            step.attempted = True
            step.status = self._motion(step, execution, 'arm/adaptive-elasticity', {'enabled': action.enabled})
            step.operation = step.status['arm'].get('elasticity_operation')
            elasticity_operation = step.status['arm'].get('elasticity_operation')
            if (elasticity_operation is None or elasticity_operation.get('kind') != step.arm_operation_kind or
                    elasticity_operation.get('enabled') is not action.enabled or not elasticity_operation['operation_id'] or
                    (previous_elasticity is not None and
                     elasticity_operation['operation_id'] == previous_elasticity['operation_id'])):
                raise _Abort('unknown', 'Elasticity submission did not acknowledge a new matching operation')
            step.action_id = elasticity_operation['operation_id']
        elif isinstance(action, ArmAction):
            step.check(execution)
            step.status = execution.request('status', _records.control_status)
            _capabilities((action,), step.status)
            previous_arm = step.status['arm'].get('hardware_operation')
            step.arm_operation_kind = 'hardware_targets'
            parameters = _arm_parameters(action)
            parameters['completion_frequency'] = execution.completion_frequency
            targets = cast(Dict[ArmJoint, float], parameters['targets'])
            step.attempted = True
            step.status = self._motion(step, execution, 'arm/action', parameters)
            step.operation = step.status['arm'].get('hardware_operation')
            operation = step.operation
            if (step.status['arm']['simulated'] or operation is None or
                    operation.get('kind') != step.arm_operation_kind or not operation['operation_id'] or
                    (previous_arm is not None and operation['operation_id'] == previous_arm['operation_id'])):
                raise _Abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            if operation.get('kind') == 'hardware_targets':
                hardware = cast(ArmHardwareOperation, operation)
                if hardware['requested_targets'] != targets or hardware['interpolation'] != action.interpolation:
                    raise _Abort('unknown', 'Arm submission acknowledged different targets')
            else:
                raise _Abort('unknown', 'Arm submission acknowledged an incompatible operation')
            step.action_id = operation['operation_id']
        else:
            step.check(execution)
            step.status = execution.request('status', _records.control_status)
            _capabilities((action,), step.status)
            previous_arm = step.status['arm'].get('hardware_operation')
            step.arm_operation_kind = 'hardware_targets'
            parameters = _arm_parameters(action)
            parameters['completion_frequency'] = execution.completion_frequency
            delta, speed = cast(float, parameters['delta']), cast(float, parameters['speed'])
            step.attempted = True
            step.status = self._motion(step, execution, 'arm/jog', parameters)
            step.operation = step.status['arm'].get('hardware_operation')
            operation = step.operation
            if (step.status['arm']['simulated'] or operation is None or
                    operation.get('kind') != step.arm_operation_kind or not operation['operation_id'] or
                    (previous_arm is not None and operation['operation_id'] == previous_arm['operation_id'])):
                raise _Abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            hardware = cast(ArmHardwareOperation, operation)
            if ((hardware.get('joint'), hardware.get('delta_deg'), hardware.get('speed_deg_s')) !=
                    (action.joint, delta, speed)):
                raise _Abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            step.action_id = operation['operation_id']
        return self._observed(step, execution)

    def _observed(self, step: _Step, execution: _Execution) -> Optional[ActionResult]:
        execution.check()
        if isinstance(step.action, (ArmAction, ArmJog)) and step.operation is not None:
            hardware = cast(ArmHardwareOperation, step.operation)
            if hardware.get('timeout_s') != step.action.timeout:
                raise _Abort('unknown', 'Arm operation acknowledged a different timeout')
            if hardware.get('action_started') and execution.stage == 'preparation':
                execution.start_action()  # The gateway owns the deadline and its final T105 read.
        return self._terminal(step)

    @staticmethod
    def _terminal(step: _Step) -> Optional[ActionResult]:
        phase: str
        if isinstance(step.action, ToggleCrawl):
            crawl = step.status['dog'].get('crawl_action') if step.status is not None else None
            if crawl is None or crawl['id'] != step.action_id:
                raise _Abort('unknown', 'Acknowledged crawl operation is missing or superseded')
            phase, reason = crawl['phase'], crawl['reason']
        elif isinstance(step.action, SetAutonomous):
            mode = step.status['dog'].get('autonomous_action') if step.status is not None else None
            if mode is None or mode['id'] != step.action_id or mode['enabled'] is not step.action.enabled:
                raise _Abort('unknown', 'Acknowledged autonomous mode operation is missing or changed')
            phase, reason = mode['phase'], mode['reason']
        elif isinstance(step.action, DogPosture):
            posture = step.status['dog'].get('posture_action') if step.status is not None else None
            if posture is None or posture['id'] != step.action_id:
                raise _Abort('unknown', 'Acknowledged posture operation is missing or superseded')
            phase, reason = posture['phase'], posture['reason']
        elif isinstance(step.action, DogAction):
            action = step.status['dog']['action'] if step.status is not None else None
            if action is None or action['id'] != step.action_id:
                raise _Abort('unknown', 'Acknowledged dog action is missing or superseded')
            phase, reason = action['phase'], action['reason']
        else:
            operation = step.operation
            if operation is None or operation['operation_id'] != step.action_id:
                raise _Abort('unknown', 'Acknowledged arm operation is missing or superseded')
            if operation.get('kind') != step.arm_operation_kind:
                raise _Abort('unknown', 'Acknowledged arm operation changed kind')
            if isinstance(step.action, SetAdaptiveElasticity) and operation.get('enabled') is not step.action.enabled:
                raise _Abort('unknown', 'Acknowledged elasticity operation changed mode')
            phase, reason = operation['phase'], operation['reason']
            if isinstance(step.action, (ArmAction, ArmJog)) and operation.get('kind') == 'hardware_targets':
                hardware = cast(ArmHardwareOperation, operation)
                parameters = _arm_parameters(step.action)
                if hardware['tolerance_deg'] != parameters['tolerance']:
                    raise _Abort('unknown', 'Arm operation acknowledged a different tolerance')
                if isinstance(step.action, ArmAction):
                    requested = cast(Dict[ArmJoint, float], parameters['targets'])
                    if (hardware['requested_targets'] != requested or
                            hardware['interpolation'] != step.action.interpolation):
                        raise _Abort('unknown', 'Arm operation acknowledged different targets')
                else:
                    if ((hardware.get('joint'), hardware.get('delta_deg'), hardware.get('speed_deg_s')) !=
                            (step.action.joint, parameters['delta'], parameters['speed'])):
                        raise _Abort('unknown', 'Arm operation acknowledged a different jog')
                if phase == 'completed':
                    # Protocol validation checks all five joints against the recorded final goal.
                    report_arm_skip(hardware)
        if phase in _TERMINAL:
            return step.result(cast(ManagedPhase, phase), reason)
        return None

    def _read(self, step: _Step, execution: _Execution, *, reconcile: bool = False) -> Optional[ActionResult]:
        if isinstance(step.action, (DogAction, DogPosture, SetAutonomous, ToggleCrawl)):
            step.status = execution.request('status', _records.control_status, reconcile=reconcile)
        else:
            step.operation = execution.request('arm/operation', _records.arm_operation,
                                               {'id': step.action_id}, reconcile=reconcile)
        return self._observed(step, execution)

    def _reconcile(self, step: _Step, execution: _Execution, error: DevClientError) -> ActionResult:
        if error.status == 409 and step.action_id is not None:
            result = self._read(step, execution, reconcile=True)
            if result is not None:
                return result
        raise _Abort('unknown', 'Lease renewal failed: {}'.format(error))

    def _perform(self, step: _Step, execution: _Execution) -> ActionResult:
        self._acquire(step, execution, interrupt_release=True, release_on_failure=False)
        return self._await_step(step, execution)

    def _await_step(self, step: _Step, execution: _Execution) -> ActionResult:
        result = self._submit(step, execution)
        poll = CompletionPoll(execution.completion_interval)
        while result is None:
            poll.interval = (min(self._poll_interval, execution.completion_interval,
                                 execution._owner._preparation_timeout / 4)
                             if execution.stage == 'preparation' else execution.completion_interval)
            poll.wait(execution)
            step.check(execution)
            result = self._read(step, execution)
        return result

    def _wait_for_arm_stop(self, step: _Step, execution: _Execution, released: ControlStatus) -> None:
        """Retain each matching observation through the terminal operation or cleanup failure."""
        operation: Optional[ArmOperation] = (released['arm'].get('elasticity_operation')
                                             if isinstance(step.action, SetAdaptiveElasticity)
                                             else released['arm'].get('hardware_operation'))
        while True:
            if operation is not None and operation['operation_id'] == step.action_id:
                if operation.get('kind') != step.arm_operation_kind:
                    raise _Abort('unknown', 'Arm stop recovery observed a different operation kind')
                step.operation = operation
                if operation['phase'] in _TERMINAL:
                    return
            operation = execution.poll_cleanup('arm/operation', _records.arm_operation, {'id': step.action_id})
            if operation['operation_id'] != step.action_id:
                raise _Abort('unknown', 'Arm stop recovery lost the acknowledged operation')

    def _wait_dog_stop(self, step: _Step, execution: _Execution,
                       result: ActionResult) -> ActionResult:
        """A timed terminal record can precede the server's stop writer."""
        while result.phase in ('completed', 'timed_out'):
            execution.check()
            assert step.status is not None
            if isinstance(step.action, (DogPosture, SetAutonomous, ToggleCrawl)):
                observed = self._terminal(step)
                if observed is None:
                    raise _Abort('unknown', 'Completed dog operation lost its terminal state')
                result = observed
                if result.phase != 'completed':
                    return result
            dog = step.status['dog']
            if dog['error'] or dog['phase'] == 'error' or step.status['estop']:
                raise _Abort('fault', dog['error'] or 'Dog stop recovery failed or was interrupted')
            if dog['phase'] == 'disarmed':
                return result
            if dog['phase'] != 'stopping':
                raise _Abort('unknown', 'Dog stop recovery was superseded by another controller')
            execution.pause(self._poll_interval)
            terminal = self._read(step, execution)
            if terminal is None:
                raise _Abort('unknown', 'Completed dog action lost its terminal state')
            result = terminal
        return result

    def _run_step(self, action: ManagedAction, execution: _Execution) -> Tuple[ActionResult, Optional[ActionResult], bool]:
        step = _Step(action)
        result: Optional[ActionResult] = None
        observed: Optional[ActionResult] = None
        terminal_observed = False
        try:
            try:
                result = self._perform(step, execution)
            except _HeartbeatFailure as failure:
                result = self._reconcile(step, execution, failure.error)
            observed = result
            terminal_observed = True
            execution.start_cleanup()
            # Join before accepting completion, so a late renewal failure cannot
            # leak into another step or silently permit continuation.
            execution.stop_renewal()
            error = execution.wait_for_renewal()
            if error is not None:
                if result.phase in ('completed', 'timed_out'):
                    result = self._reconcile(step, execution, error)
                else:
                    raise _Abort('unknown', 'Lease renewal failed: {}'.format(error))
            if isinstance(action, DogAction) and result.phase in ('completed', 'timed_out'):
                try:
                    result = self._wait_dog_stop(step, execution, result)
                except _Abort as error:
                    result = replace(step.result(error.phase, error.reason), cleanup_error=error.reason)
                except DevClientError as error:
                    try:
                        execution.check()
                    except _Abort as interrupted:
                        result = replace(step.result(interrupted.phase, interrupted.reason), cleanup_error=str(error))
                    else:
                        result = replace(step.result('unknown', str(error)), cleanup_error=str(error))
            if result.cleanup_error is None:
                execution.check()
        except _Abort as error:
            terminal_observed = False
            result = step.result(error.phase, error.reason)
        except DevClientError as error:
            if error.code == 'incompatible_version' and execution.token is None:
                raise
            terminal_observed = False
            try:
                execution.check()
            except _Abort as interrupted:
                result = step.result(interrupted.phase, interrupted.reason)
            else:
                phase: ManagedPhase = 'fault' if error.status in (400, 403, 409, 423) else 'unknown'
                result = step.result(phase, str(error))
        finally:
            if execution.stage != 'cleanup':
                execution.start_cleanup()
            if observed is None and (step.attempted or (result and result.phase == 'timed_out')):
                observed = result
            execution.stop_renewal()
            try:
                if execution.token is not None and not step.dog_terminal():
                    try:
                        released = execution.release(reuse_interrupt=True)
                        released_operation = (released['arm'].get('elasticity_operation')
                                              if isinstance(action, SetAdaptiveElasticity)
                                              else released['arm'].get('hardware_operation'))
                        if (result is not None and observed is not None and released_operation is not None
                                and step.arm_operation_kind == released_operation.get('kind')
                                and step.action_id == released_operation['operation_id']
                                and released_operation['phase'] in _TERMINAL):
                            # Keep the acknowledged terminal evidence even if the following dog stop fails.
                            result = replace(result, status=released, operation=released_operation)
                            observed = replace(observed, status=released, operation=released_operation)
                        if isinstance(action, (DogPosture, SetAutonomous, ToggleCrawl)):
                            step.status = released
                        if (result is not None and result.phase == 'completed'
                                and isinstance(action, (DogPosture, SetAutonomous, ToggleCrawl))):
                            step.status = released
                            result = replace(result, status=released)
                            try:
                                result = self._wait_dog_stop(step, execution, result)
                            except _Abort as error:
                                result = replace(step.result(error.phase, error.reason), cleanup_error=error.reason)
                        if result is not None and (result.phase == 'timed_out' or
                                                   isinstance(action, (ArmAction, ArmJog, SetAdaptiveElasticity))):
                            try:
                                released = wait_for_stop(released, execution)
                                result = replace(result, status=released)
                            except _Abort as error:
                                result = replace(result, phase=error.phase, reason=error.reason, cleanup_error=error.reason)
                        if result is not None and result.phase in ('cancelled', 'timed_out', 'fault', 'unknown'):
                            operation = released['arm'].get('hardware_operation')
                            if operation is None or operation['operation_id'] != step.action_id:
                                operation = result.operation
                            evidence = step.status if isinstance(action, (DogPosture, SetAutonomous, ToggleCrawl)) else released
                            result = replace(result, status=evidence, operation=operation)
                            if (result.phase in ('timed_out', 'cancelled') and step.operation is not None and step.action_id
                                    and not result.cleanup_error):
                                try:
                                    self._wait_for_arm_stop(step, execution, released)
                                except _Abort as aborted:
                                    result = replace(result, cleanup_error=aborted.reason)
                                finally:
                                    result = replace(result, status=released, operation=step.operation)
                    except DevClientError as error:
                        cleanup_interruption: Optional[_Abort] = None
                        if result is not None:
                            try:
                                execution.check()
                            except _Abort as failure:
                                cleanup_interruption = failure
                        if cleanup_interruption is not None and result is not None:
                            result = replace(result, phase=cleanup_interruption.phase, reason=cleanup_interruption.reason,
                                             cleanup_error=(None if error.status == 409 and
                                                            cleanup_interruption.phase == 'cancelled' else str(error)))
                        elif (result is not None and result.phase == 'completed' and
                                isinstance(action, (DogPosture, SetAutonomous, ToggleCrawl)) and error.status == 409):
                            # The lease may have expired or been superseded during cleanup.
                            # Observe the acknowledged operation and stop state before success.
                            try:
                                step.status = execution.request('status', _records.control_status)
                                result = self._wait_dog_stop(step, execution, result)
                            except _Abort as aborted:
                                result = replace(step.result(aborted.phase, aborted.reason), cleanup_error=str(error))
                            except DevClientError as observation_error:
                                result = replace(result, phase='unknown', reason=str(observation_error),
                                                 cleanup_error=str(error))
                        elif result is not None:
                            result = replace(result, cleanup_error=str(error),
                                             phase='unknown' if result.phase in ('completed', 'commanded_unverified',
                                                                                 'failed')
                                             else result.phase)
            finally:
                execution.join_workers()
        assert result is not None
        try:
            execution.check()
        except _Abort as error:
            terminal_observed = False
            cleanup_error = result.cleanup_error or (error.reason if error.phase == 'timed_out' else None)
            result = replace(result, phase=error.phase, reason=error.reason, cleanup_error=cleanup_error)
        if (result.phase == 'completed' and isinstance(action, (SetAutonomous, ToggleCrawl))
                and result.status is not None):
            result = replace(result, phase='commanded_unverified',
                             reason=('Crawl toggle sent; body height is not observable' if isinstance(action, ToggleCrawl)
                                     else 'Mode command sent; physical mode is not observable'))
        if (observed is None or result.phase == 'completed'
                or (result.cleanup_error is None and result.phase == observed.phase)):
            return result, result if observed is not None else None, terminal_observed
        if (observed.phase == 'completed' and isinstance(action, (SetAutonomous, ToggleCrawl))
                and observed.status is not None):
            observed = replace(observed, phase='commanded_unverified',
                               reason=('Crawl toggle sent; body height is not observable' if isinstance(action, ToggleCrawl)
                                       else 'Mode command sent; physical mode is not observable'))
        return result, observed, terminal_observed
