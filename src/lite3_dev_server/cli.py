"""Installed control commands. All network and ownership operations use DevClient."""
import argparse
from contextlib import contextmanager
import json
import logging
import math
import signal
import time
from types import FrameType
from typing import Callable, Dict, Iterator, List, Literal, NoReturn, Optional, Sequence, TypeVar, cast
from urllib.parse import urlsplit

from .angles import Deg, Rad, _degrees

from . import _records
from ._wire import ArmJoint, ControlStatus, DogActionName
from ._client import DevClient, DevClientError
from ._preflight import check_preflight
from ._logging import cli_stderr, safe_log
from ._validation import _validate_parameters, validate_arm_jog, validate_dog_action


_DOG_ACTIONS = ('forward', 'backward', 'turn_left', 'turn_right')
_Result = TypeVar('_Result')
_LOGGER = logging.getLogger('lite3_dev_server.cli')


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise ValueError(message)


def _common(parser: argparse.ArgumentParser, root: bool = False) -> None:
    parser.add_argument('--url', metavar='ORIGIN',
                        default='http://127.0.0.1:8080' if root else argparse.SUPPRESS,
                        help='HTTP(S) service origin (default: http://127.0.0.1:8080)')
    parser.add_argument('--transport', choices=('simulated', 'real'),
                        default=None if root else argparse.SUPPRESS, help='required transport for control changes')
    parser.add_argument('--timeout', type=float, metavar='SECONDS', default=2. if root else argparse.SUPPRESS,
                        help='per-request timeout, at most 10 s (default: 2)')
    parser.add_argument('--wait-timeout', type=float, metavar='SECONDS', default=15. if root else argparse.SUPPRESS,
                        help='per-stage wait limit in seconds (default: 15)')
    parser.add_argument('--execute', action='store_true', default=False if root else argparse.SUPPRESS,
                        help='explicitly authorize motion, gear selection or reset')
    parser.add_argument('--dry-run', action='store_true', default=False if root else argparse.SUPPRESS,
                        help='validate and print requests offline')


_JOINTS = {'base': 'b', 'shoulder': 's', 'elbow': 'e', 'wrist': 'w', 'hand': 'h'}
_JOINT_NAMES = {short: name for name, short in _JOINTS.items()}


def _display(value: object) -> object:
    """Render protocol joint identifiers with their complete public names."""
    if isinstance(value, list):
        return [_display(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key == 'joint' and isinstance(item, str) and item in _JOINT_NAMES:
                item = _JOINT_NAMES[item]
            elif key == 'joints' and isinstance(item, list):
                item = [_JOINT_NAMES.get(joint, joint) if isinstance(joint, str) else joint for joint in item]
            else:
                item = _display(item)
            result[_JOINT_NAMES.get(key, key)] = item
        return result
    return value

def _parser() -> argparse.ArgumentParser:
    # Disable abbreviation on every level: --exec must never authorize motion.
    parser = _ArgumentParser(prog='lite3-control', allow_abbrev=False, description=(
        'Query service status by default. Execute one bounded dog action or R5 operation. '
        'Results are JSON; control changes require --execute and --transport.'))
    _common(parser, root=True)
    parser.set_defaults(command='status')
    commands = parser.add_subparsers()
    status = commands.add_parser('status', allow_abbrev=False, help='read service status without serial feedback')
    _common(status)
    for group, help_text in (('dog', 'timed dog actions and stop'), ('arm', 'R5 feedback and control')):
        parent = commands.add_parser(group, allow_abbrev=False, help=help_text)
        _common(parent)
        children = parent.add_subparsers(required=True)
        names = _DOG_ACTIONS + ('set-speed', 'stop') if group == 'dog' else ('state', 'reconnect', 'operation', 'jog', 'action', 'stop')
        for name in names:
            child = children.add_parser(name, allow_abbrev=False)
            _common(child)
            child.set_defaults(command=group + '.' + name)
            if group == 'dog' and name in _DOG_ACTIONS:
                child.set_defaults(speed=None)
                if name.startswith('turn_'):
                    child.add_argument('--speed', type=float, required=True, help='positive rad/s, at most 0.3')
                child.add_argument('--duration', type=float, required=True, help='seconds, at most 10')
            if group == 'dog' and name == 'set-speed':
                child.add_argument('--level', choices=('low', 'medium', 'high'), default='low',
                                   help='forward/backward gear (default: low)')
            if group == 'arm' and name == 'jog':
                child.add_argument('joint', choices=tuple(_JOINTS))
                child.add_argument('--delta', type=float, required=True, help='relative angle in --unit')
                child.add_argument('--speed', type=float, required=True, help='--unit per second')
                child.add_argument('--acceleration', type=float, help='--unit per second squared')
            if group == 'arm' and name == 'operation':
                child.add_argument('operation_id')
            if group == 'arm' and name == 'action':
                for full_name, joint in _JOINTS.items():
                    child.add_argument('--' + full_name, dest=joint, type=float,
                                       help='absolute {} target in --unit'.format(full_name))
                child.add_argument('--duration', type=float, required=True, help='requested duration in seconds')
                child.add_argument('--speed', type=float, help='controller speed in --unit per second')
                child.add_argument('--acceleration', type=float, help='--unit per second squared')
            if group == 'arm' and name in ('jog', 'action'):
                child.add_argument('--unit', choices=('deg', 'rad'), help='required angular unit for this motion')
                child.add_argument('--tolerance', type=float, help='allowed target error in --unit (default: 1 degree)')
    for name in ('estop', 'reset'):
        child = commands.add_parser(name, allow_abbrev=False)
        _common(child)
        child.set_defaults(command=name)
        if name == 'reset':
            child.add_argument('--revision', required=True, help='safety_revision explicitly observed in status')
    return parser


def _requires_lease(args: argparse.Namespace) -> bool:
    return args.command in tuple('dog.' + name for name in _DOG_ACTIONS) + ('dog.set-speed', 'arm.jog', 'arm.action')


def _positive(value: float, maximum: float, name: str) -> None:
    if not math.isfinite(value) or not 0 < value <= maximum:
        if math.isinf(maximum):
            raise ValueError('{} must be finite and greater than zero'.format(name))
        raise ValueError('{} must be finite, greater than zero and at most {}'.format(name, maximum))


def _validate(args: argparse.Namespace) -> DevClient:
    # Validate the origin before constructing requests, including on an offline run.
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in args.url):
        raise ValueError('--url must contain no whitespace or control characters')
    if any(character in args.url for character in ('?', '#', '\\')):
        raise ValueError('--url must be a server origin without query, fragment or backslash')
    port = urlsplit(args.url).port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('--url port must be between 1 and 65535')
    client = DevClient(args.url, timeout=args.timeout)
    _positive(args.wait_timeout, float('inf'), '--wait-timeout')
    if _requires_lease(args) or args.command == 'reset':
        if args.transport is None:
            raise ValueError('Control changes require explicit --transport simulated or real')
        if not args.execute and not args.dry_run:
            raise ValueError('Control changes require the full --execute flag (or use --dry-run)')
    if args.command in tuple('dog.' + name for name in _DOG_ACTIONS):
        validate_dog_action(cast(DogActionName, args.command.split('.')[1]), args.speed, args.duration)
    if args.command in ('arm.jog', 'arm.action'):
        if args.unit is None:
            raise ValueError('Arm motion requires --unit deg or rad')
        factory = Deg if args.unit == 'deg' else Rad
        args.angle_speed = factory(args.speed) if args.speed is not None else None
        args.angle_acceleration = factory(args.acceleration) if args.acceleration is not None else None
        args.angle_tolerance = factory(args.tolerance) if args.tolerance is not None else Deg(1)
        args.tolerance_deg = _degrees([args.angle_tolerance])[0]
        if args.tolerance_deg < 0:
            raise ValueError('--tolerance must be nonnegative')
        if args.command == 'arm.jog':
            args.joint = _JOINTS[args.joint]
            args.angle_delta = factory(args.delta)
            if args.angle_speed is None:
                raise ValueError('Arm jog requires --speed')
            converted = iter(_degrees([args.angle_delta, args.angle_speed] + (
                [args.angle_acceleration] if args.angle_acceleration is not None else [])))
            args.delta, args.speed = next(converted), next(converted)
        else:
            args.angle_targets = {joint: factory(getattr(args, joint)) for joint in ('b', 's', 'e', 'w', 'h')
                                  if getattr(args, joint) is not None}
            converted = iter(_degrees(list(args.angle_targets.values()) + (
                [args.angle_speed] if args.angle_speed is not None else []) + (
                [args.angle_acceleration] if args.angle_acceleration is not None else [])))
            args.targets = {joint: next(converted) for joint in args.angle_targets}
            if args.angle_speed is not None:
                args.speed = next(converted)
        if args.angle_acceleration is not None:
            args.acceleration = next(converted)
    if args.command == 'arm.jog':
        validate_arm_jog(cast(ArmJoint, args.joint), args.delta, args.speed)
        if args.delta == 0:
            raise ValueError('absolute --delta must be greater than zero')
        if args.acceleration is not None:
            _positive(args.acceleration, float('inf'), '--acceleration')
    if args.command == 'arm.action':
        if not args.targets or not all(math.isfinite(value) for value in args.targets.values()):
            raise ValueError('Provide at least one finite arm target')
        _positive(args.duration, float('inf'), '--duration')
        if args.acceleration is not None:
            _positive(args.acceleration, float('inf'), '--acceleration')
        parameters: Dict[str, object] = {'targets': args.targets, 'duration': args.duration}
        if args.speed is not None:
            parameters['speed'] = args.speed
        _validate_parameters('arm/action', parameters)
    if args.command == 'arm.operation' and not 1 <= len(args.operation_id) <= 128:
        raise ValueError('operation ID must contain 1 to 128 characters')
    if args.command == 'reset' and (not 1 <= len(args.revision) <= 128 or not args.revision.isascii()):
        raise ValueError('--revision must be an observed ASCII safety revision of 1 to 128 characters')
    return client


def _preview(args: argparse.Namespace, client: DevClient) -> Dict[str, object]:
    requests: List[Dict[str, object]] = [{'method': 'GET', 'path': '/api/status'}]

    def post(path: str, body: Dict[str, object], **metadata: object) -> None:
        requests.append(dict(method='POST', path='/api/' + path,
                             body=_records.request_body(path, body), **metadata))

    if _requires_lease(args):
        post('control/acquire', {'owner': 'lite3-control'})
        if args.command == 'dog.set-speed':
            requests.append({'method': 'GET', 'path': '/api/status'})
            post('dog/set-speed', {'lease': '<SDK lease>', 'seq': '<SDK sequence>', 'level': args.level})
        elif args.command.startswith('dog.'):
            post('dog/stand-up-if-not', {'lease': '<SDK lease>', 'seq': '<SDK sequence>'})
            post('control/heartbeat', {'lease': '<SDK lease>'}, repeat='until standing readiness')
            action_body: Dict[str, object] = {'lease': '<SDK lease>', 'seq': '<SDK sequence>',
                                              'name': args.command.split('.')[1], 'duration': args.duration}
            if args.speed is not None:
                action_body['speed'] = args.speed
            requests.append({'method': 'GET', 'path': '/api/status'})
            post('dog/action', action_body)
            post('control/heartbeat', {'lease': '<SDK lease>'}, repeat='while action is running')
        else:
            if args.command == 'arm.action':
                body = {'lease': '<SDK lease>', 'seq': '<SDK sequence>',
                        'targets': args.targets, 'duration': args.duration, 'tolerance': args.tolerance_deg}
                if args.speed is not None:
                    body['speed'] = args.speed
                if args.acceleration is not None:
                    body['acceleration'] = args.acceleration
                post('arm/action', body)
            else:
                body = {'lease': '<SDK lease>', 'seq': '<SDK sequence>',
                        'joint': args.joint, 'delta': args.delta, 'speed': args.speed,
                        'tolerance': args.tolerance_deg}
                if args.acceleration is not None:
                    body['acceleration'] = args.acceleration
                post('arm/jog', body)
            if args.transport == 'real' or args.command == 'arm.action':
                post('control/heartbeat', {'lease': '<SDK lease>'}, repeat='while operation runs and lease is held')
                post('arm/operation', {'id': '<acknowledged operation ID>'}, repeat='until terminal phase')
        post('control/release', {'lease': '<SDK lease>'}, when='SDK still holds this lease on exit')
    elif args.command != 'status':
        path = args.command.replace('.', '/') if '.' in args.command else 'control/' + args.command
        query_body: Dict[str, object] = {}
        if args.command == 'arm.operation':
            query_body['id'] = args.operation_id
        if args.command == 'reset':
            query_body['revision'] = args.revision
        post(path, query_body)
    return dict(dry_run=True, url=client.url, transport=args.transport, requests=requests,
                timeout=args.timeout, wait_timeout=args.wait_timeout)


def _error(command: Optional[str], message: str, kind: str) -> Dict[str, object]:
    safe_log(_LOGGER, logging.ERROR, '%s', message)
    return dict(ok=False, command=command, kind=kind, error=message)


class _Interrupted(Exception):
    pass


class _Cancellation:
    def __init__(self) -> None:
        self.number: Optional[int] = None

    def handle(self, number: int, frame: Optional[FrameType]) -> None:
        # Finish a pending SDK call so acquisition can record its lease. Cleanup
        # runs outside the handler and further signals cannot interrupt release.
        if self.number is None:
            self.number = number

    def check(self) -> None:
        if self.number is not None:
            raise _Interrupted()

    def call(self, function: Callable[..., _Result], *args: object) -> _Result:
        self.check()
        result = function(*args)
        self.check()
        return result


@contextmanager
def _handle_signals() -> Iterator[_Cancellation]:
    cancellation = _Cancellation()
    numbers = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, 'SIGHUP'):
        numbers.append(signal.SIGHUP)
    previous = {number: signal.getsignal(number) for number in numbers}
    try:
        for number in numbers:
            signal.signal(number, cancellation.handle)
        yield cancellation
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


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
        if simulated != (args.transport == 'simulated'):
            raise DevClientError('{} transport mismatch: requested {}, service reports {}'.format(
                part, args.transport, 'simulated' if simulated else 'real'))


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
        if not arm['simulated']:
            capabilities = arm.get('capabilities')
            if capabilities is None:
                raise DevClientError('Arm capabilities are unavailable')
            if arm.get('targets_initialized') is False and (args.command != 'arm.action' or set(args.targets) != set('bsewh')):
                raise DevClientError('Set all five joint targets with arm action first')
            if args.command == 'arm.jog':
                try:
                    validate_arm_jog(cast(ArmJoint, args.joint), args.delta, args.speed, capabilities=capabilities)
                except ValueError as error:
                    raise DevClientError(str(error)) from None


def _check_deadline(cancellation: _Cancellation, deadline: float, stage: str) -> None:
    cancellation.check()
    if time.monotonic() >= deadline:
        raise DevClientError(stage + ' timed out')


def _pause(cancellation: _Cancellation, deadline: float, stage: str) -> None:
    _check_deadline(cancellation, deadline, stage)
    remaining = deadline - time.monotonic()
    if remaining > 0:
        time.sleep(min(.1, remaining))
    _check_deadline(cancellation, deadline, stage)


def _dog_action(args: argparse.Namespace, client: DevClient, cancellation: _Cancellation) -> ControlStatus:
    state = cancellation.call(client.stand_up_if_not)
    deadline = time.monotonic() + args.wait_timeout
    while not state['dog']['actions_enabled']:
        if state['dog']['phase'] == 'error' or not state['lease_active'] or state['estop']:
            raise _ExecutionError('Dog preparation failed', state)
        _pause(cancellation, deadline, 'Dog preparation')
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
    while action['phase'] == 'running':
        _pause(cancellation, deadline, 'Dog action')
        try:
            state = cancellation.call(client.heartbeat)
        except DevClientError as error:
            cancellation.check()
            if error.status != 409:
                raise
            _check_deadline(cancellation, deadline, 'Dog action')
            # Completion revokes ownership and can race the next heartbeat.
            state = cancellation.call(client.status)
            ended = state['dog']['action']
            if ended is None or ended['id'] != action_id or ended['phase'] == 'running':
                raise error
        _check_deadline(cancellation, deadline, 'Dog action')
        action = state['dog']['action']
        if action is None or action['id'] != action_id:
            raise _ExecutionError('Dog action was superseded', state)
    if action['phase'] != 'completed':
        raise _ExecutionError('Dog action {}: {}'.format(action['phase'], action['reason']), state)
    return state


def _arm_jog(args: argparse.Namespace, client: DevClient, cancellation: _Cancellation) -> object:
    if args.command == 'arm.action':
        state = cancellation.call(lambda: client.arm_action(args.angle_targets, args.duration,
                                                           speed=args.angle_speed, acceleration=args.angle_acceleration,
                                                           tolerance=args.angle_tolerance))
    else:
        state = cancellation.call(lambda: client.arm_jog(cast(ArmJoint, args.joint), args.angle_delta,
                                                        args.angle_speed, acceleration=args.angle_acceleration,
                                                        tolerance=args.angle_tolerance))
    if state['arm']['simulated'] and args.command == 'arm.jog':
        return state
    operation = state['arm'].get('operation')
    if operation is None:
        raise DevClientError('Service did not acknowledge an arm operation')
    operation_id = operation['operation_id']
    deadline = time.monotonic() + args.wait_timeout
    revoked: Optional[DevClientError] = None
    try:
        while operation['phase'] in ('preflight', 'moving', 'stopping'):
            _pause(cancellation, deadline, 'Arm operation')
            if revoked is None:
                try:
                    cancellation.call(client.heartbeat)
                except DevClientError as error:
                    cancellation.check()
                    if error.status != 409:
                        raise
                    # Observer stops and expiry revoke the lease. The acknowledged
                    # operation can still report cancellation/hold evidence.
                    revoked = error
                _check_deadline(cancellation, deadline, 'Arm operation')
            try:
                observed = cancellation.call(client.arm_operation, operation_id)
            except DevClientError:
                if revoked is not None:
                    raise revoked
                raise
            if observed['operation_id'] != operation_id:
                if revoked is not None:
                    raise revoked
                raise DevClientError('Arm operation was superseded')
            operation = observed
            _check_deadline(cancellation, deadline, 'Arm operation')
    except DevClientError as error:
        # Preserve the last acknowledged operation and its ID for later inspection.
        raise _ExecutionError(str(error), operation, error.status) from None
    if operation['phase'] != 'completed':
        raise _ExecutionError('Arm operation {}: {}'.format(operation['phase'], operation['reason']), operation)
    return operation


def _execute(args: argparse.Namespace, client: DevClient, cancellation: _Cancellation) -> object:
    state = cancellation.call(client.status)
    _check_transport(args, state)
    if args.command == 'status':
        return state
    if _requires_lease(args):
        _check_motion(args, state)
        if args.command == 'dog.set-speed':
            preflight = check_preflight(state, 'dog/set-speed',
                                        'simulation' if args.transport == 'simulated' else 'hardware',
                                        parameters={'level': args.level})
            blockers = [reason for reason in preflight['reasons'] if reason['code'] != 'lease_required']
            if blockers:
                raise DevClientError('; '.join(reason['message'] for reason in blockers))
        acquired = cancellation.call(client.acquire, 'lite3-control')
        _check_motion(args, acquired['status'])
        if args.command == 'dog.set-speed':
            preflight = check_preflight(acquired['status'], 'dog/set-speed',
                                        'simulation' if args.transport == 'simulated' else 'hardware',
                                        owns_lease=True, parameters={'level': args.level})
            if not preflight['ok']:
                raise DevClientError('; '.join(reason['message'] for reason in preflight['reasons']))
            selected = cancellation.call(client.set_speed, args.level)
            if selected['dog']['speed_level'] != args.level:
                raise _ExecutionError('Service acknowledged a different speed level', selected)
            return selected
        if args.command.startswith('dog.'):
            return _dog_action(args, client, cancellation)
        return _arm_jog(args, client, cancellation)
    if args.command == 'arm.operation':
        return cancellation.call(client.arm_operation, args.operation_id)
    if args.command == 'reset':
        return cancellation.call(client.reset, args.revision)
    commands: Dict[str, Callable[[], object]] = {
        'dog.stop': client.stop, 'arm.stop': client.arm_stop, 'estop': client.estop,
        'arm.state': client.arm_state, 'arm.reconnect': client.arm_reconnect,
    }
    return cancellation.call(commands[args.command])


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Print one JSON result and return 0, 1, 2, or 128 + interrupting signal."""
    with cli_stderr():
        return _main(argv)


def _main(argv: Optional[Sequence[str]] = None) -> int:
    args = None
    try:
        args = _parser().parse_args(argv)
        client = _validate(args)
    except SystemExit as help_exit:
        return int(help_exit.code or 0)
    except ValueError as error:
        print(json.dumps(_error(args.command if args else None, str(error), 'argument_error')))
        return 2
    if args.dry_run:
        print(json.dumps(_display(dict(ok=True, command=args.command, result=_preview(args, client))), allow_nan=False))
        return 0
    output: Dict[str, object] = {}
    code = 0
    with _handle_signals() as cancellation:
        try:
            output = dict(ok=True, command=args.command, result=_execute(args, client, cancellation))
        except _Interrupted:
            pass
        except DevClientError as error:
            output = _error(args.command, str(error), 'execution_error')
            if error.status is not None:
                output['http_status'] = error.status
            if isinstance(error, _ExecutionError):
                output['result'] = error.result
            code = 1
        finally:
            try:
                client.close()
            except DevClientError as cleanup_error:
                if code == 0 and cancellation.number is None:
                    output = _error(args.command, str(cleanup_error), 'execution_error')
                    code = 1
                else:
                    safe_log(_LOGGER, logging.ERROR, 'Lease cleanup failed: %s', cleanup_error)
                output['cleanup_error'] = str(cleanup_error)
        if cancellation.number is not None:
            interrupted = _error(args.command, 'Interrupted by ' + signal.Signals(cancellation.number).name,
                                 'interrupted')
            interrupted['signal'] = cancellation.number
            if 'cleanup_error' in output:
                interrupted['cleanup_error'] = output['cleanup_error']
            output = interrupted
            code = 128 + cancellation.number
    print(json.dumps(_display(output), allow_nan=False))
    return code
