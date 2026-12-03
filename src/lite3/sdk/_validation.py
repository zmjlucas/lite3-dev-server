"""Pure parameter rules for SDK and CLI callers; the server remains authoritative."""
import math
from typing import Dict, Literal, Mapping, Optional, Tuple, cast, get_args

from . import _records
from ._records import _JOINT_FROM_WIRE
from lite3.protocol.arm_validation import _ARM_CAPABILITIES
from lite3.protocol.dog import SPEED_LEVEL_VELOCITIES
from .limits import JOINT_RANGES, SPEED_RANGE, check_range
from lite3.protocol.wire import (
    ArmCapabilities, ArmJoint, ControlStatus, DogActionName, DogCapabilities,
    MotionOperation, SpeedLevel, VelocityAxis, VelocityLimit,
)


_VELOCITY_LIMITS: Dict[VelocityLimit, float] = {'vx': .2, 'vy': .1, 'yaw': .3, 'ttl': .5}
_ACTION_AXES: Dict[DogActionName, Tuple[VelocityAxis, int]] = {
    'forward': ('vx', 1), 'backward': ('vx', -1),
    'turn_left': ('yaw', -1), 'turn_right': ('yaw', 1),
}
def _finite(value: object, field: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError('{} must be a finite number'.format(field))


def _maximum(value: object, field: str) -> float:
    maximum = _finite(value, field)
    if maximum <= 0:
        raise ValueError('{} must be positive'.format(field))
    return maximum


def _range(value: object, field: str, low: float, high: float, positive: bool = False) -> float:
    number = _finite(value, field)
    if not low <= number <= high or (positive and number <= 0):
        raise ValueError('{} is outside the permitted range ({}{} to {})'.format(
            field, 'greater than ' if positive else '', low, high))
    return number


def _limits(actual: Optional[Mapping[VelocityLimit, float]]) -> Dict[VelocityLimit, float]:
    limits = dict(_VELOCITY_LIMITS)
    if actual is not None:
        for axis, maximum in limits.items():
            if axis not in actual:
                raise ValueError('Missing {} limit'.format(axis))
            limits[axis] = min(maximum, _maximum(actual[axis], axis + ' limit'))
    return limits


def validate_speed_level(level: SpeedLevel) -> None:
    """Accept the three protocol speed levels without coercion."""
    if not isinstance(level, str) or level not in get_args(SpeedLevel):
        raise ValueError('speed level must be low, medium or high')


def validate_dog_action(name: DogActionName, speed: Optional[float] = None,
                        duration: float = 1., *,
                        capabilities: Optional[DogCapabilities] = None,
                        limits: Optional[Mapping[VelocityLimit, float]] = None,
                        speed_level: SpeedLevel = 'low') -> Dict[VelocityAxis, float]:
    """Validate timed action parameters and return directional command speeds.

    Translations use the selected level; turns default to .2 rad/s. Both use
    the corresponding velocity limit.
    """
    if not isinstance(name, str) or name not in _ACTION_AXES:
        raise ValueError('Unsupported dog action')
    validate_speed_level(speed_level)
    axis, sign = _ACTION_AXES[name]
    translation = axis == 'vx'
    if translation and speed is not None:
        raise ValueError('forward/backward do not accept numeric speed; use set_speed(level)')
    max_duration = 10.
    maxima = _limits(limits)
    max_speed = SPEED_LEVEL_VELOCITIES[speed_level] if translation else maxima['yaw']
    if capabilities is not None:
        caps = _records.dog_capabilities(capabilities)
        if name not in caps['actions']:
            raise ValueError('Dog action is unavailable: ' + name)
        max_speed = (caps['speed_levels'][speed_level] if translation else
                     min(max_speed, caps['actions'][name]['max_speed']))
        max_duration = min(max_duration, caps['max_duration'])
    if translation and max_speed > maxima['vx']:
        raise ValueError('Selected translation speed exceeds the velocity limit')
    resolved = max_speed if translation else _range(
        .2 if speed is None else speed, 'speed', 0., max_speed, positive=True)
    _range(duration, 'duration', 0., max_duration, positive=True)
    velocity: Dict[VelocityAxis, float] = {'vx': 0., 'vy': 0., 'yaw': 0.}
    velocity[axis] = sign * resolved
    return velocity


def validate_velocity(vx: float = 0., vy: float = 0., yaw: float = 0., ttl: float = .3, *,
                      limits: Optional[Mapping[VelocityLimit, float]] = None) -> None:
    """Validate velocity/TTL offline or against tighter service limits."""
    maxima = _limits(limits)
    values: Dict[VelocityAxis, float] = {'vx': vx, 'vy': vy, 'yaw': yaw}
    for axis, value in values.items():
        _range(value, axis, -maxima[axis], maxima[axis])
    _range(ttl, 'ttl', 0., maxima['ttl'], positive=True)


def validate_arm_jog(joint: ArmJoint, delta: float, speed: float = _records.DEFAULT_JOG_SPEED, *,
                     capabilities: Optional[ArmCapabilities] = None,
                     position_deg: Optional[Mapping[ArmJoint, float]] = None) -> None:
    """Validate jog speed and, when provided, its resulting target position."""
    if not isinstance(joint, str) or joint not in JOINT_RANGES:
        raise ValueError('Unsupported arm joint')
    delta = _finite(delta, 'delta')
    speed = _finite(speed, 'speed')
    check_range(speed, SPEED_RANGE, 'speed')
    if capabilities is not None:
        _ARM_CAPABILITIES(capabilities, 'capabilities')
        if joint not in capabilities['joints']:
            raise ValueError('Arm joint is unavailable: ' + _JOINT_FROM_WIRE[joint])
        limits = capabilities.get('max_delta_deg')
        if limits is not None and (joint not in limits or abs(delta) > _maximum(limits[joint], 'delta limit')):
            raise ValueError('Arm jog exceeds the advertised delta limit')
        max_speed = capabilities.get('max_speed_deg_s')
        if max_speed is not None and speed > _maximum(max_speed, 'speed limit'):
            raise ValueError('Arm jog exceeds the advertised speed limit')
        if limits is not None and (abs(delta) < .1 or abs(delta) > 5. * speed):
            raise ValueError('Arm jog exceeds the advertised diagnostic duration')
    if position_deg is not None:
        if joint not in position_deg:
            raise ValueError('Missing current joint position')
        target = _finite(position_deg[joint], 'joint position') + delta
        target = _finite(target, 'joint target')
        check_range(target, JOINT_RANGES[joint], _JOINT_FROM_WIRE[joint] + ' target')


def _validate_parameters(operation: MotionOperation, parameters: Mapping[str, object],
                         status: Optional[ControlStatus] = None) -> None:
    fields = {
        'acquire': (), 'dog/stand': (), 'dog/stand-up': (), 'dog/stand-up-if-not': (),
        'dog/lie-down': (), 'dog/lie-down-if-not': (), 'dog/velocity': ('vx', 'vy', 'yaw', 'ttl'),
        'dog/action': ('name', 'duration'), 'dog/set-speed': (), 'arm/jog': ('joint', 'delta', 'speed'),
        'arm/action': ('targets', 'duration'),
    }
    required = set(fields[operation])
    if operation == 'dog/action' and parameters.get('name') in ('turn_left', 'turn_right'):
        required.add('speed')
    optional = ({'acceleration', 'tolerance'} if operation == 'arm/jog' else
                {'speed', 'acceleration', 'tolerance'} if operation == 'arm/action' else
                {'level'} if operation == 'dog/set-speed' else set())
    if not required.issubset(parameters) or set(parameters) - required - optional:
        raise ValueError('Unexpected or missing motion parameters')
    for field in optional - {'level', 'tolerance'}:
        if field in parameters:
            if field == 'speed' and operation == 'arm/action':
                check_range(_finite(parameters[field], field), SPEED_RANGE, field)
            else:
                _maximum(parameters[field], field)
    if 'tolerance' in parameters:
        _range(parameters['tolerance'], 'tolerance', 0., float('inf'))
    if operation == 'dog/set-speed':
        validate_speed_level(cast(SpeedLevel, parameters.get('level', 'low')))
        if status is not None and status['dog'].get('capabilities') is None:
            raise ValueError('Target speed level capability is unavailable')
    elif operation == 'dog/action':
        if status is not None and status['dog'].get('capabilities') is None:
            raise ValueError('Target speed level capability is unavailable')
        validate_dog_action(cast(DogActionName, parameters['name']),
                            cast(Optional[float], parameters.get('speed')), cast(float, parameters['duration']),
                            capabilities=status['dog'].get('capabilities') if status else None,
                            limits=status['dog']['limits'] if status else None,
                            speed_level=status['dog']['speed_level'] if status else 'low')
    elif operation == 'dog/velocity':
        validate_velocity(cast(float, parameters['vx']), cast(float, parameters['vy']),
                          cast(float, parameters['yaw']), cast(float, parameters['ttl']),
                          limits=status['dog']['limits'] if status else None)
    elif operation == 'arm/jog':
        validate_arm_jog(cast(ArmJoint, parameters['joint']), cast(float, parameters['delta']),
                         cast(float, parameters['speed']),
                         capabilities=status['arm'].get('capabilities') if status else None,
                         position_deg=status['arm']['position_deg'] if status else None)
    elif operation == 'arm/action':
        targets = parameters['targets']
        if not isinstance(targets, dict) or not targets or set(targets) - set(JOINT_RANGES):
            raise ValueError('targets must contain supported arm joints')
        _maximum(parameters['duration'], 'duration')
        for joint, value in cast(Dict[ArmJoint, object], targets).items():
            check_range(_finite(value, joint), JOINT_RANGES[joint], _JOINT_FROM_WIRE[joint] + ' target')
