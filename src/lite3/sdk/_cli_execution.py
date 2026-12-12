"""Run CLI motion commands with independent completion and lease checks."""
import argparse
import time
from types import FrameType
from typing import Callable, Iterator, Optional, TypeVar, cast

from lite3.protocol.wire import ArmJoint, ArmOperation, ControlStatus, DogActionName
from ._client import DevClient, DevClientError, _WaitDeadlineExpired
from ._diagnostics import report_arm_skip
from ._validation import validate_arm_jog


_Result = TypeVar('_Result')
_HEARTBEAT_INTERVAL = .1


class _Interrupted(Exception):
    pass


class _Cancellation:
    def __init__(self) -> None:
        self.number: Optional[int] = None

    def handle(self, number: int, frame: Optional[FrameType]) -> None:
        if self.number is None:
            self.number = number

    def check(self) -> None:
        if self.number is not None:
            raise _Interrupted()

    def call(self, function: Callable[..., _Result], *args: object, **kwargs: object) -> _Result:
        self.check()
        result = function(*args, **kwargs)
        self.check()
        return result


class _ExecutionError(DevClientError):
    def __init__(self, message: str, result: object, status: Optional[int] = None) -> None:
        super().__init__(message, status)
        self.result = result


def _check_transport(args: argparse.Namespace, state: ControlStatus) -> None:
    if args.transport is None:
        return
    parts = ('dog',) if args.command.startswith('dog.') else (
        ('arm',) if args.command.startswith('arm.') else ('dog', 'arm'))
    for part in parts:
        simulated = state['dog']['simulated'] if part == 'dog' else state['arm']['simulated']
        if simulated:
            raise DevClientError('{} transport mismatch: requested real hardware'.format(part))


def _check_motion(args: argparse.Namespace, state: ControlStatus) -> None:
    _check_transport(args, state)
    if state['mode'] != 'hardware' or state['estop']:
        raise DevClientError('Motion requires hardware control mode with the emergency stop cleared')
    if args.command.startswith('dog.'):
        if not state['dog']['motion_enabled']:
            raise DevClientError('Dog motion is unavailable')
        if args.command in ('dog.forward', 'dog.backward') and state['dog'].get('capabilities') is None:
            raise DevClientError('Speed level capability is unavailable')
    else:
        arm = state['arm']
        if not arm['motion_enabled']:
            raise DevClientError('Arm motion is unavailable: ' + (arm['reason'] or 'control is disabled'))
        capabilities = arm.get('capabilities')
        if capabilities is None:
            raise DevClientError('Arm capabilities are unavailable')
        if args.command == 'arm.jog':
            try:
                validate_arm_jog(cast(ArmJoint, args.joint), args.delta, args.speed, capabilities=capabilities)
            except ValueError as error:
                raise DevClientError(str(error)) from None


def _check_deadline(cancellation: _Cancellation, deadline: float, stage: str) -> None:
    cancellation.check()
    if time.monotonic() >= deadline:
        raise DevClientError(stage + ' timed out')


def _completion_events(cancellation: _Cancellation, deadline: float, stage: str,
                       frequency: float) -> Iterator[str]:
    interval = 1.0 / frequency
    next_poll = time.monotonic()
    next_heartbeat = next_poll + _HEARTBEAT_INTERVAL
    while True:
        _check_deadline(cancellation, deadline, stage)
        now = time.monotonic()
        if next_heartbeat <= next_poll and now >= next_heartbeat:
            next_heartbeat = now + _HEARTBEAT_INTERVAL
            yield 'heartbeat'
        elif now >= next_poll:
            next_poll = now + interval
            yield 'poll'
        else:
            time.sleep(max(0.0, min(next_poll, next_heartbeat, deadline) - now))


def _dog_action(args: argparse.Namespace, client: DevClient, cancellation: _Cancellation) -> ControlStatus:
    state = cancellation.call(client.stand_up_if_not)
    deadline = time.monotonic() + args.wait_timeout
    while not state['dog']['actions_enabled']:
        if state['dog']['phase'] == 'error' or not state['lease_active'] or state['estop']:
            raise _ExecutionError('Dog preparation failed', state)
        _check_deadline(cancellation, deadline, 'Dog preparation')
        time.sleep(min(.1, max(0.0, deadline - time.monotonic())))
        _check_deadline(cancellation, deadline, 'Dog preparation')
        state = cancellation.call(client.heartbeat)
        _check_deadline(cancellation, deadline, 'Dog preparation')
    _check_deadline(cancellation, deadline, 'Dog preparation')
    _check_motion(args, state)
    state = cancellation.call(client.dog_action, cast(DogActionName, args.command.split('.')[1]),
                              args.speed, args.duration)
    action = state['dog']['action']
    if action is None:
        raise DevClientError('Service did not acknowledge a dog action')
    action_id = action['id']
    deadline = time.monotonic() + args.wait_timeout
    if action['phase'] == 'running':
        for event in _completion_events(cancellation, deadline, 'Dog action', args.completion_frequency):
            if event == 'heartbeat':
                try:
                    heartbeat_state = cancellation.call(client.heartbeat)
                except DevClientError as error:
                    cancellation.check()
                    if error.status != 409:
                        raise
                    _check_deadline(cancellation, deadline, 'Dog action')
                    state = cancellation.call(client.status)
                    _check_deadline(cancellation, deadline, 'Dog action')
                    ended = state['dog']['action']
                    if ended is None or ended['id'] != action_id or ended['phase'] == 'running':
                        raise error
                    action = ended
                    break
                _check_deadline(cancellation, deadline, 'Dog action')
                current = heartbeat_state['dog']['action']
                if current is None or current['id'] != action_id:
                    raise _ExecutionError('Dog action was superseded', heartbeat_state)
                if current['phase'] != 'running':
                    state, action = heartbeat_state, current
                    break
                continue
            state = cancellation.call(client.status)
            _check_deadline(cancellation, deadline, 'Dog action')
            action = state['dog']['action']
            if action is None or action['id'] != action_id:
                raise _ExecutionError('Dog action was superseded', state)
            if action['phase'] != 'running':
                break
    if action['phase'] != 'completed':
        raise _ExecutionError('Dog action {}: {}'.format(action['phase'], action['reason']), state)
    return state


def _arm_jog(args: argparse.Namespace, client: DevClient, cancellation: _Cancellation) -> object:
    if args.command == 'arm.action':
        state = cancellation.call(lambda: client.arm_action(
            args.angle_targets, speed=args.angle_speed, acceleration=args.angle_acceleration,
            tolerance=args.angle_tolerance, interpolation=args.interpolation,
            completion_frequency=args.completion_frequency, timeout=args.action_timeout))
    else:
        state = cancellation.call(lambda: client.arm_jog(
            cast(ArmJoint, args.joint), args.angle_delta, args.angle_speed, acceleration=args.angle_acceleration,
            tolerance=args.angle_tolerance, completion_frequency=args.completion_frequency, timeout=args.action_timeout))
    operation: Optional[ArmOperation] = state['arm'].get('hardware_operation')
    if operation is None:
        raise DevClientError('Service did not acknowledge an arm operation')
    operation_id = operation['operation_id']
    wait_timeout = args.wait_timeout
    if wait_timeout is None and operation.get('kind') != 'hardware_targets':
        wait_timeout = 15.0
    deadline = float('inf') if wait_timeout is None else time.monotonic() + wait_timeout
    revoked: Optional[DevClientError] = None
    try:
        if operation['phase'] in ('preflight', 'moving', 'stopping'):
            for event in _completion_events(cancellation, deadline, 'Arm operation', args.completion_frequency):
                if event == 'heartbeat':
                    if revoked is not None:
                        continue
                    try:
                        cancellation.call(client.heartbeat, deadline=deadline)
                    except DevClientError as error:
                        cancellation.check()
                        if error.status != 409:
                            raise
                        revoked = error
                    else:
                        continue
                try:
                    observed = cancellation.call(client.arm_operation, operation_id, deadline=deadline)
                except DevClientError:
                    if revoked is not None:
                        raise revoked
                    raise
                if observed.get('kind') != 'hardware_targets' or observed['operation_id'] != operation_id:
                    if revoked is not None:
                        raise revoked
                    raise DevClientError('Arm operation was superseded')
                operation = observed
                _check_deadline(cancellation, deadline, 'Arm operation')
                if operation['phase'] not in ('preflight', 'moving', 'stopping'):
                    break
    except _WaitDeadlineExpired:
        cancellation.check()
        raise _ExecutionError('Arm operation timed out', operation) from None
    except DevClientError as error:
        raise _ExecutionError(str(error), operation, error.status) from None
    if operation['phase'] != 'completed':
        raise _ExecutionError('Arm operation {}: {}'.format(operation['phase'], operation['reason']), operation)
    report_arm_skip(operation)
    return operation
