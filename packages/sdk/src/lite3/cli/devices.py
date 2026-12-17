"""Parse and validate device operations before opening a connection."""
import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .main import Parser
import asyncio
import math
from pathlib import Path
from typing import Any

from lite3.protocol.dog import DOG_ACTIONS, MAX_ACTION_DURATION
from lite3.sdk import JOINTS, Angle, Deg, ExecutionSettings, Rad, Robot, Sequence, load_profile


def common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                        help='write one JSON result to stdout')
    parser.add_argument('--profile', default=argparse.SUPPRESS)
    parser.add_argument('--url', metavar='ORIGIN', default=argparse.SUPPRESS,
                        help='HTTP service origin (default http://192.168.1.103:8080)')
    parser.add_argument('--timeout', type=float, default=argparse.SUPPRESS, help='request timeout in seconds')
    parser.add_argument('--wait-timeout', type=float, default=argparse.SUPPRESS, help='preparation timeout in seconds')
    parser.add_argument('--completion-frequency', type=float, default=argparse.SUPPRESS, help='completion checks per second')
    parser.add_argument('--execute', action='store_true', default=argparse.SUPPRESS,
                        help='explicitly authorize a control change')


def configure(commands: 'argparse._SubParsersAction[Parser]') -> None:
    for name in ('status', 'estop', 'reset'):
        child = commands.add_parser(name)
        common(child)
        if name == 'reset':
            child.add_argument('--revision', required=True, help='safety_revision observed in status')
    groups = {
        'dog': (*DOG_ACTIONS, 'stand_up', 'lie_down', 'toggle_crawl', 'status'),
        'arm': ('state', 'reconnect', 'operation', 'jog', 'move_to', 'status'),
        'camera': ('sources', 'snapshot'),
        'speaker': ('status', 'query', 'on', 'off'),
        'sequence': ('check', 'run'),
    }
    for group, names in groups.items():
        parent = commands.add_parser(group)
        common(parent)
        children = parent.add_subparsers(dest='action', required=True)
        for name in names:
            child = children.add_parser(name)
            common(child)
            if name in DOG_ACTIONS:
                spec = DOG_ACTIONS[name]
                child.add_argument('--speed', type=float, default=spec.default_speed,
                                   help=f'0 to {spec.max_speed:g} {spec.speed_unit} (default {spec.default_speed})')
                child.add_argument('--duration', type=float, required=True, help=f'seconds, at most {MAX_ACTION_DURATION:g}')
            if name == 'jog':
                child.add_argument('joint', choices=JOINTS)
                child.add_argument('--delta', type=float, required=True)
            if name == 'operation':
                child.add_argument('operation_id')
            if name == 'move_to':
                for joint in JOINTS:
                    child.add_argument('--' + joint, type=float)
                child.add_argument('--interpolation', choices=('quintic',))
            if name in DOG_ACTIONS or name in ('jog', 'move_to'):
                child.add_argument('--action-timeout', type=float, default=30.)
            if name in ('jog', 'move_to'):
                child.add_argument('--unit', choices=('deg', 'rad'), required=True)
                child.add_argument('--speed', type=float, required=name == 'jog')
                child.add_argument('--acceleration', type=float)
                child.add_argument('--tolerance', type=float)
            if name == 'snapshot':
                child.add_argument('kind', choices=('wide_angle', 'arm', 'depth'))
                child.add_argument('output', type=Path, help='destination JPEG')
            if group == 'sequence':
                child.add_argument('path', type=Path)


async def run(args: argparse.Namespace) -> object:
    group = args.command
    name = getattr(args, 'action', '')
    motion = (group == 'dog' and name != 'status') or name in ('jog', 'move_to')
    if motion or group == 'reset' or name in ('reconnect', 'run', 'on', 'off'):
        if not args.execute:
            raise ValueError('Control changes require the full --execute flag')
    if not (0 < args.timeout <= 1 and math.isfinite(args.wait_timeout) and args.wait_timeout > 0):
        raise ValueError('Use positive timeouts and a request timeout of at most one second')
    if group == 'reset' and (not 1 <= len(args.revision) <= 128 or not args.revision.isascii()):
        raise ValueError('Use the observed safety revision')
    if name == 'operation' and not 1 <= len(args.operation_id) <= 128:
        raise ValueError('Check the operation ID')
    params: dict[str, Any] = {}
    tolerance: Angle = Deg(5)
    if name in DOG_ACTIONS:
        params.update(speed=args.speed, duration=args.duration, timeout=args.action_timeout)
    if name in ('jog', 'move_to'):
        unit = Deg if args.unit == 'deg' else Rad
        if args.tolerance is not None:
            tolerance = unit(args.tolerance)
        params.update(timeout=args.action_timeout)
        for key in ('speed', 'acceleration', *JOINTS):
            if getattr(args, key, None) is not None:
                params[key] = unit(getattr(args, key))
        if name == 'jog':
            params[args.joint] = unit(args.delta)
        elif args.interpolation:
            params['interpolation'] = args.interpolation
    if motion:
        getattr(getattr(Sequence(), group), name)(**params)
    settings = ExecutionSettings(tolerance=tolerance, completion_frequency=args.completion_frequency)
    if group == 'sequence':
        sequence = await Sequence.load(args.path)
        if name == 'check':
            return sequence.to_dict()
    target = (await asyncio.to_thread(load_profile, args.profile) if args.profile
              else args.url or 'http://192.168.1.103:8080')
    async with Robot(target, owner='lite3-cli', request_timeout=args.timeout,
                     preparation_timeout=args.wait_timeout) as robot:
        if group == 'status':
            return await robot.status()
        if group == 'estop':
            return await robot.emergency_stop()
        if group == 'reset':
            return await robot.reset(args.revision)
        if name == 'status':
            return await getattr(robot, group).status()
        if group == 'camera':
            if name == 'sources':
                return await robot.camera.sources()
            frame = await robot.camera.frame(args.kind)
            await asyncio.to_thread(args.output.write_bytes, frame.image)
            return dict(kind=frame.kind, path=str(args.output), sequence=frame.sequence)
        if group == 'speaker':
            if name == 'query':
                await robot.speaker.query()
            else:
                await robot.speaker.set_enabled(name == 'on')
            return await robot.speaker.status()
        if name == 'state':
            return await robot.arm.sample()
        if name == 'operation':
            return await robot.arm.operation(args.operation_id)
        if name == 'reconnect':
            return await robot.arm.reconnect()
        async with robot.control(tolerance=settings.tolerance,
                                 completion_frequency=settings.completion_frequency) as control:
            if group == 'sequence':
                return await sequence.execute(control)
            return await getattr(getattr(control, group), name)(**params)
