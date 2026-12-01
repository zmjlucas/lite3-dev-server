"""Opt-in, bounded action execution over the v3 HTTP transport.

Single actions use a private lease. Multi-step sequences retain one lease and
schedule adjacent dog actions together. Uncertain results end execution.
Software completion retains evidence about unverified physical stopping.
"""
import asyncio
from contextvars import copy_context
from dataclasses import dataclass, replace
import math
import threading
import time
from types import TracebackType
from typing import Callable, Dict, List, Literal, Mapping, Optional, Sequence, Tuple, Type, TypeVar, Union, cast

from . import _responses
from .angles import angle, deg, _degrees
from ._wire import (
    armHardwareOperation, armJoint, armOperation, cameraKind,
    controlStatus, dogActionName, dogPostureName, dogSequenceStatus, simulatedArmOperation, speedLevel,
)
from ._async_utils import drain
from ._observations import managedObservations
from ._camera import cameraClient, cameraFrame
from ._client import devClient, devClientError
from ._logging import flush_diagnostics
from ._validation import _validate_parameters, validate_arm_jog, validate_dog_action, validate_speed_level


managedPhase = Literal['completed', 'cancelled', 'fault', 'timed_out', 'unknown', 'commanded_unverified']
leasePolicy = Literal['fail', 'wait']
sequencePolicy = Literal['completed_only']
_Response = TypeVar('_Response')
_TERMINAL = ('completed', 'cancelled', 'fault', 'commanded_unverified')
_POSTURE_PATHS = {'standUp': 'dog/stand-up', 'standUpIfNot': 'dog/stand-up-if-not',
                  'lieDown': 'dog/lie-down', 'lieDownIfNot': 'dog/lie-down-if-not'}


@dataclass(frozen=True)
class dogAction:
    """Timed gear-controlled translation or turn with an optional rad/s speed."""

    name: dogActionName
    speed: Optional[float] = None
    duration: float = 1.0


@dataclass(frozen=True)
class setSpeed:
    """Select the persistent gear for later forward/backward actions."""

    level: speedLevel = 'low'


@dataclass(frozen=True)
class _setAutonomous:
    enabled: bool


@dataclass(frozen=True)
class dogPosture:
    """Strict or conditional posture operation, also usable in run_sequence."""

    name: dogPostureName


@dataclass(frozen=True)
class armJog:
    """Relative joint motion with explicit, consistent angular units."""

    joint: armJoint
    delta: angle
    speed: Optional[angle] = None
    acceleration: Optional[angle] = None
    tolerance: angle = deg(1)

    def __post_init__(self) -> None:
        _validate(self)


@dataclass(frozen=True)
class armAction:
    """Absolute joint targets and a requested duration in seconds."""

    targets: Mapping[armJoint, angle]
    duration: float
    speed: Optional[angle] = None
    acceleration: Optional[angle] = None
    tolerance: angle = deg(1)

    def __post_init__(self) -> None:
        _validate(self)


managedAction = Union[dogAction, dogPosture, setSpeed, _setAutonomous, armJog, armAction]


@dataclass(frozen=True)
class actionResult:
    """Outcome with unchanged server evidence; physical stop stays unverified."""

    phase: managedPhase
    action_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[controlStatus] = None
    operation: Optional[armOperation] = None
    cleanup_error: Optional[str] = None


@dataclass(frozen=True)
class sequenceResult:
    """Attempted steps in order; capability preflight failures have no steps."""

    phase: managedPhase
    results: Tuple[actionResult, ...] = ()
    reason: Optional[str] = None


class _abort(Exception):
    def __init__(self, phase: managedPhase, reason: str) -> None:
        self.phase = phase
        self.reason = reason


class _heartbeatFailure(Exception):
    def __init__(self, error: devClientError) -> None:
        self.error = error


def _number(value: float, name: str, maximum: Optional[float] = None) -> None:
    valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    try:
        valid = valid and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or value <= 0 or (maximum is not None and value > maximum):
        raise ValueError('{} is outside the permitted finite range'.format(name))


def _validate(action: managedAction) -> None:
    if isinstance(action, dogAction):
        validate_dog_action(action.name, action.speed, action.duration)
    elif isinstance(action, setSpeed):
        validate_speed_level(action.level)
    elif isinstance(action, _setAutonomous):
        if type(action.enabled) is not bool:
            raise ValueError('enabled must be a boolean')
    elif isinstance(action, dogPosture):
        if action.name not in _POSTURE_PATHS:
            raise ValueError('Unsupported dog posture operation')
    elif isinstance(action, armJog):
        _validate_parameters('arm/jog', _arm_parameters(action))
    elif isinstance(action, armAction):
        if not isinstance(action.targets, Mapping):
            raise ValueError('Arm action targets must be a mapping')
        _validate_parameters('arm/action', _arm_parameters(action))
    else:
        raise ValueError('Expected a dogAction, dogPosture, setSpeed, armJog or armAction')


def _arm_parameters(action: Union[armJog, armAction]) -> Dict[str, object]:
    if isinstance(action, armAction):
        targets = dict(action.targets)
        angles = list(targets.values())
    else:
        targets = {}
        angles = [action.delta]
    if action.speed is not None:
        angles.append(action.speed)
    if action.acceleration is not None:
        angles.append(action.acceleration)
    converted = iter(_degrees(angles))
    if isinstance(action, armAction):
        values: Dict[str, object] = {'targets': {joint: next(converted) for joint in targets},
                                     'duration': action.duration}
    else:
        values = {'joint': action.joint, 'delta': next(converted)}
    if action.speed is not None:
        values['speed'] = next(converted)
    elif isinstance(action, armJog):
        values['speed'] = 1.0
    if action.acceleration is not None:
        values['acceleration'] = next(converted)
    values['tolerance'] = _degrees([action.tolerance])[0]
    return values


def _available(state: controlStatus) -> None:
    if state['mode'] != 'hardware':
        raise _abort('fault', 'Target control mode does not permit actions')
    if state['estop'] or state['dog']['error']:
        raise _abort('fault', 'Control is latched; explicit caller reset is required')


def _capabilities(actions: Sequence[managedAction], state: controlStatus) -> None:
    _available(state)
    positions = dict(state['arm']['position_deg'] or {})
    initialized = state['arm'].get('targets_initialized') is not False
    selected = state['dog']['speed_level']
    for action in actions:
        if isinstance(action, (dogAction, dogPosture, setSpeed, _setAutonomous)):
            if not state['dog']['motion_enabled']:
                raise _abort('fault', 'Dog output is disabled on this target')
            if isinstance(action, dogPosture):
                if 'posture_action' not in state['dog']:
                    raise _abort('fault', 'Target does not support posture operations')
                continue
            if isinstance(action, _setAutonomous):
                if 'autonomous_action' not in state['dog']:
                    raise _abort('fault', 'Target does not support autonomous mode switching')
                continue
            dog_caps = state['dog'].get('capabilities')
            if dog_caps is None:
                raise _abort('fault', 'Target speed level capability is unavailable')
            if isinstance(action, setSpeed):
                selected = action.level
                continue
            try:
                validate_dog_action(action.name, action.speed, action.duration,
                                    capabilities=dog_caps, limits=state['dog']['limits'],
                                    speed_level=selected)
            except ValueError as error:
                raise _abort('fault', str(error)) from None
        else:
            arm = state['arm']
            if not arm['motion_enabled']:
                raise _abort('fault', arm['reason'] or 'Arm motion is disabled on this target')
            if isinstance(action, armAction):
                if arm['simulated']:
                    positions.update(cast(Dict[armJoint, float], _arm_parameters(action)['targets']))
                else:
                    caps = arm.get('capabilities')
                    if caps is None or 'max_delta_deg' in caps:
                        raise _abort('fault', 'Arm target actions are unavailable on this target')
                    if any(joint not in caps['joints'] for joint in action.targets):
                        raise _abort('fault', 'Arm joint is unavailable on this target')
                    if not initialized and set(action.targets) != set('bsewh'):
                        raise _abort('fault', 'Set all five joint targets with arm/action first')
                    initialized = True
                continue
            if arm['simulated']:
                if action.joint not in positions:
                    raise _abort('fault', 'Simulated arm target is unavailable')
                positions[action.joint] += cast(float, _arm_parameters(action)['delta'])
                if not math.isfinite(positions[action.joint]):
                    raise _abort('fault', 'Simulated arm target must be finite')
            else:
                caps = arm.get('capabilities')
                if caps is None:
                    raise _abort('fault', 'Arm capabilities are unavailable')
                if not initialized:
                    raise _abort('fault', 'Set all five joint targets with arm/action first')
                try:
                    parameters = _arm_parameters(action)
                    validate_arm_jog(action.joint, cast(float, parameters['delta']),
                                     cast(float, parameters['speed']), capabilities=caps)
                except ValueError as error:
                    raise _abort('fault', str(error)) from None


class _execution:
    def __init__(self, timeout: float) -> None:
        self.deadline = time.monotonic() + timeout
        self.cancelled = threading.Event()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise _abort('cancelled', 'Managed execution was cancelled')
        if time.monotonic() >= self.deadline:
            raise _abort('timed_out', 'Managed execution deadline elapsed')

    def pause(self, interval: float) -> None:
        self.check()
        self.cancelled.wait(min(interval, max(0.0, self.deadline - time.monotonic())))
        self.check()


class _lease:
    """One immutable capability; worker lifetime ends before cleanup or reacquisition."""

    def __init__(self, client: devClient, token: str, execution: _execution,
                 interval: float, request_timeout: float, interrupt_release: bool = False) -> None:
        self.token = token
        self.sequence = 0
        self._client = client
        self._execution = execution
        self._interval = interval
        self._request_timeout = request_timeout
        self._stop = threading.Event()
        self._error_lock = threading.Lock()
        self._error: Optional[devClientError] = None
        self._interrupt_lock = threading.Lock()
        self._interrupt_status: Optional[controlStatus] = None
        self._thread = threading.Thread(target=self._renew, name='lite3-managed-renewal', daemon=True)
        self._thread.start()
        self._interrupt_thread: Optional[threading.Thread] = None
        if interrupt_release:
            self._interrupt_thread = threading.Thread(target=self._release_on_interrupt,
                                                      name='lite3-managed-interrupt', daemon=True)
            self._interrupt_thread.start()

    @property
    def error(self) -> Optional[devClientError]:
        with self._error_lock:
            return self._error

    @property
    def interrupt_status(self) -> Optional[controlStatus]:
        with self._interrupt_lock:
            return self._interrupt_status

    def _renew(self) -> None:
        while not self._stop.wait(self._interval):
            remaining = self._execution.deadline - time.monotonic()
            if remaining <= 0 or self._execution.cancelled.is_set():
                return
            try:
                self._client._request('control/heartbeat', _responses.control_status,
                                      {'lease': self.token}, timeout=min(self._request_timeout, remaining))
            except devClientError as error:
                with self._error_lock:
                    self._error = error
                return

    def _release_on_interrupt(self) -> None:
        while not self._stop.is_set():
            remaining = self._execution.deadline - time.monotonic()
            if remaining <= 0 or self._execution.cancelled.is_set() or self.error is not None:
                if not self._stop.is_set():
                    try:
                        status = self._client._request('control/release', _responses.control_status,
                                                       {'lease': self.token}, timeout=self._request_timeout)
                        with self._interrupt_lock:
                            self._interrupt_status = status
                    except devClientError:
                        pass
                return
            self._execution.cancelled.wait(min(.01, remaining))

    def stop(self) -> None:
        self.request_stop()
        self.join()

    def request_stop(self) -> None:
        self._stop.set()

    def join(self, timeout: Optional[float] = None) -> None:
        self._thread.join(timeout)
        if self._interrupt_thread is not None and (timeout is None or not self._thread.is_alive()):
            self._interrupt_thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive() or (self._interrupt_thread is not None and self._interrupt_thread.is_alive())

    def join_interrupt(self) -> None:
        if self._interrupt_thread is not None:
            self._interrupt_thread.join()


class _step:
    def __init__(self, action: managedAction, expected_speed: Optional[speedLevel] = None) -> None:
        self.action = action
        self.expected_speed = expected_speed
        self.batch_level: Optional[speedLevel] = None
        self.batch_nominal = 0.0
        self.token: Optional[str] = None
        self.lease: Optional[_lease] = None
        self.action_id: Optional[str] = None
        self.status: Optional[controlStatus] = None
        self.operation: Optional[armOperation] = None
        self.arm_operation_kind: Optional[str] = None
        self.batch_id: Optional[str] = None
        self.batch_ids: Optional[Tuple[str, ...]] = None
        self.batch_status: Optional[controlStatus] = None

    def check(self, execution: _execution) -> None:
        execution.check()
        error = self.lease.error if self.lease else None
        if error is not None:
            raise _heartbeatFailure(error)

    def result(self, phase: managedPhase, reason: Optional[str] = None) -> actionResult:
        return actionResult(phase, self.action_id, reason, self.status, self.operation)

    def dog_terminal(self) -> bool:
        if not isinstance(self.action, dogAction) or self.status is None or self.action_id is None:
            return False
        action = self.status['dog']['action']
        return action is not None and action['id'] == self.action_id and action['phase'] in _TERMINAL


class managedClient(managedObservations):
    """Run explicitly requested actions with bounded preparation, renewal and cleanup.

    `run_sequence` requires policy='completed_only' and retains one lease.
    lease_policy='fail' rejects another owner; 'wait' waits within the call deadline.
    cancel() signals the current call, and close() waits for its scoped cleanup.
    Use one active call per client. A new explicit call can start a new execution;
    an interrupted call never resumes itself.
    """

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk',
                 request_timeout: float = 0.5, poll_interval: float = 0.05,
                 heartbeat_interval: float = 0.4, lease_policy: leasePolicy = 'fail') -> None:
        if (not isinstance(owner, str) or not owner.strip() or len(owner) > 80 or
                any(ord(char) < 32 for char in owner)):
            raise ValueError('owner must be a short nonempty label')
        _number(request_timeout, 'request_timeout', 1.0)
        _number(poll_interval, 'poll_interval', 0.5)
        _number(heartbeat_interval, 'heartbeat_interval', 0.5)
        if lease_policy not in ('fail', 'wait'):
            raise ValueError('lease_policy must be fail or wait')
        self._client = devClient(url, timeout=request_timeout)
        # Serial observations can take longer than the motion heartbeat budget.
        # A separate observer cannot alter the action client's ownership state.
        self._observer = devClient(url, timeout=5.0)
        self._camera = cameraClient(url)
        self._owner = owner
        self._request_timeout = request_timeout
        self._poll_interval = poll_interval
        self._heartbeat_interval = heartbeat_interval
        self._lease_policy = lease_policy
        self._condition = threading.Condition()
        self._active: Optional[_execution] = None
        self._camera_active = 0
        self._observations_active = 0
        self._closed = False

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

    def _request(self, execution: _execution, path: str,
                 validate: Callable[[object], _Response],
                 body: Optional[Mapping[str, object]] = None) -> _Response:
        execution.check()
        remaining = execution.deadline - time.monotonic()
        return self._client._request(path, validate, body,
                                     timeout=min(self._request_timeout, max(0.001, remaining)))

    def run(self, action: managedAction, *, timeout: float = 30.0) -> actionResult:
        """Prepare, submit once and await one action; timeout includes preparation."""
        result = self.run_sequence((action,), policy='completed_only', timeout=timeout)
        if result.results:
            return result.results[-1]
        return actionResult(result.phase, reason=result.reason)

    def get_camera_frame(self, kind: cameraKind, *, timeout: float = 10.0) -> cameraFrame:
        """Read a named camera without changing the viewer's selected source."""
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
    def set_speed(self, level: speedLevel = 'low', *, timeout: float = 30.0) -> actionResult:
        return self.run(setSpeed(level), timeout=timeout)

    def stand_up(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('standUp'), timeout=timeout)

    def stand_up_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('standUpIfNot'), timeout=timeout)

    def lie_down(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('lieDown'), timeout=timeout)

    def lie_down_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('lieDownIfNot'), timeout=timeout)

    def run_sequence(self, actions: Sequence[managedAction], *, policy: sequencePolicy,
                     timeout: float = 60.0) -> sequenceResult:
        """Validate every step first; advance only after confirmed completed results."""
        steps, execution = self._begin(actions, policy, timeout)
        return self._execute(steps, execution)

    def _begin(self, actions: Sequence[managedAction], policy: sequencePolicy,
               timeout: float) -> Tuple[Tuple[managedAction, ...], _execution]:
        """Reserve before scheduling, so cancellation also covers a queued worker."""
        if policy != 'completed_only':
            raise ValueError('policy must be completed_only')
        _number(timeout, 'timeout')
        steps = tuple(actions)
        if not steps:
            raise ValueError('actions must contain at least one step')
        for action in steps:
            _validate(action)
        steps = tuple(replace(action, targets=dict(action.targets)) if isinstance(action, armAction) else action
                      for action in steps)
        for action in steps:
            _validate(action)
        with self._condition:
            if self._closed or self._active is not None:
                raise RuntimeError('Managed client is closed or already executing')
            execution = _execution(timeout)
            self._active = execution
        return steps, execution

    def _end(self, execution: _execution) -> None:
        with self._condition:
            if self._active is execution:
                self._active = None
                self._condition.notify_all()

    def _execute(self, steps: Sequence[managedAction], execution: _execution) -> sequenceResult:
        results: List[actionResult] = []
        expected_speed: Optional[speedLevel] = None
        try:
            state = self._request(execution, 'status', _responses.control_status)
            execution.check()
            _capabilities(steps, state)
            if len(steps) > 1:
                return self._execute_shared(steps, execution, state)
            for action in steps:
                execution.check()
                result = self._run_step(action, execution, expected_speed)
                results.append(result)
                if result.phase != 'completed':
                    return sequenceResult(result.phase, tuple(results), result.reason)
                if isinstance(action, setSpeed):
                    expected_speed = action.level
            return sequenceResult('completed', tuple(results))
        except _abort as error:
            return sequenceResult(error.phase, tuple(results), error.reason)
        except devClientError as error:
            return sequenceResult('unknown', tuple(results), str(error))
        finally:
            self._end(execution)
            # The lease cleanup is complete. Let a ready diagnostic reach the
            # terminal before the caller handles the returned result.
            flush_diagnostics(0.05)

    @staticmethod
    def _batch_limit(steps: Sequence[managedAction], state: controlStatus) -> int:
        if not any(isinstance(action, dogAction) for action in steps):
            return 0
        capabilities = state['dog'].get('capabilities')
        maximum = capabilities.get('max_sequence_actions') if capabilities else None
        if maximum is None or maximum < 1 or state.get('server_monotonic') is None:
            raise _abort('fault', 'Target does not support continuous dog action sequences')
        return min(maximum, 128)

    def _stationary(self, step: _step, execution: _execution, after: Optional[float] = None) -> None:
        """Wait for fresh stationary feedback before a non-dog step or new start."""
        while True:
            step.check(execution)
            assert step.status is not None
            dog = step.status['dog']
            feedback = dog['feedback']
            if not step.status['lease_active'] or dog['phase'] != 'ready':
                raise _abort('fault', 'Dog lost readiness or ownership')
            if not feedback['fresh'] or not feedback['motion_ready']:
                raise _abort('fault', feedback['reason'] or 'Fresh dog motion feedback is required')
            sample_at = feedback.get('sample_monotonic')
            if feedback['standing'] and (after is None or (sample_at is not None and sample_at > after)):
                return
            execution.pause(self._poll_interval)
            step.status = self._request(execution, 'status', _responses.control_status)

    def _ready_for_batch(self, step: _step, execution: _execution, continuing: bool) -> None:
        assert step.status is not None
        dog = step.status['dog']
        if dog['phase'] != 'ready':
            self._prepare_dog(step, execution)
        elif continuing:
            feedback = dog['feedback']
            if (not step.status['lease_active'] or not feedback['fresh'] or
                    not feedback['motion_ready']):
                raise _abort('fault', feedback['reason'] or 'Fresh dog motion feedback is required')
        else:
            self._stationary(step, execution)

    @staticmethod
    def _batch_evidence(step: _step, actions: Sequence[dogAction],
                        batch_id: Optional[str], action_ids: Optional[Tuple[str, ...]]) -> dogSequenceStatus:
        assert step.status is not None
        sequence = step.status['dog'].get('sequence')
        if sequence is None or (batch_id is not None and sequence['id'] != batch_id):
            raise _abort('unknown', 'Acknowledged dog sequence is missing or superseded')
        entries = sequence['actions']
        ids = tuple(entry['id'] for entry in entries)
        if (len(entries) != len(actions) or len(set(ids)) != len(ids) or
                (action_ids is not None and ids != action_ids)):
            raise _abort('unknown', 'Dog sequence acknowledgement has unexpected action IDs')
        for entry, action in zip(entries, actions):
            translation = action.name in ('forward', 'backward')
            speed = step.batch_nominal if translation else (.2 if action.speed is None else action.speed)
            level = step.batch_level if translation else None
            if (entry['name'], entry['speed'], entry['duration'], entry['speed_level']) != (
                    action.name, speed, action.duration, level):
                raise _abort('unknown', 'Dog sequence acknowledgement has unexpected actions')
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
            raise _abort('unknown', 'Dog sequence acknowledgement has inconsistent progress')
        return sequence

    @staticmethod
    def _batch_results(step: _step, sequence: dogSequenceStatus,
                       interrupted: Optional[Tuple[managedPhase, str]] = None) -> List[actionResult]:
        results: List[actionResult] = []
        for entry in sequence['actions']:
            phase = entry['phase']
            if phase == 'queued':
                break
            if phase in ('running', 'cancelled') and interrupted is not None:
                results.append(actionResult(interrupted[0], entry['id'], interrupted[1], step.status))
                break
            if phase == 'running':
                break
            if phase == 'fault' and entry['reason'] == 'sequence_deadline_elapsed':
                results.append(actionResult('timed_out', entry['id'], entry['reason'], step.status))
                break
            results.append(actionResult(cast(managedPhase, phase), entry['id'], entry['reason'], step.status))
        return results

    def _run_batch(self, step: _step, execution: _execution, actions: Sequence[dogAction],
                   continue_from: Optional[str] = None) -> List[actionResult]:
        step.status = self._request(execution, 'status', _responses.control_status)
        assert step.status is not None
        _capabilities(actions, step.status)
        self._check_speed(step)
        step.batch_level = step.status['dog']['speed_level']
        step.batch_nominal = step.status['dog']['capabilities']['speed_levels'][step.batch_level]
        previous = step.status['dog'].get('sequence')
        payload: List[Dict[str, object]] = []
        for action in actions:
            item: Dict[str, object] = {'name': action.name, 'duration': action.duration}
            if action.name in ('turn_left', 'turn_right'):
                item['speed'] = .2 if action.speed is None else action.speed
            payload.append(item)
        server_time = step.status.get('server_monotonic')
        if server_time is None:
            raise _abort('fault', 'Target does not expose its monotonic clock')
        execution.check()
        deadline = server_time + min(3600.0, execution.deadline - time.monotonic())
        values: Dict[str, object] = {'actions': payload, 'deadline_monotonic': deadline}
        if continue_from is not None:
            values['continue_from'] = continue_from
        step.status = self._motion(step, execution, 'dog/action/sequence', values)
        sequence = self._batch_evidence(step, actions, None, None)
        if previous is not None and sequence['id'] == previous['id']:
            raise _abort('unknown', 'Dog sequence submission did not acknowledge a new operation')
        batch_id = sequence['id']
        ids = tuple(entry['id'] for entry in sequence['actions'])
        step.action_id = sequence['actions'][0]['id']
        step.batch_id, step.batch_ids, step.batch_status = batch_id, ids, step.status
        step.check(execution)
        while sequence['phase'] == 'running':
            execution.pause(self._poll_interval)
            step.check(execution)
            step.status = self._request(execution, 'status', _responses.control_status)
            sequence = self._batch_evidence(step, actions, batch_id, ids)
            step.batch_status = step.status
            step.check(execution)
        return self._batch_results(step, sequence)

    def _wait_shared_stop(self, status: controlStatus, execution: _execution,
                          sequence_id: Optional[str], sequence_ids: Optional[Tuple[str, ...]],
                          zeroed_at: Optional[float]) -> controlStatus:
        stop_revision = status['dog'].get('stop_revision')
        while True:
            execution.check()
            dog = status['dog']
            if dog['error'] or dog['phase'] == 'error' or status['estop']:
                raise _abort('fault', dog['error'] or 'Dog stop recovery failed or was interrupted')
            sequence = dog.get('sequence')
            if (status['lease_active'] or
                    (stop_revision is not None and dog.get('stop_revision') != stop_revision) or
                    (sequence_id is not None and
                     (sequence is None or sequence['id'] != sequence_id or sequence['phase'] != 'completed' or
                      tuple(item['id'] for item in sequence['actions']) != sequence_ids or
                      sequence['zeroed_at'] != zeroed_at))):
                raise _abort('unknown', 'Dog stop recovery was superseded by another controller')
            if dog['phase'] == 'disarmed':
                return status
            if dog['phase'] != 'stopping':
                raise _abort('unknown', 'Dog stop recovery was superseded by another controller')
            execution.pause(self._poll_interval)
            status = self._request(execution, 'status', _responses.control_status)

    def _execute_shared(self, actions: Sequence[managedAction], execution: _execution,
                        state: controlStatus) -> sequenceResult:
        """Run multiple steps under one scoped lease and one renewal worker."""
        limit = self._batch_limit(actions, state)
        results: List[actionResult] = []
        step = _step(actions[0])
        active_batch: Optional[Tuple[dogAction, ...]] = None
        batch_offset = 0
        outcome: Optional[sequenceResult] = None
        previous_dog = False
        expected_speed: Optional[speedLevel] = None
        last_zeroed_at: Optional[float] = None
        last_sequence_id: Optional[str] = None
        last_sequence_ids: Optional[Tuple[str, ...]] = None
        try:
            self._acquire(step, execution, interrupt_release=True)
            lease, token = step.lease, step.token
            index = 0
            while index < len(actions):
                action = actions[index]
                step = _step(action, expected_speed)
                step.lease, step.token, step.status = lease, token, state
                step.check(execution)
                # A prior step can change posture, capability or stop state.
                step.status = self._request(execution, 'status', _responses.control_status)
                _capabilities((action,), step.status)
                if isinstance(action, dogAction):
                    self._check_speed(step)
                    batch: List[dogAction] = []
                    while index < len(actions) and isinstance(actions[index], dogAction) and len(batch) < limit:
                        batch.append(cast(dogAction, actions[index]))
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
                    active_batch = None
                    if not batch_results or batch_results[-1].phase != 'completed':
                        phase = batch_results[-1].phase if batch_results else 'unknown'
                        reason = batch_results[-1].reason if batch_results else 'Dog sequence returned no results'
                        outcome = sequenceResult(phase, tuple(results), reason)
                        break
                    assert step.status is not None
                    last_sequence = step.status['dog'].get('sequence')
                    assert last_sequence is not None
                    last_zeroed_at = last_sequence['zeroed_at']
                    last_sequence_id = last_sequence['id']
                    last_sequence_ids = tuple(item['id'] for item in last_sequence['actions'])
                    previous_dog = True
                else:
                    if previous_dog:
                        self._stationary(step, execution, after=last_zeroed_at)
                    result = self._submit(step, execution)
                    while result is None:
                        execution.pause(self._poll_interval)
                        step.check(execution)
                        result = self._read(step, execution)
                    results.append(result)
                    index += 1
                    previous_dog = False
                    if result.phase != 'completed':
                        outcome = sequenceResult(result.phase, tuple(results), result.reason)
                        break
                    if isinstance(action, setSpeed):
                        expected_speed = action.level
                assert step.status is not None
                state = step.status
            if outcome is None:
                outcome = sequenceResult('completed', tuple(results))
        except _heartbeatFailure as failure:
            outcome = self._shared_failure(step, active_batch, results, 'unknown',
                                           'Lease renewal failed: {}'.format(failure.error))
        except _abort as error:
            outcome = self._shared_failure(step, active_batch, results, error.phase, error.reason)
        except devClientError as error:
            try:
                execution.check()
            except _abort as interrupted:
                outcome = self._shared_failure(step, active_batch, results, interrupted.phase, interrupted.reason)
            else:
                error_phase: managedPhase = 'fault' if error.status in (400, 403, 409, 423) else 'unknown'
                outcome = self._shared_failure(step, active_batch, results, error_phase, str(error))
        finally:
            if step.lease is not None:
                step.lease.request_stop()
            try:
                if step.lease is not None:
                    while outcome is not None and outcome.phase == 'completed' and step.lease.is_alive():
                        try:
                            execution.check()
                        except _abort as error:
                            if results:
                                results[-1] = replace(results[-1], phase=error.phase, reason=error.reason)
                            outcome = sequenceResult(error.phase, tuple(results), error.reason)
                            break
                        step.lease.join(.01)
                    if outcome is not None and outcome.phase == 'completed':
                        renewal_error = step.lease.error
                        if renewal_error is not None:
                            reason = 'Lease renewal failed: {}'.format(renewal_error)
                            if results:
                                results[-1] = replace(results[-1], phase='unknown', reason=reason)
                            outcome = sequenceResult('unknown', tuple(results), reason)
            finally:
                try:
                    if step.token is not None:
                        try:
                            released = self._client._request('control/release', _responses.control_status,
                                                             {'lease': step.token}, timeout=self._request_timeout)
                            if outcome is not None and outcome.phase != 'completed' and active_batch is not None:
                                self._reconcile_shared_batch(step, active_batch, released, results, batch_offset, outcome)
                                outcome = sequenceResult(outcome.phase, tuple(results), outcome.reason)
                            if outcome is not None and outcome.phase == 'completed':
                                released = self._wait_shared_stop(released, execution, last_sequence_id,
                                                                  last_sequence_ids, last_zeroed_at)
                                if results:
                                    results[-1] = replace(results[-1], status=released)
                                outcome = sequenceResult('completed', tuple(results))
                        except _abort as error:
                            if outcome is not None and outcome.phase == 'completed':
                                outcome = self._shared_cleanup_failure(results, error.phase, error.reason)
                        except devClientError as error:
                            if (error.status == 409 and outcome is not None and outcome.phase != 'completed'
                                    and active_batch is not None and step.batch_id is not None):
                                try:
                                    if step.lease is not None:
                                        step.lease.join_interrupt()
                                    observed = step.lease.interrupt_status if step.lease is not None else None
                                    if observed is None:
                                        observed = self._client._request('status', _responses.control_status,
                                                                         timeout=self._request_timeout)
                                    self._reconcile_shared_batch(step, active_batch, observed, results,
                                                                 batch_offset, outcome)
                                    outcome = sequenceResult(outcome.phase, tuple(results), outcome.reason)
                                except devClientError:
                                    pass
                            if outcome is not None and outcome.phase == 'completed':
                                outcome = self._shared_cleanup_failure(results, 'unknown', str(error))
                            elif outcome is not None and error.status != 409:
                                if results:
                                    results[-1] = replace(results[-1], cleanup_error=str(error))
                                outcome = sequenceResult(outcome.phase, tuple(results), outcome.reason)
                finally:
                    if step.lease is not None:
                        step.lease.join()
        assert outcome is not None
        return outcome

    def _shared_failure(self, step: _step, actions: Optional[Tuple[dogAction, ...]],
                        results: List[actionResult], phase: managedPhase, reason: str) -> sequenceResult:
        if actions is not None and step.batch_id is not None and step.batch_status is not None:
            try:
                step.status = step.batch_status
                sequence = self._batch_evidence(step, actions, step.batch_id, step.batch_ids)
                results.extend(self._batch_results(step, sequence, (phase, reason)))
            except _abort:
                results.append(step.result(phase, reason))
        else:
            results.append(step.result(phase, reason))
        return sequenceResult(phase, tuple(results), reason)

    def _reconcile_shared_batch(self, step: _step, actions: Tuple[dogAction, ...],
                                observed: controlStatus, results: List[actionResult],
                                offset: int, outcome: sequenceResult) -> None:
        if step.batch_id is None or step.batch_ids is None:
            return
        step.status = observed
        try:
            sequence = self._batch_evidence(step, actions, step.batch_id, step.batch_ids)
        except _abort:
            step.status = step.batch_status
            return
        reconciled = self._batch_results(step, sequence, (outcome.phase, outcome.reason or 'Execution interrupted'))
        if reconciled:
            results[offset:] = reconciled

    @staticmethod
    def _shared_cleanup_failure(results: List[actionResult], phase: managedPhase, reason: str) -> sequenceResult:
        if results:
            results[-1] = replace(results[-1], phase=phase, reason=reason, cleanup_error=reason)
        return sequenceResult(phase, tuple(results), reason)

    def _acquire(self, step: _step, execution: _execution, interrupt_release: bool = False) -> None:
        while True:
            step.status = self._request(execution, 'status', _responses.control_status)
            execution.check()
            _capabilities((step.action,), step.status)
            operation = step.status['arm'].get('operation')
            stopping = (step.status['dog']['phase'] == 'stopping' or
                        (operation is not None and operation['phase'] in ('preflight', 'moving', 'stopping')))
            if step.status['lease_active']:
                if self._lease_policy == 'fail':
                    raise _abort('fault', 'Another controller holds the lease')
            elif not stopping:
                try:
                    reply = self._request(execution, 'control/acquire', _responses.acquire, {'owner': self._owner})
                except devClientError as error:
                    if error.status != 409:
                        raise
                    # A rejected acquisition created no capability. Re-read occupancy
                    # to distinguish a competing owner from stop recovery.
                else:
                    step.token = reply['lease']
                    step.status = reply['status']
                    execution.check()
                    _capabilities((step.action,), step.status)
                    self._check_speed(step)
                    step.lease = _lease(self._client, step.token, execution,
                                        self._heartbeat_interval, self._request_timeout, interrupt_release)
                    return
            execution.pause(self._poll_interval)

    def _motion(self, step: _step, execution: _execution, path: str,
                values: Optional[Mapping[str, object]] = None) -> controlStatus:
        step.check(execution)
        assert step.lease is not None
        step.lease.sequence += 1
        body = dict(values or {})
        body.update(lease=step.lease.token, seq=step.lease.sequence)
        return self._request(execution, path, _responses.control_status, body)

    def _prepare_dog(self, step: _step, execution: _execution) -> None:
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
                raise _abort('fault', 'Dog preparation lost readiness or ownership')
            execution.pause(self._poll_interval)
            step.check(execution)
            step.status = self._request(execution, 'status', _responses.control_status)

    @staticmethod
    def _check_speed(step: _step) -> None:
        assert step.status is not None
        actual = step.status['dog']['speed_level']
        if step.expected_speed is not None and actual != step.expected_speed:
            raise _abort('fault', 'Speed level conflict: expected {}, observed {}'.format(
                step.expected_speed, actual))

    def _submit(self, step: _step, execution: _execution) -> Optional[actionResult]:
        action = step.action
        if isinstance(action, setSpeed):
            step.status = self._motion(step, execution, 'dog/set-speed', {'level': action.level})
            if step.status['dog']['speed_level'] != action.level:
                raise _abort('unknown', 'set_speed submission did not acknowledge the requested speed level')
            step.check(execution)
            return step.result('completed')
        if isinstance(action, _setAutonomous):
            assert step.status is not None
            previous_mode = step.status['dog'].get('autonomous_action')
            step.status = self._motion(step, execution, 'dog/set-autonomous', {'enabled': action.enabled})
            accepted_mode = step.status['dog'].get('autonomous_action')
            if (accepted_mode is None or not accepted_mode['id'] or accepted_mode['enabled'] is not action.enabled or
                    (previous_mode is not None and accepted_mode['id'] == previous_mode['id'])):
                raise _abort('unknown', 'Autonomous mode submission did not acknowledge a new matching operation')
            step.action_id = accepted_mode['id']
        elif isinstance(action, dogPosture):
            assert step.status is not None
            previous_posture = step.status['dog'].get('posture_action')
            step.status = self._motion(step, execution, _POSTURE_PATHS[action.name])
            accepted_posture = step.status['dog'].get('posture_action')
            if (accepted_posture is None or not accepted_posture['id'] or
                    accepted_posture['name'] != action.name or
                    (previous_posture is not None and accepted_posture['id'] == previous_posture['id'])):
                raise _abort('unknown', 'Posture submission did not acknowledge a new matching operation')
            step.action_id = accepted_posture['id']
        elif isinstance(action, dogAction):
            self._prepare_dog(step, execution)
            step.status = self._request(execution, 'status', _responses.control_status)
            _capabilities((action,), step.status)
            self._check_speed(step)
            previous = step.status['dog']['action']
            translation = action.name in ('forward', 'backward')
            selected = step.status['dog']['speed_level'] if translation else None
            caps = step.status['dog']['capabilities']
            speed = caps['speed_levels'][selected] if selected is not None else (
                .2 if action.speed is None else action.speed)
            values: Mapping[str, object] = {'name': action.name, 'duration': action.duration}
            if not translation:
                values = dict(values, speed=speed)
            step.status = self._motion(step, execution, 'dog/action', values)
            accepted = step.status['dog']['action']
            if (accepted is None or not accepted['id'] or
                    (previous is not None and accepted['id'] == previous['id']) or
                    (accepted['name'], accepted['speed'], accepted['duration'], accepted.get('speed_level')) !=
                    (action.name, speed, action.duration, selected)):
                raise _abort('unknown', 'Dog submission did not acknowledge a new matching action')
            step.action_id = accepted['id']
        elif isinstance(action, armAction):
            step.check(execution)
            step.status = self._request(execution, 'status', _responses.control_status)
            _capabilities((action,), step.status)
            previous_arm = step.status['arm'].get('operation')
            simulated = step.status['arm']['simulated']
            step.arm_operation_kind = 'simulated_targets' if simulated else 'hardware_targets'
            parameters = _arm_parameters(action)
            targets = cast(Dict[armJoint, float], parameters['targets'])
            step.status = self._motion(step, execution, 'arm/action', parameters)
            step.operation = step.status['arm'].get('operation')
            operation = step.operation
            if (step.status['arm']['simulated'] != simulated or operation is None or
                    operation.get('kind') != step.arm_operation_kind or not operation['operation_id'] or
                    (previous_arm is not None and operation['operation_id'] == previous_arm['operation_id'])):
                raise _abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            if operation.get('kind') == 'hardware_targets':
                hardware = cast(armHardwareOperation, operation)
                if hardware['requested_targets'] != targets or hardware['duration'] != action.duration:
                    raise _abort('unknown', 'Arm submission acknowledged different targets')
            elif operation.get('kind') == 'simulated_targets':
                target_positions = cast('simulatedArmOperation', operation)['target_position_deg']
                if any(target_positions[joint] != value for joint, value in targets.items()):
                    raise _abort('unknown', 'Simulated arm submission acknowledged different targets')
            else:
                raise _abort('unknown', 'Arm submission acknowledged an incompatible operation')
            step.action_id = operation['operation_id']
        else:
            step.check(execution)
            step.status = self._request(execution, 'status', _responses.control_status)
            _capabilities((action,), step.status)
            previous_arm = step.status['arm'].get('operation')
            simulated = step.status['arm']['simulated']
            step.arm_operation_kind = 'simulated_targets' if simulated else 'hardware_targets'
            positions = step.status['arm']['position_deg']
            parameters = _arm_parameters(action)
            delta, speed = cast(float, parameters['delta']), cast(float, parameters['speed'])
            target = positions[action.joint] + delta if simulated and positions is not None else None
            step.status = self._motion(step, execution, 'arm/jog', parameters)
            if simulated:
                returned = step.status['arm']
                if (not returned['simulated'] or returned['position_deg'] is None or
                        returned['position_deg'][action.joint] != target):
                    raise _abort('unknown', 'Simulated arm submission has an unexpected target')
                step.check(execution)
                return step.result('completed')
            step.operation = step.status['arm'].get('operation')
            operation = step.operation
            if (step.status['arm']['simulated'] or operation is None or
                    operation.get('kind') != step.arm_operation_kind or not operation['operation_id'] or
                    (previous_arm is not None and operation['operation_id'] == previous_arm['operation_id'])):
                raise _abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            hardware = cast(armHardwareOperation, operation)
            if ((hardware.get('joint'), hardware.get('delta_deg'), hardware.get('speed_deg_s')) !=
                    (action.joint, delta, speed)):
                raise _abort('unknown', 'Arm submission did not acknowledge a new matching operation')
            step.action_id = operation['operation_id']
        step.check(execution)
        return self._terminal(step)

    @staticmethod
    def _terminal(step: _step) -> Optional[actionResult]:
        phase: str
        if isinstance(step.action, _setAutonomous):
            mode = step.status['dog'].get('autonomous_action') if step.status is not None else None
            if mode is None or mode['id'] != step.action_id or mode['enabled'] is not step.action.enabled:
                raise _abort('unknown', 'Acknowledged autonomous mode operation is missing or changed')
            phase, reason = mode['phase'], mode['reason']
        elif isinstance(step.action, dogPosture):
            posture = step.status['dog'].get('posture_action') if step.status is not None else None
            if posture is None or posture['id'] != step.action_id:
                raise _abort('unknown', 'Acknowledged posture operation is missing or superseded')
            phase, reason = posture['phase'], posture['reason']
        elif isinstance(step.action, dogAction):
            action = step.status['dog']['action'] if step.status is not None else None
            if action is None or action['id'] != step.action_id:
                raise _abort('unknown', 'Acknowledged dog action is missing or superseded')
            phase, reason = action['phase'], action['reason']
        else:
            operation = step.operation
            if operation is None or operation['operation_id'] != step.action_id:
                raise _abort('unknown', 'Acknowledged arm operation is missing or superseded')
            if operation.get('kind') != step.arm_operation_kind:
                raise _abort('unknown', 'Acknowledged arm operation changed kind')
            phase, reason = operation['phase'], operation['reason']
            if isinstance(step.action, (armAction, armJog)) and operation.get('kind') == 'hardware_targets':
                hardware = cast(armHardwareOperation, operation)
                parameters = _arm_parameters(step.action)
                if hardware['tolerance_deg'] != parameters['tolerance']:
                    raise _abort('unknown', 'Arm operation acknowledged a different tolerance')
                if isinstance(step.action, armAction):
                    requested = cast(Dict[armJoint, float], parameters['targets'])
                    if hardware['requested_targets'] != requested or hardware['duration'] != step.action.duration:
                        raise _abort('unknown', 'Arm operation acknowledged different targets')
                    joints = set(requested)
                else:
                    if ((hardware.get('joint'), hardware.get('delta_deg'), hardware.get('speed_deg_s')) !=
                            (step.action.joint, parameters['delta'], parameters['speed'])):
                        raise _abort('unknown', 'Arm operation acknowledged a different jog')
                    joints = {step.action.joint}
                if phase == 'completed':
                    target = hardware['target_position_deg']
                    observed = hardware['observed_position_deg']
                    if (target is None or observed is None or
                            any(abs(observed[joint] - target[joint]) > hardware['tolerance_deg']
                                for joint in joints) or
                            (isinstance(step.action, armAction) and
                             any(target[joint] != requested[joint] for joint in joints))):
                        raise _abort('unknown', 'Completed arm operation has inconsistent feedback')
        if phase in _TERMINAL:
            return step.result(cast(managedPhase, phase), reason)
        return None

    def _read(self, step: _step, execution: _execution) -> Optional[actionResult]:
        if isinstance(step.action, (dogAction, dogPosture, _setAutonomous)):
            step.status = self._request(execution, 'status', _responses.control_status)
        else:
            step.operation = self._request(execution, 'arm/operation', _responses.arm_operation,
                                           {'id': step.action_id})
        execution.check()
        return self._terminal(step)

    def _reconcile(self, step: _step, execution: _execution, error: devClientError) -> actionResult:
        if error.status == 409 and step.action_id is not None:
            result = self._read(step, execution)
            if result is not None:
                return result
        raise _abort('unknown', 'Lease renewal failed: {}'.format(error))

    def _perform(self, step: _step, execution: _execution) -> actionResult:
        self._acquire(step, execution)
        result = self._submit(step, execution)
        while result is None:
            execution.pause(self._poll_interval)
            step.check(execution)
            result = self._read(step, execution)
            step.check(execution)
        return result

    def _wait_dog_stop(self, step: _step, execution: _execution,
                       result: actionResult) -> actionResult:
        """A timed terminal record can precede the server's stop writer."""
        while result.phase == 'completed':
            execution.check()
            assert step.status is not None
            if isinstance(step.action, (dogPosture, _setAutonomous)):
                observed = self._terminal(step)
                if observed is None:
                    raise _abort('unknown', 'Completed dog operation lost its terminal state')
                result = observed
                if result.phase != 'completed':
                    return result
            dog = step.status['dog']
            if dog['error'] or dog['phase'] == 'error' or step.status['estop']:
                raise _abort('fault', dog['error'] or 'Dog stop recovery failed or was interrupted')
            if dog['phase'] == 'disarmed':
                return result
            if dog['phase'] != 'stopping':
                raise _abort('unknown', 'Dog stop recovery was superseded by another controller')
            execution.pause(self._poll_interval)
            terminal = self._read(step, execution)
            if terminal is None:
                raise _abort('unknown', 'Completed dog action lost its terminal state')
            result = terminal
        return result

    def _run_step(self, action: managedAction, execution: _execution,
                  expected_speed: Optional[speedLevel] = None) -> actionResult:
        step = _step(action, expected_speed)
        result: Optional[actionResult] = None
        try:
            try:
                result = self._perform(step, execution)
            except _heartbeatFailure as failure:
                result = self._reconcile(step, execution, failure.error)
            # Join before accepting completion, so a late renewal failure cannot
            # leak into another step or silently permit continuation.
            if step.lease is not None:
                step.lease.stop()
                error = step.lease.error
                if error is not None and result.phase == 'completed':
                    result = self._reconcile(step, execution, error)
            if isinstance(action, dogAction) and result.phase == 'completed':
                result = self._wait_dog_stop(step, execution, result)
            execution.check()
        except _abort as error:
            result = step.result(error.phase, error.reason)
        except devClientError as error:
            phase: managedPhase = 'fault' if error.status in (400, 403, 409, 423) else 'unknown'
            result = step.result(phase, str(error))
        finally:
            if step.lease is not None:
                step.lease.stop()
            if step.token is not None and not step.dog_terminal():
                try:
                    released = self._client._request('control/release', _responses.control_status,
                                                     {'lease': step.token}, timeout=self._request_timeout)
                    if isinstance(action, (dogPosture, _setAutonomous)):
                        step.status = released
                    if (result is not None and result.phase == 'completed'
                            and isinstance(action, (dogPosture, _setAutonomous))):
                        step.status = released
                        result = replace(result, status=released)
                        try:
                            result = self._wait_dog_stop(step, execution, result)
                        except _abort as error:
                            result = step.result(error.phase, error.reason)
                    if result is not None and result.phase in ('cancelled', 'timed_out', 'fault', 'unknown'):
                        operation = released['arm'].get('operation')
                        if operation is None or operation['operation_id'] != step.action_id:
                            operation = result.operation
                        evidence = step.status if isinstance(action, (dogPosture, _setAutonomous)) else released
                        result = replace(result, status=evidence, operation=operation)
                except devClientError as error:
                    if (result is not None and result.phase == 'completed' and
                            isinstance(action, (dogPosture, _setAutonomous)) and error.status == 409):
                        # The lease may have expired or been superseded during cleanup.
                        # Observe the acknowledged operation and stop state before success.
                        try:
                            step.status = self._request(execution, 'status', _responses.control_status)
                            result = self._wait_dog_stop(step, execution, result)
                        except _abort as aborted:
                            result = replace(step.result(aborted.phase, aborted.reason), cleanup_error=str(error))
                        except devClientError as observation_error:
                            result = replace(result, phase='unknown', reason=str(observation_error),
                                             cleanup_error=str(error))
                    elif result is not None and error.status != 409:
                        result = replace(result, cleanup_error=str(error),
                                         phase='unknown' if result.phase == 'completed' else result.phase)
        assert result is not None
        if result.phase == 'completed':
            try:
                execution.check()
            except _abort as error:
                result = replace(result, phase=error.phase, reason=error.reason)
        if (result.phase == 'completed' and isinstance(action, _setAutonomous)
                and result.status is not None and not result.status['dog']['simulated']):
            result = replace(result, phase='commanded_unverified',
                             reason='Mode command sent; physical mode is not observable')
        return result

    def cancel(self) -> None:
        """Request cancellation of the current call; cleanup uses only its lease."""
        with self._condition:
            if self._active is not None:
                self._active.cancelled.set()

    def close(self) -> None:
        """Cancel active motion and wait for cleanup, camera and observation requests."""
        with self._condition:
            self._closed = True
            if self._active is not None:
                self._active.cancelled.set()
            while self._active is not None or self._camera_active or self._observations_active:
                self._condition.wait()

    def __enter__(self) -> 'managedClient':
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]],
                 exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        self.close()
        return False
