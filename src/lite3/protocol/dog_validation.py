"""Validation for dog wire responses."""
from typing import List, cast, get_args

from ._fields import (_boolean, _choice, _integer, _lease, _list, _literal, _nominal_speed,
                      _nonnegative_number, _nullable, _number, _object, _positive, _positive_integer,
                      _shape, _sign, _string)
from .dog import (SPEED_LEVEL_VELOCITIES, DogActionName, DogActionStatus, DogCapabilities,
                  DogPhase, SpeedLevel, VelocityAxis, VelocityLimit)


_DOG_ACTION_CAPABILITIES = _shape({}, {
        name: _shape({'axis': _choice(axis), 'sign': _sign(sign),
                      'max_speed': _positive, 'speed_unit': _choice(unit)})
        for name, axis, sign, unit in (
            ('forward', 'vx', 1, 'm/s'), ('backward', 'vx', -1, 'm/s'),
            ('turn_left', 'yaw', -1, 'rad/s'), ('turn_right', 'yaw', 1, 'rad/s'),
        )
    })


_SPEED_LEVELS = _shape({
    level: _nominal_speed(speed) for level, speed in SPEED_LEVEL_VELOCITIES.items()
})


_DOG_CAPABILITIES = _shape({
    'actions': _DOG_ACTION_CAPABILITIES,
    'max_duration': _positive,
    'speed_levels': _SPEED_LEVELS,
}, {'max_sequence_actions': _positive_integer})


_EULER_ANGLES = _shape(dict.fromkeys(('roll', 'pitch', 'yaw'), _number))


_MEASURED_VELOCITY = _shape(dict.fromkeys(get_args(VelocityAxis), _number))


_DOG_FEEDBACK = _shape({
    'observed': _boolean,
    'simulated': _boolean,
    'fresh': _boolean,
    'age_s': _nullable(_number),
    'basic_state': _nullable(_integer),
    'gait_state': _nullable(_integer),
    'motion_state': _nullable(_integer),
    'standing': _boolean,
    'motion_ready': _boolean,
    'reason': _nullable(_string),
}, {'posture': _choice('lying', 'standing', 'unknown'), 'sample_monotonic': _nullable(_number),
    'balanced': _nullable(_boolean),
    'initialization': _choice('awaiting_first_stand', 'initialized', 'unknown'),
    'orientation_deg': _EULER_ANGLES, 'angular_velocity_rad_s': _EULER_ANGLES,
    'velocity_world': _MEASURED_VELOCITY, 'velocity_body': _MEASURED_VELOCITY})


_DOG_POSTURE = _shape({
    'id': _string, 'name': _choice('standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot'),
    'phase': _choice('running', 'completed', 'cancelled', 'fault'), 'reason': _nullable(_string),
})


_DOG_ACTION_FIELDS = _shape({
    'speed_level': _nullable(_choice(*get_args(SpeedLevel))),
    'id': _string,
    'name': _choice(*get_args(DogActionName)),
    'speed': _number,
    'duration': _number,
    'phase': _choice('running', 'completed', 'cancelled', 'fault'),
    'reason': _nullable(_string),
    'remaining_s': _number,
})


_DOG_SEQUENCE_ACTION = _shape({
    'speed_level': _nullable(_choice(*get_args(SpeedLevel))),
    'id': _lease, 'name': _choice(*get_args(DogActionName)),
    'speed': _positive, 'duration': _positive,
    'phase': _choice('queued', 'running', 'completed', 'cancelled', 'fault'),
    'reason': _nullable(_string), 'remaining_s': _nonnegative_number,
})


def _dog_sequence_actions(value: object, path: str) -> None:
    _list(_DOG_SEQUENCE_ACTION)(value, path)
    for index, entry in enumerate(cast(List[object], value)):
        _dog_action_kind(entry, '{}[{}]'.format(path, index))
    if not 1 <= len(cast(List[object], value)) <= 128:
        raise ValueError('{} must contain 1 to 128 actions'.format(path))


_DOG_SEQUENCE = _shape({
    'id': _lease, 'phase': _choice('running', 'completed', 'cancelled', 'fault'),
    'actions': _dog_sequence_actions, 'zeroed_at': _nullable(_number),
})


def _dog_action(value: object, path: str) -> None:
    _DOG_ACTION_FIELDS(value, path)
    _dog_action_kind(value, path)


def _dog_action_kind(value: object, path: str) -> None:
    fields = _object(value, path)
    if (fields['name'] in ('forward', 'backward')) != (fields['speed_level'] is not None):
        raise ValueError(path + '.speed_level does not match the action kind')


_VELOCITY = _shape(dict.fromkeys(get_args(VelocityAxis), _number))


_VELOCITY_LIMITS = _shape(dict.fromkeys(get_args(VelocityLimit), _number))


_DOG_AUTONOMOUS = _shape({
    'id': _lease, 'enabled': _boolean, 'phase': _choice('running', 'completed', 'cancelled', 'fault'),
    'reason': _nullable(_string),
})


_DOG_STATUS = _shape({
    'speed_level': _choice(*get_args(SpeedLevel)),
    'phase': _choice(*get_args(DogPhase)),
    'velocity': _VELOCITY,
    'limits': _VELOCITY_LIMITS,
    'error': _nullable(_string),
    'stop_verified': _literal(False),
    'simulated': _boolean,
    'motion_enabled': _boolean,
    'feedback': _DOG_FEEDBACK,
    'action': _nullable(_dog_action),
    'actions_enabled': _boolean,
}, {'capabilities': _DOG_CAPABILITIES, 'posture_action': _nullable(_DOG_POSTURE),
    'autonomous_action': _nullable(_DOG_AUTONOMOUS),
    'raw_velocity_ready': _boolean,
    'sequence': _nullable(_DOG_SEQUENCE), 'stop_revision': _nullable(_lease)})


def dog_capabilities(value: object) -> DogCapabilities:
    _DOG_CAPABILITIES(value, 'capabilities')
    return cast(DogCapabilities, value)


def dog_action_status(value: object) -> DogActionStatus:
    _dog_action(value, 'response')
    return cast(DogActionStatus, value)
