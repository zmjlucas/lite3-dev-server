"""Versioned JSON with explicit angular units and embedded poses."""
from itertools import groupby
import json
from typing import TYPE_CHECKING, Any, Dict, List

from lite3.sdk.angles import Deg, Rad
from lite3.sdk.devices import JOINTS
from .model import METHODS, Params

if TYPE_CHECKING:
    from .builder import Sequence


def encode_args(args: Params) -> Params:
    return {name: {'unit': 'deg' if isinstance(value, Deg) else 'rad', 'value': value.value}
            if isinstance(value, (Deg, Rad)) else value for name, value in args.items()}


def encode(sequence: 'Sequence') -> Params:
    steps = []
    for step in sequence.steps:
        args = encode_args(step.args)
        item: Params = {'method': step.method, 'args': args}
        if step.pose is not None:
            item['pose'] = step.pose
            for name in JOINTS:
                args.pop(name, None)
        if step.group is not None:
            item['group'] = step.group
        steps.append(item)
    return {'version': 1, 'constraints': sequence.constraints, 'steps': steps,
            'poses': {name: encode_args(values) for name, values in sequence.poses.items()}}


def decode_args(data: Params) -> Params:
    if not isinstance(data, dict):
        raise ValueError('Expected an object with named arguments')
    args = {}
    for name, value in data.items():
        if isinstance(value, dict):
            if set(value) != {'unit', 'value'} or value['unit'] not in ('deg', 'rad'):
                raise ValueError('Specify a value and an angular unit of deg or rad')
            value = (Deg if value['unit'] == 'deg' else Rad)(value['value'])
        elif not isinstance(value, (int, float, str, bool)):
            raise ValueError('Invalid argument ' + str(name))
        args[name] = value
    return args


def decode(data: Params) -> 'Sequence':
    from contextlib import nullcontext
    from .builder import Sequence

    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('Unsupported sequence version')
    if set(data) - {'version', 'constraints', 'poses', 'steps'} or not isinstance(data.get('steps'), list):
        raise ValueError('Expected sequence fields and a list of steps')
    poses = data.get('poses', {})
    if not isinstance(poses, dict) or not isinstance(data.get('constraints', {}), dict):
        raise ValueError('Expected poses and constraints as objects')
    index = 0
    try:
        sequence = Sequence(constraints=data.get('constraints'))
        for name, values in poses.items():
            sequence.save_pose(name, **decode_args(values))
        items: List[Params] = data['steps']
        for index, item in enumerate(items, 1):
            if not isinstance(item, dict) or 'method' not in item or set(item) - {'method', 'args', 'group', 'pose'}:
                raise ValueError('Expected a method, arguments and optional group or pose')
            if 'group' in item and not isinstance(item['group'], str):
                raise ValueError('Invalid group name')
        for group, batch in groupby(enumerate(items, 1), lambda entry: entry[1].get('group')):
            with sequence.continuous(group) if group is not None else nullcontext():
                for index, item in batch:
                    method = item['method']
                    args = decode_args(item.get('args', {}))
                    if 'pose' in item:
                        if method != 'arm.move_to':
                            raise ValueError('Only arm.move_to can reference a pose')
                        sequence.move_to_pose(item['pose'], **args)
                    elif method in ('wait', 'checkpoint'):
                        getattr(sequence, method)(**args)
                    elif method in METHODS:
                        device, operation = method.split('.')
                        getattr(getattr(sequence, device), operation)(**args)
                    else:
                        raise ValueError('Unknown instruction ' + str(method))
        return sequence
    except (TypeError, ValueError, OverflowError) as error:
        where = 'Step {}'.format(index) if index else 'Sequence'
        raise ValueError('{} - {}'.format(where, error)) from error


def dumps(sequence: 'Sequence') -> str:
    return json.dumps(encode(sequence), indent=2, ensure_ascii=False, allow_nan=False) + '\n'


def loads(text: str) -> 'Sequence':
    def fields(items: Any) -> Dict[str, Any]:
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('Duplicate sequence field')
        return result

    return decode(json.loads(text, object_pairs_hook=fields))
