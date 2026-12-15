"""Select evidence for an independent, editable sequence without dispatch."""
from dataclasses import dataclass
import math
from typing import List, Optional

from lite3.protocol.dog import MAX_ACTION_DURATION
from lite3.sdk.devices import JOINTS
from lite3.sdk.settings import requirements
from lite3.sequence import Sequence
from .events import Record


@dataclass(frozen=True)
class Review:
    sequence: Sequence
    warnings: List[str]


_DIRECTIONS = {
    'vx': ('move_backward', 'move_forward'),
    'vy': ('move_right', 'move_left'),
    'yaw': ('turn_left', 'turn_right'),
}


def _segments(inputs: List[Record], warnings: List[str], group: str) -> List[Record]:
    """Join refreshes without inventing a duration for a missing release."""
    segments: List[Record] = []
    start = 0
    for offset, item in enumerate(inputs):
        if item['method'] == 'dog.end_drive':
            continue
        if offset + 1 == len(inputs):
            warnings.append('Missing end of held input. Review the last velocity.')
            return []
        following = inputs[offset + 1]
        args = item['args']
        delta = following['started_ns'] - item['started_ns']
        if delta <= 0 or delta > args['ttl'] * 1e9 or item.get('error') or following.get('error'):
            warnings.append('A velocity interval has missing or failed input. Review its timing.')
            return []
        axes = {axis: args[axis] for axis in _DIRECTIONS if args[axis]}
        if len(axes) != 1:
            warnings.append('Overlapping or zero velocity axes require manual review.')
            return []
        if following['method'] == 'dog.velocity' and all(
                args[axis] == following['args'][axis] for axis in _DIRECTIONS):
            continue
        axis, value = next(iter(axes.items()))
        duration = (following['started_ns'] - inputs[start]['started_ns']) / 1e9
        start = offset + 1
        if duration > MAX_ACTION_DURATION:
            warnings.append('Split this long velocity interval before export')
            return []
        method = 'dog.' + _DIRECTIONS[axis][int(value > 0)]
        segments.append(dict(method=method, args=dict(speed=abs(value), duration=duration), group=group))
    return segments


def review_steps(steps: List[Record], indices: List[int], *, relative: bool = False) -> Review:
    if (any(type(index) is not int or not 0 <= index < len(steps) for index in indices)
            or indices != sorted(set(indices))):
        raise ValueError('Select recorded steps once in ascending order')
    selected = set(indices)
    warnings: List[str] = []
    items: List[Record] = []
    limits: Record = {}
    velocity_start = 0
    batch_start = 0
    omitted_arm: Optional[int] = None
    for index, step in enumerate(steps):
        method = step['method']
        if method in ('dog.velocity', 'dog.end_drive'):
            if index == 0 or steps[index - 1]['method'] != 'dog.velocity':
                velocity_start = index
            if (method == 'dog.velocity' and index + 1 < len(steps)
                    and steps[index + 1]['method'] in ('dog.velocity', 'dog.end_drive')):
                continue
            count = len(selected.intersection(range(velocity_start, index + 1)))
            if count:
                inputs = steps[velocity_start:index + 1]
                if count != len(inputs):
                    warnings.append('Select all velocity updates and the release for one held input.')
                    continue
                for update in inputs:
                    limits = requirements(limits, (update.get('settings') or {}).get('constraints', {}))
                items.extend(_segments(inputs, warnings, 'velocity-{}'.format(index)))
            continue
        if index not in selected:
            if method in ('arm.jog', 'arm.move_to'):
                omitted_arm = index
            continue
        settings = step.get('settings') or {}
        limits = requirements(limits, settings.get('constraints', {}))
        result = step.get('result') or {}
        args = dict(step['args'])
        item = dict(method=method, args=args)
        if step.get('error') or result.get('phase') in ('failed', 'fault', 'cancelled', 'unknown', 'timed_out'):
            warnings.append('Step {} needs review after a failed or uncertain outcome'.format(index + 1))
        if method in ('arm.jog', 'arm.move_to'):
            operation = result.get('operation') or {}
            if 'tolerance' not in args and settings.get('tolerance'):
                args['tolerance'] = settings['tolerance']
            if method == 'arm.jog' and relative:
                if omitted_arm is not None:
                    warnings.append('Step {} depends on omitted arm step {}'.format(index + 1, omitted_arm + 1))
                unit = next(args[joint]['unit'] for joint in JOINTS if joint in args)
                if 'tolerance' in args and args['tolerance']['unit'] != unit:
                    convert = math.radians if unit == 'rad' else math.degrees
                    args['tolerance'] = dict(unit=unit, value=convert(args['tolerance']['value']))
            else:
                targets = operation.get('target_position_deg')
                if not targets or set(JOINTS) - set(targets):
                    warnings.append('Step {} has no resolved absolute target'.format(index + 1))
                    omitted_arm = index
                    continue
                values = {joint: dict(unit='deg', value=targets[joint]) for joint in JOINTS}
                if method == 'arm.jog':
                    args['interpolation'] = 'quintic'
                for key in ('speed', 'acceleration', 'tolerance'):
                    if key in args and args[key]['unit'] == 'rad':
                        args[key] = dict(unit='deg', value=math.degrees(args[key]['value']))
                args.update(values)
                item['method'] = 'arm.move_to'
                omitted_arm = None
        elif method == 'sequence.wait':
            item = dict(method='wait', args=dict(seconds=args['duration']))
        elif method == 'dog.prepare_drive':
            continue
        elif step.get('group'):
            if index - 1 not in selected or steps[index - 1].get('group') != step['group']:
                batch_start = index
            item['group'] = 'batch-{}'.format(batch_start)
        items.append(item)
    return Review(Sequence.from_dict(dict(version=1, constraints=limits, steps=items)), warnings)
