"""Validate known fields on v3 replies and preserve additive fields for callers."""
import math
from typing import Callable, List, Mapping, Optional, cast, get_args

from ._wire import (
    AcquireResponse, ArmFeedbackJoint, ArmHardwareOperation, ArmJoint, ArmOperation, ArmReconnectResponse,
    ArmState, CameraBackend, CameraHealth, CameraHealthStatus, CameraKind, CameraSourceCatalog,
    ControlMode, ControlStatus, DogActionName, DogActionStatus, DogCapabilities, DogPhase,
    Environment, ErrorResponse, SpeedLevel, VelocityAxis, VelocityLimit,
)


_Check = Callable[[object, str], None]
_Fields = Mapping[str, _Check]


def _object(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError('{} must be a JSON object'.format(path))
    return cast(Mapping[str, object], value)


def _shape(required: _Fields, optional: Optional[_Fields] = None) -> _Check:
    def check(value: object, path: str) -> None:
        fields = _object(value, path)
        for key, check_field in required.items():
            field_path = path + '.' + key
            if key not in fields:
                raise ValueError('{} is required'.format(field_path))
            check_field(fields[key], field_path)
        if optional is not None:
            for key, check_field in optional.items():
                if key in fields:
                    check_field(fields[key], path + '.' + key)
    return check


def _list(check_item: _Check) -> _Check:
    def check(value: object, path: str) -> None:
        if not isinstance(value, list):
            raise ValueError('{} must be a JSON array'.format(path))
        for index, item in enumerate(cast(List[object], value)):
            check_item(item, '{}[{}]'.format(path, index))
    return check


def _nullable(check_value: _Check) -> _Check:
    def check(value: object, path: str) -> None:
        if value is not None:
            check_value(value, path)
    return check


def _choice(*choices: str) -> _Check:
    def check(value: object, path: str) -> None:
        if not isinstance(value, str) or value not in choices:
            raise ValueError('{} has an unsupported value'.format(path))
    return check


def _literal(expected: Optional[bool]) -> _Check:
    def check(value: object, path: str) -> None:
        if value is not expected:
            raise ValueError('{} must be {}'.format(path, expected))
    return check


def _boolean(value: object, path: str) -> None:
    if not isinstance(value, bool):
        raise ValueError('{} must be a boolean'.format(path))


def _string(value: object, path: str) -> None:
    if not isinstance(value, str):
        raise ValueError('{} must be a string'.format(path))


def _lease(value: object, path: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError('{} must be a nonempty string'.format(path))


def _number(value: object, path: str) -> None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return
        except OverflowError:
            pass
    raise ValueError('{} must be a finite number'.format(path))


def _integer(value: object, path: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError('{} must be an integer'.format(path))


def _positive(value: object, path: str) -> None:
    _number(value, path)
    if cast(float, value) <= 0:
        raise ValueError('{} must be positive'.format(path))


def _sign(expected: int) -> _Check:
    def check(value: object, path: str) -> None:
        _integer(value, path)
        if value != expected:
            raise ValueError('{} has an unsupported direction'.format(path))
    return check


def _positive_integer(value: object, path: str) -> None:
    _integer(value, path)
    if cast(int, value) <= 0:
        raise ValueError('{} must be positive'.format(path))
def _nominal_speed(expected: float) -> _Check:
    def check(value: object, path: str) -> None:
        _number(value, path)
        if value != expected:
            raise ValueError(path + ' has an unsupported nominal speed')
    return check


_DOG_CAPABILITIES = _shape({
    'actions': _shape({}, {
        name: _shape({'axis': _choice(axis), 'sign': _sign(sign),
                      'max_speed': _positive, 'speed_unit': _choice(unit)})
        for name, axis, sign, unit in (
            ('forward', 'vx', 1, 'm/s'), ('backward', 'vx', -1, 'm/s'),
            ('turn_left', 'yaw', -1, 'rad/s'), ('turn_right', 'yaw', 1, 'rad/s'),
        )
    }),
    'max_duration': _positive,
    'speed_levels': _shape({
        'low': _nominal_speed(.5), 'medium': _nominal_speed(1.3), 'high': _nominal_speed(2.5),
    }),
}, {'max_sequence_actions': _positive_integer})


def _nonnegative_number(value: object, path: str) -> None:
    _number(value, path)
    if cast(float, value) < 0:
        raise ValueError('{} must be nonnegative'.format(path))


def _nonnegative_integer(value: object, path: str) -> None:
    _integer(value, path)
    if cast(int, value) < 0:
        raise ValueError('{} must be nonnegative'.format(path))


_CAMERA_SOURCE = _shape({
    'id': _lease, 'label': _string, 'device': _string,
    'backend': _choice(*get_args(CameraBackend)), 'available': _boolean,
    'error': _nullable(_string),
}, {'kind': _choice(*get_args(CameraKind))})
_CAMERA_CATALOG = _shape({'sources': _list(_CAMERA_SOURCE), 'selected': _nullable(_string)})
_CAMERA_HEALTH = _shape({
    'source': _choice(*get_args(CameraBackend)), 'source_id': _nullable(_string),
    'status': _choice(*get_args(CameraHealthStatus)),
    'frame_age_s': _nullable(_nonnegative_number), 'error': _nullable(_string),
    'generation': _nonnegative_integer,
})


_ARM_DIAGNOSTIC_AXES = ('b', 'e', 'h')
_ARM_POSITION = _shape(dict.fromkeys(get_args(ArmJoint), _number))
_ARM_FEEDBACK = _shape(dict.fromkeys(get_args(ArmFeedbackJoint), _number))
_ARM_SAMPLE = _shape({'position_deg': _ARM_FEEDBACK, 'sample_monotonic': _number})
_ARM_CACHED_FEEDBACK = _shape({
    'position_deg': _ARM_FEEDBACK, 'sample_monotonic': _number,
    'source': _choice('local_serial', 'ssh_serial'), 'age_s': _nonnegative_number,
    'fresh': _boolean, 'observed': _literal(True),
})
_ARM_COMMISSIONING = _shape({
    'state': _choice('unavailable', 'simulated', 'readonly', 'pending_preflight',
                     'ready', 'recommission_required', 'closed'),
    'profile_loaded': _boolean, 'nonce_consumed': _boolean,
})
_ARM_DIAGNOSTIC_OPERATION = _shape({
    'operation_id': _string,
    'phase': _choice('preflight', 'moving', 'stopping', 'completed', 'cancelled',
                     'fault', 'commanded_unverified'),
    'reason': _nullable(_string),
    'joint': _choice(*_ARM_DIAGNOSTIC_AXES),
    'delta_deg': _number,
    'speed_deg_s': _number,
    'observed_start': _nullable(_ARM_SAMPLE),
    'observed_end': _nullable(_ARM_SAMPLE),
    'targets_written': _list(_ARM_POSITION),
    'hold_status': _choice('not_needed', 'requested', 'written', 'unavailable'),
    'observed_stationary': _nullable(_boolean),
    'stop_verified': _literal(False),
})
_SIMULATED_ARM_OPERATION = _shape({
    'operation_id': _string,
    'kind': _choice('simulated_targets'),
    'simulated': _literal(True),
    'phase': _choice('moving', 'completed', 'cancelled', 'fault'),
    'reason': _nullable(_string),
    'duration': _number,
    'elapsed_s': _number,
    'progress': _number,
    'start_position_deg': _ARM_POSITION,
    'target_position_deg': _ARM_POSITION,
    'position_deg': _ARM_POSITION,
    'stop_verified': _literal(False),
})
_HARDWARE_ARM_OPERATION_FIELDS = _shape({
    'operation_id': _string, 'kind': _choice('hardware_targets'), 'simulated': _literal(False),
    'phase': _choice('preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault', 'commanded_unverified'),
    'reason': _nullable(_string), 'duration': _number,
    'requested_targets': _shape({}, dict.fromkeys(get_args(ArmJoint), _number)),
    'acceleration_deg_s2': _positive,
    'target_position_deg': _nullable(_ARM_POSITION), 'commanded_position_deg': _nullable(_ARM_POSITION),
    'tolerance_deg': _nonnegative_number, 'observed_position_deg': _nullable(_ARM_FEEDBACK),
    'writes': _nonnegative_integer, 'hold_status': _choice('not_needed', 'unavailable'),
    'stop_verified': _literal(False),
}, {'joint': _choice(*get_args(ArmJoint)), 'delta_deg': _number, 'speed_deg_s': _number,
    'controller_speed': _number, 'planned_duration': _nullable(_nonnegative_number)})


def _validate_hardware_arm_operation(value: object, path: str) -> None:
    _HARDWARE_ARM_OPERATION_FIELDS(value, path)
    operation = cast(ArmHardwareOperation, value)
    requested = operation['requested_targets']
    jog_fields = {'joint', 'delta_deg', 'speed_deg_s'} & set(operation)
    if (set(requested) - set(get_args(ArmJoint)) or
            (requested and jog_fields) or
            (not requested and jog_fields != {'joint', 'delta_deg', 'speed_deg_s'})):
        raise ValueError(path + ' has invalid arm operation fields')
    if operation['phase'] != 'completed':
        return
    target = operation['target_position_deg']
    commanded = operation['commanded_position_deg']
    observed = operation['observed_position_deg']
    joint = operation.get('joint')
    joints = {joint} if joint is not None else set(requested)
    if (not joints or target is None or commanded is None or observed is None or
            operation['writes'] < 1 or commanded != target or
            any(target[axis] != value for axis, value in requested.items()) or
            any(abs(observed[axis] - target[axis]) > operation['tolerance_deg'] for axis in joints)):
        raise ValueError(path + ' has inconsistent completed feedback')


def _arm_operation(value: object, path: str) -> None:
    fields = _object(value, path)
    kind = fields.get('kind')
    if kind is not None and kind not in ('simulated_targets', 'hardware_targets'):
        raise ValueError(path + '.kind has an unsupported value')
    check = (_SIMULATED_ARM_OPERATION if kind == 'simulated_targets' else
             _validate_hardware_arm_operation if kind == 'hardware_targets' else _ARM_DIAGNOSTIC_OPERATION)
    check(value, path)


_ARM_CAPABILITIES = _shape({
    'joints': _list(_choice(*get_args(ArmJoint))),
    'asynchronous': _literal(True),
    'stop_verified': _literal(False),
    'gripper_feedback': _boolean,
}, {'max_delta_deg': _shape({}, dict.fromkeys(get_args(ArmJoint), _number)),
    'max_speed_deg_s': _number, 'max_travel_deg': _number})
_ARM_FIELDS: _Fields = {
    'motion_enabled': _boolean,
    'reason': _nullable(_string),
    'position_deg': _nullable(_ARM_POSITION),
    'simulated': _boolean,
}
_ARM_OPTIONAL: _Fields = {
    'connected': _boolean,
    'reconnect_required': _boolean,
    'commissioning': _ARM_COMMISSIONING,
    'cached_feedback': _nullable(_ARM_CACHED_FEEDBACK),
    'operation': _nullable(_arm_operation),
    'capabilities': _ARM_CAPABILITIES,
    'hardware_capabilities': _ARM_CAPABILITIES,
    'hardware_operation': _nullable(_validate_hardware_arm_operation),
    'targets_initialized': _boolean,
    'gripper_initialized': _boolean,
}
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
    'initialization': _choice('awaiting_first_stand', 'initialized', 'unknown')})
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


_DOG_STATUS = _shape({
    'speed_level': _choice(*get_args(SpeedLevel)),
    'phase': _choice(*get_args(DogPhase)),
    'velocity': _shape(dict.fromkeys(get_args(VelocityAxis), _number)),
    'limits': _shape(dict.fromkeys(get_args(VelocityLimit), _number)),
    'error': _nullable(_string),
    'stop_verified': _literal(False),
    'simulated': _boolean,
    'motion_enabled': _boolean,
    'feedback': _DOG_FEEDBACK,
    'action': _nullable(_dog_action),
    'actions_enabled': _boolean,
}, {'capabilities': _DOG_CAPABILITIES, 'posture_action': _nullable(_DOG_POSTURE),
    'autonomous_action': _nullable(_shape({
        'id': _lease, 'enabled': _boolean, 'phase': _choice('running', 'completed', 'cancelled', 'fault'),
        'reason': _nullable(_string),
    })),
    'raw_velocity_ready': _boolean,
    'sequence': _nullable(_DOG_SEQUENCE), 'stop_revision': _nullable(_lease)})
_CONTROL_FIELDS: _Fields = {
    'environment': _choice(*get_args(Environment)),
    'estop': _boolean,
    'safety_revision': _string,
    'lease_active': _boolean,
    'dog': _DOG_STATUS,
    'arm': _shape(_ARM_FIELDS, _ARM_OPTIONAL),
}
_CONTROL_STATUS = _shape(dict(_CONTROL_FIELDS, mode=_choice(*get_args(ControlMode))),
                         {'server_monotonic': _number})
_ACQUIRE = _shape({'lease': _lease, 'status': _CONTROL_STATUS})
_OBSERVED_ARM = _shape({
    'observed': _literal(True),
    'position_deg': _ARM_FEEDBACK,
    'motion_enabled': _boolean,
    'reason': _nullable(_string),
}, {'sample_monotonic': _number})
_UNOBSERVED_ARM = _shape(dict(_ARM_FIELDS, observed=_literal(False)), _ARM_OPTIONAL)
_GATEWAY_RECONNECT = _shape({
    'connected': _literal(False),
    'reconnect_required': _literal(False),
    'motion_enabled': _literal(False),
    'reason': _string,
})
_ERROR = _shape({'error': _string}, {'code': _string})


def control_status(value: object) -> ControlStatus:
    _CONTROL_STATUS(value, 'response')
    arm = cast(ControlStatus, value)['arm']
    if 'hardware_capabilities' in arm:
        arm['capabilities'] = arm['hardware_capabilities']
    if 'hardware_operation' in arm:
        arm['operation'] = arm['hardware_operation']
    return cast(ControlStatus, value)


def dog_capabilities(value: object) -> DogCapabilities:
    _DOG_CAPABILITIES(value, 'capabilities')
    return cast(DogCapabilities, value)


def acquire(value: object) -> AcquireResponse:
    _ACQUIRE(value, 'response')
    control_status(cast(AcquireResponse, value)['status'])
    return cast(AcquireResponse, value)


def arm_state(value: object) -> ArmState:
    fields = _object(value, 'response')
    check = _OBSERVED_ARM if fields.get('observed') is True else _UNOBSERVED_ARM
    check(value, 'response')
    return cast(ArmState, value)


def arm_reconnect(value: object) -> ArmReconnectResponse:
    fields = _object(value, 'response')
    check = _UNOBSERVED_ARM if 'observed' in fields else _GATEWAY_RECONNECT
    check(value, 'response')
    return cast(ArmReconnectResponse, value)


def arm_operation(value: object) -> ArmOperation:
    _arm_operation(value, 'response')
    return cast(ArmOperation, value)


def dog_action_status(value: object) -> DogActionStatus:
    _dog_action(value, 'response')
    return cast(DogActionStatus, value)


def error_response(value: object) -> ErrorResponse:
    _ERROR(value, 'response')
    return cast(ErrorResponse, value)


def camera_sources(value: object) -> CameraSourceCatalog:
    _CAMERA_CATALOG(value, 'response')
    return cast(CameraSourceCatalog, value)


def camera_health(value: object) -> CameraHealth:
    _CAMERA_HEALTH(value, 'response')
    return cast(CameraHealth, value)
