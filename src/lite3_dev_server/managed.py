"""Opt-in, bounded action execution over the v1 HTTP transport.

Each step has a private lease and a renewal worker. Motion is submitted once;
uncertain results end execution. Software completion retains server evidence
about simulation, observations and unverified physical stopping.
"""
from dataclasses import dataclass, replace
import math
import threading
import time
from types import TracebackType
from typing import Callable, Dict, List, Literal, Mapping, Optional, Sequence, Tuple, Type, TypeVar, Union, cast

from . import _responses
from .api import ArmDiagnosticOperation, ArmHardwareOperation, ArmJoint, ArmOperation, CameraKind, ControlStatus, DogActionName, DogPostureName, SimulatedArmOperation
from .camera import CameraClient, CameraFrame
from .client import DevClient, DevClientError
from .validation import _validate_parameters, validate_arm_jog, validate_dog_action


ManagedPhase = Literal['completed', 'cancelled', 'fault', 'timed_out', 'unknown', 'commanded_unverified']
LeasePolicy = Literal['fail', 'wait']
SequencePolicy = Literal['completed_only']
_Response = TypeVar('_Response')
_TERMINAL = ('completed', 'cancelled', 'fault', 'commanded_unverified')
_POSTURE_PATHS = {'standUp': 'dog/stand-up', 'standUpIfNot': 'dog/stand-up-if-not',
                  'lieDown': 'dog/lie-down', 'lieDownIfNot': 'dog/lie-down-if-not'}


@dataclass(frozen=True)
class DogAction:
    """Timed translation (m/s) or turn (rad/s), with a positive speed."""

    name: DogActionName
    speed: float = 0.1
    duration: float = 1.0


@dataclass(frozen=True)
class DogPosture:
    """Strict or conditional posture operation, also usable in run_sequence."""

    name: DogPostureName


@dataclass(frozen=True)
class ArmJog:
    """Relative joint degrees and requested degrees per second."""

    joint: ArmJoint
    delta: float
    speed: float = 1.0
    acceleration: Optional[float] = None


@dataclass(frozen=True)
class ArmAction:
    """Absolute joint targets and a requested duration in seconds."""

    targets: Mapping[ArmJoint, float]
    duration: float
    speed: Optional[float] = None
    acceleration: Optional[float] = None


ManagedAction = Union[DogAction, DogPosture, ArmJog, ArmAction]


@dataclass(frozen=True)
class ActionResult:
    """Outcome with unchanged server evidence; physical stop stays unverified."""

    phase: ManagedPhase
    action_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[ControlStatus] = None
    operation: Optional[ArmOperation] = None
    cleanup_error: Optional[str] = None


@dataclass(frozen=True)
class SequenceResult:
    """Attempted steps in order; capability preflight failures have no steps."""

    phase: ManagedPhase
    results: Tuple[ActionResult, ...] = ()
    reason: Optional[str] = None


class _Abort(Exception):
    def __init__(self, phase: ManagedPhase, reason: str) -> None:
        self.phase = phase
        self.reason = reason


class _HeartbeatFailure(Exception):
    def __init__(self, error: DevClientError) -> None:
        self.error = error


def _number(value: float, name: str, maximum: Optional[float] = None) -> None:
    valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    try:
        valid = valid and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or value <= 0 or (maximum is not None and value > maximum):
        raise ValueError('{} is outside the permitted finite range'.format(name))


def _validate(action: ManagedAction) -> None:
    if isinstance(action, DogAction):
        validate_dog_action(action.name, action.speed, action.duration)
    elif isinstance(action, DogPosture):
        if action.name not in _POSTURE_PATHS:
            raise ValueError('Unsupported dog posture operation')
    elif isinstance(action, ArmJog):
        validate_arm_jog(action.joint, action.delta, action.speed)
        if action.acceleration is not None:
            _number(action.acceleration, 'acceleration')
    elif isinstance(action, ArmAction):
        if not isinstance(action.targets, Mapping):
            raise ValueError('Arm action targets must be a mapping')
        _validate_parameters('arm/action', dict(_arm_options(action), targets=dict(action.targets),
                                                duration=action.duration))
    else:
        raise ValueError('Expected a DogAction, DogPosture, ArmJog or ArmAction')


def _arm_options(action: Union[ArmJog, ArmAction]) -> Dict[str, float]:
    options: Dict[str, float] = {}
    if isinstance(action, ArmAction) and action.speed is not None:
        options['speed'] = action.speed
    if action.acceleration is not None:
        options['acceleration'] = action.acceleration
    return options


def _available(state: ControlStatus) -> None:
    if state['mode'] != 'hardware':
        raise _Abort('fault', 'Target control mode does not permit actions')
    if state['estop'] or state['dog']['error']:
        raise _Abort('fault', 'Control is latched; explicit caller reset is required')


def _capabilities(actions: Sequence[ManagedAction], state: ControlStatus) -> None:
    _available(state)
    positions = dict(state['arm']['position_deg'] or {})
    initialized = state['arm'].get('targets_initialized') is not False
    for action in actions:
        if isinstance(action, (DogAction, DogPosture)):
            if not state['dog']['motion_enabled']:
                raise _Abort('fault', 'Dog output is disabled on this target')
            if isinstance(action, DogPosture):
                if 'posture_action' not in state['dog']:
                    raise _Abort('fault', 'Target does not support posture operations')
                continue
            axis: Literal['vx', 'yaw'] = 'vx' if action.name in ('forward', 'backward') else 'yaw'
            if action.speed > state['dog']['limits'][axis]:
                raise _Abort('fault', 'Dog speed exceeds the target capability')
        else:
            arm = state['arm']
            if not arm['motion_enabled']:
                raise _Abort('fault', arm['reason'] or 'Arm motion is disabled on this target')
            if isinstance(action, ArmAction):
                if arm['simulated']:
                    positions.update(action.targets)
                else:
                    caps = arm.get('capabilities')
                    if caps is None or 'max_delta_deg' in caps:
                        raise _Abort('fault', 'Arm target actions are unavailable on this target')
                    if any(joint not in caps['joints'] for joint in action.targets):
                        raise _Abort('fault', 'Arm joint is unavailable on this target')
                    if not initialized and set(action.targets) != set('bsewh'):
                        raise _Abort('fault', 'Set all five joint targets with arm/action first')
                    initialized = True
                continue
            if arm['simulated']:
                if action.joint not in positions:
                    raise _Abort('fault', 'Simulated arm target is unavailable')
                positions[action.joint] += action.delta
                if not math.isfinite(positions[action.joint]):
                    raise _Abort('fault', 'Simulated arm target must be finite')
            else:
                caps = arm.get('capabilities')
                if caps is None:
                    raise _Abort('fault', 'Arm capabilities are unavailable')
                if not initialized:
                    raise _Abort('fault', 'Set all five joint targets with arm/action first')
                try:
                    validate_arm_jog(action.joint, action.delta, action.speed, capabilities=caps)
                except ValueError as error:
                    raise _Abort('fault', str(error)) from None


class _Execution:
    def __init__(self, timeout: float) -> None:
        self.deadline = time.monotonic() + timeout
        self.cancelled = threading.Event()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise _Abort('cancelled', 'Managed execution was cancelled')
        if time.monotonic() >= self.deadline:
            raise _Abort('timed_out', 'Managed execution deadline elapsed')

    def pause(self, interval: float) -> None:
        self.check()
        self.cancelled.wait(min(interval, max(0.0, self.deadline - time.monotonic())))
        self.check()


class _Lease:
    """One immutable capability; worker lifetime ends before cleanup or reacquisition."""

    def __init__(self, client: DevClient, token: str, execution: _Execution,
                 interval: float, request_timeout: float) -> None:
        self.token = token
        self.sequence = 0
        self._client = client
        self._execution = execution
        self._interval = interval
        self._request_timeout = request_timeout
        self._stop = threading.Event()
        self._error_lock = threading.Lock()
        self._error: Optional[DevClientError] = None
        self._thread = threading.Thread(target=self._renew, name='lite3-managed-renewal', daemon=True)
        self._thread.start()

    @property
    def error(self) -> Optional[DevClientError]:
        with self._error_lock:
            return self._error

    def _renew(self) -> None:
        while not self._stop.wait(self._interval):
            remaining = self._execution.deadline - time.monotonic()
            if remaining <= 0 or self._execution.cancelled.is_set():
                return
            try:
                self._client._request('control/heartbeat', _responses.control_status,
                                      {'lease': self.token}, timeout=min(self._request_timeout, remaining))
            except DevClientError as error:
                with self._error_lock:
                    self._error = error
                return

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()


class _Step:
    def __init__(self, action: ManagedAction) -> None:
        self.action = action
        self.token: Optional[str] = None
        self.lease: Optional[_Lease] = None
        self.action_id: Optional[str] = None
        self.status: Optional[ControlStatus] = None
        self.operation: Optional[ArmOperation] = None

    def check(self, execution: _Execution) -> None:
        execution.check()
        error = self.lease.error if self.lease else None
        if error is not None:
            raise _HeartbeatFailure(error)

    def result(self, phase: ManagedPhase, reason: Optional[str] = None) -> ActionResult:
        return ActionResult(phase, self.action_id, reason, self.status, self.operation)

    def dog_terminal(self) -> bool:
        if not isinstance(self.action, DogAction) or self.status is None or self.action_id is None:
            return False
        action = self.status['dog']['action']
        return action is not None and action['id'] == self.action_id and action['phase'] in _TERMINAL


class ManagedClient:
    """Run explicitly requested actions with bounded preparation, renewal and cleanup.

    `run_sequence` requires policy='completed_only'. Each step gets a fresh lease.
    lease_policy='fail' rejects another owner; 'wait' waits within the call deadline.
    cancel() signals the current call, and close() waits for its scoped cleanup.
    Use one active call per client. A new explicit call can start a new execution;
    an interrupted call never resumes itself.
    """

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk',
                 request_timeout: float = 0.5, poll_interval: float = 0.05,
                 heartbeat_interval: float = 0.4, lease_policy: LeasePolicy = 'fail') -> None:
        if (not isinstance(owner, str) or not owner.strip() or len(owner) > 80 or
                any(ord(char) < 32 for char in owner)):
            raise ValueError('owner must be a short nonempty label')
        _number(request_timeout, 'request_timeout', 1.0)
        _number(poll_interval, 'poll_interval', 0.5)
        _number(heartbeat_interval, 'heartbeat_interval', 0.5)
        if lease_policy not in ('fail', 'wait'):
            raise ValueError('lease_policy must be fail or wait')
        self._client = DevClient(url, timeout=request_timeout)
        self._camera = CameraClient(url)
        self._url = url
        self._owner = owner
        self._request_timeout = request_timeout
        self._poll_interval = poll_interval
        self._heartbeat_interval = heartbeat_interval
        self._lease_policy = lease_policy
        self._condition = threading.Condition()
        self._active: Optional[_Execution] = None
        self._camera_active = 0
        self._closed = False

    def _request(self, execution: _Execution, path: str,
                 validate: Callable[[object], _Response],
                 body: Optional[Mapping[str, object]] = None) -> _Response:
        execution.check()
        remaining = execution.deadline - time.monotonic()
        try:
            return self._client._request(path, validate, body,
                                         timeout=min(self._request_timeout, max(0.001, remaining)))
        except DevClientError as error:
            message = (
                '{}\n\nIf you are using a Hotspot with usb connection, '
                'create a SSH tunnel first using:\n'
                'lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 '
                '--existing-only --url-only --local-port 18080\n'
                'and replace {} with `http://127.0.0.1:18080`.'.format(error, self._url)
            )
            raise DevClientError(message, error.status, error.code) from None

    def run(self, action: ManagedAction, *, timeout: float = 30.0) -> ActionResult:
        """Prepare, submit once and await one action; timeout includes preparation."""
        result = self.run_sequence((action,), policy='completed_only', timeout=timeout)
        if result.results:
            return result.results[-1]
        return ActionResult(result.phase, reason=result.reason)

    def get_camera_frame(self, kind: CameraKind, *, timeout: float = 10.0) -> CameraFrame:
        """Read a named camera; selection is shared with every camera viewer."""
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
            self._camera_active += 1
        try:
            return self._camera.get_frame(kind, timeout=timeout)
        finally:
            with self._condition:
                self._camera_active -= 1
                self._condition.notify_all()

    def standUp(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('standUp'), timeout=timeout)

    def standUpIfNot(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('standUpIfNot'), timeout=timeout)

    def lieDown(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('lieDown'), timeout=timeout)

    def lieDownIfNot(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('lieDownIfNot'), timeout=timeout)

    def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy,
                     timeout: float = 60.0) -> SequenceResult:
        """Validate every step first; advance only after confirmed completed results."""
        steps, execution = self._begin(actions, policy, timeout)
        return self._execute(steps, execution)

    def _begin(self, actions: Sequence[ManagedAction], policy: SequencePolicy,
               timeout: float) -> Tuple[Tuple[ManagedAction, ...], _Execution]:
        """Reserve before scheduling, so cancellation also covers a queued worker."""
        if policy != 'completed_only':
            raise ValueError('policy must be completed_only')
        _number(timeout, 'timeout')
        steps = tuple(actions)
        if not steps:
            raise ValueError('actions must contain at least one step')
        for action in steps:
            _validate(action)
        steps = tuple(replace(action, targets=dict(action.targets)) if isinstance(action, ArmAction) else action
                      for action in steps)
        with self._condition:
            if self._closed or self._active is not None:
                raise RuntimeError('Managed client is closed or already executing')
            execution = _Execution(timeout)
            self._active = execution
        return steps, execution

    def _end(self, execution: _Execution) -> None:
        with self._condition:
            if self._active is execution:
                self._active = None
                self._condition.notify_all()

    def _execute(self, steps: Sequence[ManagedAction], execution: _Execution) -> SequenceResult:
        results: List[ActionResult] = []
        try:
            state = self._request(execution, 'status', _responses.control_status)
            execution.check()
            _capabilities(steps, state)
            for action in steps:
                execution.check()
                result = self._run_step(action, execution)
                results.append(result)
                if result.phase != 'completed':
                    return SequenceResult(result.phase, tuple(results), result.reason)
            return SequenceResult('completed', tuple(results))
        except _Abort as error:
            return SequenceResult(error.phase, tuple(results), error.reason)
        except DevClientError as error:
            return SequenceResult('unknown', tuple(results), str(error))
        finally:
            self._end(execution)

    def _acquire(self, step: _Step, execution: _Execution) -> None:
        while True:
            step.status = self._request(execution, 'status', _responses.control_status)
            execution.check()
            _capabilities((step.action,), step.status)
            operation = step.status['arm'].get('operation')
            stopping = (step.status['dog']['phase'] == 'stopping' or
                        (operation is not None and operation['phase'] in ('preflight', 'moving', 'stopping')))
            if step.status['lease_active']:
                if self._lease_policy == 'fail':
                    raise _Abort('fault', 'Another controller holds the lease')
            elif not stopping:
                try:
                    reply = self._request(execution, 'control/acquire', _responses.acquire, {'owner': self._owner})
                except DevClientError as error:
                    if error.status != 409:
                        raise
                    # A rejected acquisition created no capability. Re-read occupancy
                    # to distinguish a competing owner from stop recovery.
                else:
                    step.token = reply['lease']
                    step.status = reply['status']
                    execution.check()
                    _capabilities((step.action,), step.status)
                    step.lease = _Lease(self._client, step.token, execution,
                                        self._heartbeat_interval, self._request_timeout)
                    return
            execution.pause(self._poll_interval)

    def _motion(self, step: _Step, execution: _Execution, path: str,
                values: Optional[Mapping[str, object]] = None) -> ControlStatus:
        step.check(execution)
        assert step.lease is not None
        step.lease.sequence += 1
        body = dict(values or {})
        body.update(lease=step.lease.token, seq=step.lease.sequence)
        return self._request(execution, path, _responses.control_status, body)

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
            step.status = self._request(execution, 'status', _responses.control_status)

    def _submit(self, step: _Step, execution: _Execution) -> Optional[ActionResult]:
        action = step.action
        if isinstance(action, DogPosture):
            assert step.status is not None
            previous_posture = step.status['dog'].get('posture_action')
            step.status = self._motion(step, execution, _POSTURE_PATHS[action.name])
            accepted_posture = step.status['dog'].get('posture_action')
            if (accepted_posture is None or not accepted_posture['id'] or
                    accepted_posture['name'] != action.name or
                    (previous_posture is not None and accepted_posture['id'] == previous_posture['id'])):
                raise _Abort('unknown', 'Posture submission did not acknowledge a new matching operation')
            step.action_id = accepted_posture['id']
        elif isinstance(action, DogAction):
            self._prepare_dog(step, execution)
            assert step.status is not None
            previous = step.status['dog']['action']
            step.status = self._motion(step, execution, 'dog/action',
                                       {'name': action.name, 'speed': action.speed, 'duration': action.duration})
            accepted = step.status['dog']['action']
            if (accepted is None or not accepted['id'] or
                    (previous is not None and accepted['id'] == previous['id']) or
                    (accepted['name'], accepted['speed'], accepted['duration']) !=
                    (action.name, action.speed, action.duration)):
                raise _Abort('unknown', 'Dog submission did not acknowledge a new matching action')
            step.action_id = accepted['id']
        elif isinstance(action, ArmAction):
            step.check(execution)
            step.status = self._request(execution, 'status', _responses.control_status)
            _capabilities((action,), step.status)
            previous_arm = step.status['arm'].get('operation')
            step.status = self._motion(step, execution, 'arm/action',
                                       dict(_arm_options(action), targets=dict(action.targets), duration=action.duration))
            step.operation = step.status['arm'].get('operation')
            operation = step.operation
            if (operation is None or not operation['operation_id'] or
                    (previous_arm is not None and operation['operation_id'] == previous_arm['operation_id'])):
                raise _Abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            if operation.get('kind') == 'hardware_targets':
                hardware = cast(ArmHardwareOperation, operation)
                if hardware['requested_targets'] != dict(action.targets) or hardware['duration'] != action.duration:
                    raise _Abort('unknown', 'Arm submission acknowledged different targets')
            elif operation.get('kind') == 'simulated_targets':
                target_positions = cast('SimulatedArmOperation', operation)['target_position_deg']
                if any(target_positions[joint] != value for joint, value in action.targets.items()):
                    raise _Abort('unknown', 'Simulated arm submission acknowledged different targets')
            else:
                raise _Abort('unknown', 'Arm submission acknowledged an incompatible operation')
            step.action_id = operation['operation_id']
        else:
            step.check(execution)
            step.status = self._request(execution, 'status', _responses.control_status)
            _capabilities((action,), step.status)
            previous_arm = step.status['arm'].get('operation')
            simulated = step.status['arm']['simulated']
            positions = step.status['arm']['position_deg']
            target = positions[action.joint] + action.delta if simulated and positions is not None else None
            step.status = self._motion(step, execution, 'arm/jog',
                                       dict(_arm_options(action), joint=action.joint,
                                            delta=action.delta, speed=action.speed))
            if simulated:
                returned = step.status['arm']
                if (not returned['simulated'] or returned['position_deg'] is None or
                        returned['position_deg'][action.joint] != target):
                    raise _Abort('unknown', 'Simulated arm submission has an unexpected target')
                step.check(execution)
                return step.result('completed')
            step.operation = step.status['arm'].get('operation')
            operation = step.operation
            if (operation is None or operation.get('kind') == 'simulated_targets' or not operation['operation_id'] or
                    (previous_arm is not None and operation['operation_id'] == previous_arm['operation_id'])):
                raise _Abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            diagnostic = cast(Union[ArmDiagnosticOperation, ArmHardwareOperation], operation)
            if ((diagnostic.get('joint'), diagnostic.get('delta_deg'), diagnostic.get('speed_deg_s')) !=
                    (action.joint, action.delta, action.speed)):
                raise _Abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            step.action_id = operation['operation_id']
        step.check(execution)
        return self._terminal(step)

    @staticmethod
    def _terminal(step: _Step) -> Optional[ActionResult]:
        phase: str
        if isinstance(step.action, DogPosture):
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
            phase, reason = operation['phase'], operation['reason']
        if phase in _TERMINAL:
            return step.result(cast(ManagedPhase, phase), reason)
        return None

    def _read(self, step: _Step, execution: _Execution) -> Optional[ActionResult]:
        if isinstance(step.action, (DogAction, DogPosture)):
            step.status = self._request(execution, 'status', _responses.control_status)
        else:
            step.operation = self._request(execution, 'arm/operation', _responses.arm_operation,
                                           {'id': step.action_id})
        execution.check()
        return self._terminal(step)

    def _reconcile(self, step: _Step, execution: _Execution, error: DevClientError) -> ActionResult:
        if error.status == 409 and step.action_id is not None:
            result = self._read(step, execution)
            if result is not None:
                return result
        raise _Abort('unknown', 'Lease renewal failed: {}'.format(error))

    def _perform(self, step: _Step, execution: _Execution) -> ActionResult:
        self._acquire(step, execution)
        result = self._submit(step, execution)
        while result is None:
            execution.pause(self._poll_interval)
            step.check(execution)
            result = self._read(step, execution)
            step.check(execution)
        return result

    def _wait_dog_stop(self, step: _Step, execution: _Execution,
                       result: ActionResult) -> ActionResult:
        """A timed terminal record can precede the server's stop writer."""
        while result.phase == 'completed':
            execution.check()
            assert step.status is not None
            if isinstance(step.action, DogPosture):
                observed = self._terminal(step)
                if observed is None:
                    raise _Abort('unknown', 'Completed posture lost its terminal state')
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

    def _run_step(self, action: ManagedAction, execution: _Execution) -> ActionResult:
        step = _Step(action)
        result: Optional[ActionResult] = None
        try:
            try:
                result = self._perform(step, execution)
            except _HeartbeatFailure as failure:
                result = self._reconcile(step, execution, failure.error)
            # Join before accepting completion, so a late renewal failure cannot
            # leak into another step or silently permit continuation.
            if step.lease is not None:
                step.lease.stop()
                error = step.lease.error
                if error is not None and result.phase == 'completed':
                    result = self._reconcile(step, execution, error)
            if isinstance(action, DogAction) and result.phase == 'completed':
                result = self._wait_dog_stop(step, execution, result)
            execution.check()
        except _Abort as error:
            result = step.result(error.phase, error.reason)
        except DevClientError as error:
            phase: ManagedPhase = 'fault' if error.status in (400, 403, 409, 423) else 'unknown'
            result = step.result(phase, str(error))
        finally:
            if step.lease is not None:
                step.lease.stop()
            if step.token is not None and not step.dog_terminal():
                try:
                    released = self._client._request('control/release', _responses.control_status,
                                                     {'lease': step.token}, timeout=self._request_timeout)
                    if isinstance(action, DogPosture):
                        step.status = released
                    if result is not None and result.phase == 'completed' and isinstance(action, DogPosture):
                        step.status = released
                        result = replace(result, status=released)
                        try:
                            result = self._wait_dog_stop(step, execution, result)
                        except _Abort as error:
                            result = step.result(error.phase, error.reason)
                    if result is not None and result.phase in ('cancelled', 'timed_out', 'fault', 'unknown'):
                        operation = released['arm'].get('operation')
                        if operation is None or operation['operation_id'] != step.action_id:
                            operation = result.operation
                        evidence = step.status if isinstance(action, DogPosture) else released
                        result = replace(result, status=evidence, operation=operation)
                except DevClientError as error:
                    if (result is not None and result.phase == 'completed' and
                            isinstance(action, DogPosture) and error.status == 409):
                        # The lease may have expired or been superseded during cleanup.
                        # Observe the acknowledged operation and stop state before success.
                        try:
                            step.status = self._request(execution, 'status', _responses.control_status)
                            result = self._wait_dog_stop(step, execution, result)
                        except _Abort as aborted:
                            result = replace(step.result(aborted.phase, aborted.reason), cleanup_error=str(error))
                        except DevClientError as observation_error:
                            result = replace(result, phase='unknown', reason=str(observation_error),
                                             cleanup_error=str(error))
                    elif result is not None and error.status != 409:
                        result = replace(result, cleanup_error=str(error),
                                         phase='unknown' if result.phase == 'completed' else result.phase)
        assert result is not None
        if result.phase == 'completed':
            try:
                execution.check()
            except _Abort as error:
                result = replace(result, phase=error.phase, reason=error.reason)
        return result

    def cancel(self) -> None:
        """Request cancellation of the current call; cleanup uses only its lease."""
        with self._condition:
            if self._active is not None:
                self._active.cancelled.set()

    def close(self) -> None:
        """Cancel active motion and wait for its cleanup and camera requests."""
        with self._condition:
            self._closed = True
            if self._active is not None:
                self._active.cancelled.set()
            while self._active is not None or self._camera_active:
                self._condition.wait()

    def __enter__(self) -> 'ManagedClient':
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]],
                 exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        self.close()
        return False
