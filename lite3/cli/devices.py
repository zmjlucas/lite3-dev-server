"""Installed control commands. Use explicit execution and managed ownership."""
import argparse
import json
import logging
import math
from typing import Any, Dict, NoReturn, Optional, Sequence, cast
from urllib.parse import urlsplit

from lite3.sdk.angles import Deg, Rad, _degrees
from lite3.sdk._defaults import get_default_completion_frequency, get_default_tolerance
from lite3.protocol.dog import DOG_ACTIONS, MAX_ACTION_DURATION
from lite3.protocol.wire import ArmJoint, DogActionName
from lite3.sdk import ManagedClient, DevClientError
from dataclasses import asdict
from lite3.sdk._validation import _validate_parameters, validate_arm_jog, validate_dog_action


_DOG_COMMANDS = tuple('dog.' + name for name in DOG_ACTIONS)
_LOGGER = logging.getLogger('lite3.sdk.cli')


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise ValueError(message)


def _common(parser: argparse.ArgumentParser, root: bool = False) -> None:
    parser.add_argument('--profile', default=None if root else argparse.SUPPRESS)
    parser.add_argument('--url', metavar='ORIGIN',
                        default='http://192.168.1.103:8080' if root else argparse.SUPPRESS,
                        help='HTTP(S) service origin (default: http://192.168.1.103:8080)')
    parser.add_argument('--timeout', type=float, metavar='SECONDS', default=2. if root else argparse.SUPPRESS,
                        help='per-request timeout, at most 10 s (default: 2)')
    parser.add_argument('--wait-timeout', type=float, metavar='SECONDS', default=None if root else argparse.SUPPRESS,
                        help='optional wait limit for preparation and execution, in seconds')
    parser.add_argument('--completion-frequency', type=float, metavar='HZ',
                        default=None if root else argparse.SUPPRESS,
                        help='completion checks per second (default: 20 Hz)')
    parser.add_argument('--execute', action='store_true', default=False if root else argparse.SUPPRESS,
                        help='explicitly authorize motion or reset')


_JOINTS = {'base': 'b', 'shoulder': 's', 'elbow': 'e', 'wrist': 'w', 'hand': 'h'}
_JOINT_NAMES = {short: name for name, short in _JOINTS.items()}


def _parser() -> argparse.ArgumentParser:
    # Disable abbreviation on every level: --exec must never authorize motion.
    parser = _ArgumentParser(prog='lite3', allow_abbrev=False, description=(
        'Query service status by default. Execute one bounded dog action or R5 operation. '
        'Results are JSON. Control changes require --execute.'))
    _common(parser, root=True)
    parser.set_defaults(command='status')
    commands = parser.add_subparsers()
    status = commands.add_parser('status', allow_abbrev=False, help='read service status without serial feedback')
    _common(status)
    for group, help_text in (('dog', 'timed dog actions and stop'), ('arm', 'R5 feedback and control')):
        parent = commands.add_parser(group, allow_abbrev=False, help=help_text)
        _common(parent)
        children = parent.add_subparsers(required=True)
        names = (*DOG_ACTIONS, 'stand_up', 'lie_down', 'toggle_crawl', 'status') if group == 'dog' else ('state', 'reconnect', 'operation', 'jog', 'move_to', 'status')
        for name in names:
            child = children.add_parser(name, allow_abbrev=False)
            _common(child)
            child.set_defaults(command=group + '.' + name)
            if group == 'dog' and name in DOG_ACTIONS:
                spec = DOG_ACTIONS[cast(DogActionName, name)]
                child.add_argument('--speed', type=float, default=spec.default_speed,
                                   help=f'0 to {spec.max_speed:g} {spec.speed_unit} (default: {spec.default_speed})')
                child.add_argument('--duration', type=float, required=True,
                                   help=f'seconds, at most {MAX_ACTION_DURATION:g}')
            if group == 'arm' and name == 'jog':
                child.add_argument('joint', choices=tuple(_JOINTS))
                child.add_argument('--delta', type=float, required=True, help='relative angle in --unit')
                child.add_argument('--speed', type=float, required=True, help='--unit per second')
                child.add_argument('--acceleration', type=float, help='--unit per second squared')
            if group == 'arm' and name == 'operation':
                child.add_argument('operation_id')
            if group == 'arm' and name == 'move_to':
                for full_name, joint in _JOINTS.items():
                    child.add_argument('--' + full_name, dest=joint, type=float,
                                       help='absolute {} target in --unit'.format(full_name))
                child.add_argument('--speed', type=float, help='controller speed in --unit per second')
                child.add_argument('--acceleration', type=float, help='--unit per second squared')
                child.add_argument('--interpolation', choices=('quintic',), help='use a smooth joint target trajectory')
            if name in DOG_ACTIONS or name in ('jog', 'move_to'):
                child.add_argument('--action-timeout', type=float, default=30., metavar='SECONDS',
                                   help='server action timeout in seconds (default: 30)')
            if group == 'arm' and name in ('jog', 'move_to'):
                child.add_argument('--unit', choices=('deg', 'rad'), help='required angular unit for this motion')
                child.add_argument('--tolerance', type=float,
                                   help='allowed target error in --unit (default: SDK setting, initially 5 degrees)')
    for name in ('estop', 'reset'):
        child = commands.add_parser(name, allow_abbrev=False)
        _common(child)
        child.set_defaults(command=name)
        if name == 'reset':
            child.add_argument('--revision', required=True, help='safety_revision explicitly observed in status')
    return parser


def _requires_lease(args: argparse.Namespace) -> bool:
    return args.command in _DOG_COMMANDS + ('arm.jog', 'arm.move_to')


def _positive(value: float, maximum: float, name: str) -> None:
    if not math.isfinite(value) or not 0 < value <= maximum:
        if math.isinf(maximum):
            raise ValueError('{} must be finite and greater than zero'.format(name))
        raise ValueError('{} must be finite, greater than zero and at most {}'.format(name, maximum))


def _validate(args: argparse.Namespace) -> None:
    # Validate the origin before constructing requests.
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in args.url):
        raise ValueError('--url must contain no whitespace or control characters')
    if any(character in args.url for character in ('?', '#', '\\')):
        raise ValueError('--url must be a server origin without query, fragment or backslash')
    port = urlsplit(args.url).port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('--url port must be between 1 and 65535')
    _positive(args.timeout, 10., '--timeout')
    if args.wait_timeout is not None:
        _positive(args.wait_timeout, float('inf'), '--wait-timeout')
    if args.completion_frequency is None:
        args.completion_frequency = get_default_completion_frequency()
    _positive(args.completion_frequency, float('inf'), '--completion-frequency')
    if _requires_lease(args) or args.command in ('dog.stand_up','dog.lie_down','dog.toggle_crawl',
                                                   'arm.reconnect','reset','estop'):
        if not args.execute:
            raise ValueError('Control changes require the full --execute flag')
    if args.command in _DOG_COMMANDS:
        validate_dog_action(cast(DogActionName, args.command.split('.')[1]), args.speed, args.duration)
    if _requires_lease(args):
        _positive(args.action_timeout, float('inf'), '--action-timeout')
    if args.command in ('arm.jog', 'arm.move_to'):
        if args.unit is None:
            raise ValueError('Arm motion requires --unit deg or rad')
        factory = Deg if args.unit == 'deg' else Rad
        args.angle_speed = factory(args.speed) if args.speed is not None else None
        args.angle_acceleration = factory(args.acceleration) if args.acceleration is not None else None
        args.angle_tolerance = factory(args.tolerance) if args.tolerance is not None else get_default_tolerance()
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
    if args.command == 'arm.move_to':
        if not args.targets or not all(math.isfinite(value) for value in args.targets.values()):
            raise ValueError('Provide at least one finite arm target')
        if args.acceleration is not None:
            _positive(args.acceleration, float('inf'), '--acceleration')
        parameters: Dict[str, object] = {'targets': args.targets}
        if args.speed is not None:
            parameters['speed'] = args.speed
        if args.interpolation is not None:
            parameters['interpolation'] = args.interpolation
        _validate_parameters('arm/action', parameters)
    if args.command == 'arm.operation' and not 1 <= len(args.operation_id) <= 128:
        raise ValueError('operation ID must contain 1 to 128 characters')
    if args.command == 'reset' and (not 1 <= len(args.revision) <= 128 or not args.revision.isascii()):
        raise ValueError('--revision must be an observed ASCII safety revision of 1 to 128 characters')


def main(argv: Optional[Sequence[str]] = None) -> int:
    import sys
    try:
        args = _parser().parse_args(argv)
        _validate(args)
        options = dict(request_timeout=min(1., args.timeout), preparation_timeout=args.wait_timeout or 30.,
                       startup_hook=None)
        client = (ManagedClient.from_profile(args.profile, **options) if args.profile
                  else ManagedClient(args.url, **options))
        result: Any
        with client as robot:
            cmd = args.command
            if cmd == 'status':
                result = robot.status()
            elif cmd in ('dog.status', 'arm.status'):
                result = getattr(robot, cmd.split('.')[0]).status()
            elif cmd == 'arm.state':
                result = robot.arm.sample()
            elif cmd == 'arm.operation':
                result = robot.arm.operation(args.operation_id)
            elif cmd == 'arm.reconnect':
                result = robot.arm.reconnect()
            elif cmd == 'estop':
                result = robot.emergency_stop()
            elif cmd == 'reset':
                result = robot.reset(args.revision)
            elif cmd.startswith('dog.'):
                params = (dict(speed=args.speed, duration=args.duration, timeout=args.action_timeout)
                          if cmd in _DOG_COMMANDS else {})
                result = getattr(robot.dog, cmd.split('.')[1])(**params)
            else:
                with robot.control(completion_frequency=args.completion_frequency,
                                   tolerance=args.angle_tolerance) as control:
                    values = dict(speed=args.angle_speed, acceleration=args.angle_acceleration,
                                  timeout=args.action_timeout)
                    if cmd == 'arm.jog':
                        values[_JOINT_NAMES[args.joint]] = args.angle_delta
                        result = control.arm.jog(**values)
                    else:
                        values.update({_JOINT_NAMES[k]: v for k, v in args.angle_targets.items()})
                        result = control.arm.move_to(interpolation=args.interpolation, **values)
        print(json.dumps(dict(ok=True, result=asdict(result))))
        return 0
    except (TypeError, ValueError, DevClientError, OSError, RuntimeError) as error:
        invalid = isinstance(error, (TypeError, ValueError))
        print(str(error), file=sys.stderr)
        print(json.dumps(dict(ok=False, kind='argument_error' if invalid else 'operation_error', error=str(error))))
        return 2 if invalid else 1
