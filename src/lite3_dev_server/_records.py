"""Conversions between validated protocol data and public SDK records."""
from dataclasses import MISSING, fields, is_dataclass
from functools import lru_cache
from typing import Any, Dict, Type, TypeVar, Union, cast, get_args, get_origin, get_type_hints

from . import api, _wire
from .angles import angle

_JOINT_TO_WIRE = {'base': 'b', 'shoulder': 's', 'elbow': 'e', 'wrist': 'w', 'hand': 'h'}
_JOINT_FROM_WIRE = {short: name for name, short in _JOINT_TO_WIRE.items()}
_T = TypeVar('_T')


def joint_to_wire(joint: api.armJoint) -> _wire.armJoint:
    if not isinstance(joint, str) or joint not in _JOINT_TO_WIRE:
        raise ValueError('joint must be base, shoulder, elbow, wrist or hand')
    return cast(_wire.armJoint, _JOINT_TO_WIRE[joint])


def targets_to_wire(targets: api.armTargets) -> Dict[_wire.armJoint, angle]:
    if not isinstance(targets, api.armTargets):
        raise TypeError('targets must be an armTargets dataclass')
    return {joint_to_wire(cast(api.armJoint, field.name)): cast(angle, getattr(targets, field.name))
            for field in fields(targets) if getattr(targets, field.name) is not None}


@lru_cache(maxsize=None)
def _hints(record_type: Type[Any]) -> Dict[str, Any]:
    return get_type_hints(record_type)


def from_wire(record_type: Type[_T], value: Any) -> _T:
    """Convert a previously validated JSON shape, recursively."""
    if value is None:
        return cast(_T, None)
    origin = get_origin(record_type)
    args = get_args(record_type)
    if origin is Union:
        choices = tuple(choice for choice in args if choice is not type(None))
        if len(choices) == 1:
            return cast(_T, from_wire(choices[0], value))
        if api.simulatedArmOperation in choices:
            kind = value.get('kind')
            selected = (api.simulatedArmOperation if kind == 'simulated_targets' else
                        api.armHardwareOperation if kind == 'hardware_targets' else api.armDiagnosticOperation)
            return cast(_T, from_wire(selected, value))
        if api.observedArmState in choices:
            return cast(_T, from_wire(api.observedArmState if value['observed'] else api.unobservedArmState, value))
        if api.armGatewayReconnect in choices:
            return cast(_T, from_wire(api.unobservedArmState if 'observed' in value else api.armGatewayReconnect, value))
        raise TypeError('Unsupported record union: {}'.format(record_type))
    if origin in (list,):
        return cast(_T, [from_wire(args[0], item) for item in value])
    if isinstance(record_type, type) and is_dataclass(record_type):
        if record_type in (api.armPosition, api.armJointValues):
            value = {_JOINT_FROM_WIRE[key]: item for key, item in value.items() if key in _JOINT_FROM_WIRE}
        hints = _hints(record_type)
        values = {}
        for field in fields(record_type):
            if field.name not in value:
                continue
            item = value[field.name]
            if field.name == 'joint' and record_type in (api.armDiagnosticOperation, api.armHardwareOperation):
                item = _JOINT_FROM_WIRE[item]
            elif field.name == 'joints' and record_type is api.armCapabilities:
                item = [_JOINT_FROM_WIRE[joint] for joint in item]
            else:
                item = from_wire(hints[field.name], item)
            values[field.name] = item
        return cast(_T, record_type(**values))
    return cast(_T, value)


def to_wire(value: Any) -> Any:
    """Convert a public record to protocol data, retaining required null fields."""
    if isinstance(value, (list, tuple)):
        return [to_wire(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        record_type = type(value)
        result: Dict[str, Any] = {}
        for field in fields(value):
            item = getattr(value, field.name)
            if item is None and field.default is not MISSING:
                continue
            key = _JOINT_TO_WIRE[field.name] if record_type in (api.armPosition, api.armJointValues, api.armTargets) else field.name
            if field.name == 'joint' and record_type in (api.armDiagnosticOperation, api.armHardwareOperation, api.armJogRequest):
                item = joint_to_wire(item)
            elif field.name == 'joints' and record_type is api.armCapabilities:
                item = [joint_to_wire(joint) for joint in item]
            else:
                item = to_wire(item)
            result[key] = item
        return result
    if isinstance(value, dict):
        raise TypeError('public structured values must use dataclasses')
    return value
