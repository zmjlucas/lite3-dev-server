"""Protocol record validation, normalization, and public conversion."""
from dataclasses import MISSING, fields, is_dataclass
from functools import lru_cache
import json
import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Type, TypeVar, Union, cast, get_args, get_origin, get_type_hints

from . import api, _wire
from .angles import Angle, _degrees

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


class _Shape:
    """Known wire fields and their checks, also used for record projection."""

    def __init__(self, required: _Fields, optional: Optional[_Fields] = None) -> None:
        self.required = dict(required)
        self.optional = dict(optional or {})

    def __call__(self, value: object, path: str) -> None:
        fields = _object(value, path)
        for key, check_field in self.required.items():
            field_path = path + '.' + key
            if key not in fields:
                raise ValueError('{} is required'.format(field_path))
            check_field(fields[key], field_path)
        for key, check_field in self.optional.items():
            if key in fields:
                check_field(fields[key], path + '.' + key)


def _shape(required: _Fields, optional: Optional[_Fields] = None) -> _Shape:
    return _Shape(required, optional)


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


_DOG_ACTION_CAPABILITIES = _shape({}, {
        name: _shape({'axis': _choice(axis), 'sign': _sign(sign),
                      'max_speed': _positive, 'speed_unit': _choice(unit)})
        for name, axis, sign, unit in (
            ('forward', 'vx', 1, 'm/s'), ('backward', 'vx', -1, 'm/s'),
            ('turn_left', 'yaw', -1, 'rad/s'), ('turn_right', 'yaw', 1, 'rad/s'),
        )
    })
_SPEED_LEVELS = _shape({
    'low': _nominal_speed(.5), 'medium': _nominal_speed(1.3), 'high': _nominal_speed(2.5),
})
_DOG_CAPABILITIES = _shape({
    'actions': _DOG_ACTION_CAPABILITIES,
    'max_duration': _positive,
    'speed_levels': _SPEED_LEVELS,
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
_ARM_PARTIAL_POSITION = _shape({}, dict.fromkeys(get_args(ArmJoint), _number))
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
    'requested_targets': _ARM_PARTIAL_POSITION,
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
            operation['writes'] < 1 or any(commanded[axis] != target[axis] for axis in get_args(ArmJoint)) or
            any(target[axis] != value for axis, value in requested.items()) or
            any(abs(observed[axis] - target[axis]) > operation['tolerance_deg'] for axis in joints)):
        raise ValueError(path + ' has inconsistent completed feedback')


def _arm_operation_type(value: object, path: str) -> Type[Any]:
    fields = _object(value, path)
    kind = fields.get('kind')
    if kind is not None and kind not in ('simulated_targets', 'hardware_targets'):
        raise ValueError(path + '.kind has an unsupported value')
    return (api.SimulatedArmOperation if kind == 'simulated_targets' else
            api.ArmHardwareOperation if kind == 'hardware_targets' else api.ArmDiagnosticOperation)


def _arm_operation(value: object, path: str) -> None:
    variant = _arm_operation_type(value, path)
    check = (_SIMULATED_ARM_OPERATION if variant is api.SimulatedArmOperation else
             _validate_hardware_arm_operation if variant is api.ArmHardwareOperation else _ARM_DIAGNOSTIC_OPERATION)
    check(value, path)


_ARM_CAPABILITIES = _shape({
    'joints': _list(_choice(*get_args(ArmJoint))),
    'asynchronous': _literal(True),
    'stop_verified': _literal(False),
    'gripper_feedback': _boolean,
}, {'max_delta_deg': _ARM_PARTIAL_POSITION,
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
_ARM_STATUS = _shape(_ARM_FIELDS, _ARM_OPTIONAL)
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
_CONTROL_FIELDS: _Fields = {
    'environment': _choice(*get_args(Environment)),
    'estop': _boolean,
    'safety_revision': _string,
    'lease_active': _boolean,
    'dog': _DOG_STATUS,
    'arm': _ARM_STATUS,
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


def _normalize_arm(arm: _wire.ArmStatus) -> None:
    if 'hardware_capabilities' in arm:
        arm['capabilities'] = arm['hardware_capabilities']
    if 'hardware_operation' in arm:
        arm['operation'] = arm['hardware_operation']


def control_status(value: object) -> ControlStatus:
    _CONTROL_STATUS(value, 'response')
    _normalize_arm(cast(ControlStatus, value)['arm'])
    return cast(ControlStatus, value)


def dog_capabilities(value: object) -> DogCapabilities:
    _DOG_CAPABILITIES(value, 'capabilities')
    return cast(DogCapabilities, value)


def acquire(value: object) -> AcquireResponse:
    _ACQUIRE(value, 'response')
    control_status(cast(AcquireResponse, value)['status'])
    return cast(AcquireResponse, value)


def _arm_state_type(value: object, path: str) -> Type[Any]:
    fields = _object(value, path)
    return api.ObservedArmState if fields.get('observed') is True else api.UnobservedArmState


def arm_state(value: object) -> ArmState:
    observed = _arm_state_type(value, 'response') is api.ObservedArmState
    check = _OBSERVED_ARM if observed else _UNOBSERVED_ARM
    check(value, 'response')
    if not observed:
        _normalize_arm(cast(_wire.ArmStatus, value))
    return cast(ArmState, value)


def _arm_reconnect_type(value: object, path: str) -> Type[Any]:
    fields = _object(value, path)
    return api.UnobservedArmState if 'observed' in fields else api.ArmGatewayReconnect


def arm_reconnect(value: object) -> ArmReconnectResponse:
    unobserved = _arm_reconnect_type(value, 'response') is api.UnobservedArmState
    check = _UNOBSERVED_ARM if unobserved else _GATEWAY_RECONNECT
    check(value, 'response')
    if unobserved:
        _normalize_arm(cast(_wire.ArmStatus, value))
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


_PREFLIGHT_REASON = _shape({'code': _string, 'message': _string})
_PREFLIGHT_RESULT = _shape({
    'ok': _boolean, 'operation': _choice(*get_args(api.MotionOperation)),
    'target': _choice(*get_args(api.TargetTransport)), 'reasons': _list(_PREFLIGHT_REASON),
    'status': _CONTROL_STATUS,
})
_ARM_OBSERVATION_STATUS = _shape({
    'connected': _boolean, 'reconnect_required': _boolean,
    'commissioning': _ARM_COMMISSIONING, 'cached_feedback': _nullable(_ARM_CACHED_FEEDBACK),
})

_RECORD_DEFINITIONS: Dict[Type[Any], _Shape] = {
    api.ControlStatus: _CONTROL_STATUS,
    api.DogStatus: _DOG_STATUS,
    api.DogFeedback: _DOG_FEEDBACK,
    api.DogActionStatus: _DOG_ACTION_FIELDS,
    api.DogSequenceActionStatus: _DOG_SEQUENCE_ACTION,
    api.DogSequenceStatus: _DOG_SEQUENCE,
    api.DogPostureStatus: _DOG_POSTURE,
    api.DogAutonomousStatus: _DOG_AUTONOMOUS,
    api.DogCapabilities: _DOG_CAPABILITIES,
    api.DogActionCapabilities: _DOG_ACTION_CAPABILITIES,
    api.DogActionCapability: cast(_Shape, _DOG_ACTION_CAPABILITIES.optional['forward']),
    api.Velocity: _VELOCITY,
    api.VelocityLimits: _VELOCITY_LIMITS,
    api.SpeedLevels: _SPEED_LEVELS,
    api.ArmStatus: _ARM_STATUS,
    api.ArmCapabilities: _ARM_CAPABILITIES,
    api.ArmDiagnosticOperation: _ARM_DIAGNOSTIC_OPERATION,
    api.SimulatedArmOperation: _SIMULATED_ARM_OPERATION,
    api.ArmHardwareOperation: _HARDWARE_ARM_OPERATION_FIELDS,
    api.ArmSample: _ARM_SAMPLE,
    api.ArmCachedFeedback: _ARM_CACHED_FEEDBACK,
    api.ArmCommissioning: _ARM_COMMISSIONING,
    api.ArmObservationStatus: _ARM_OBSERVATION_STATUS,
    api.ArmPosition: _ARM_POSITION,
    api.ArmJointValues: _ARM_PARTIAL_POSITION,
    api.ObservedArmState: _OBSERVED_ARM,
    api.UnobservedArmState: _UNOBSERVED_ARM,
    api.ArmGatewayReconnect: _GATEWAY_RECONNECT,
    api.CameraSource: _CAMERA_SOURCE,
    api.CameraSourceCatalog: _CAMERA_CATALOG,
    api.CameraHealth: _CAMERA_HEALTH,
    api.ErrorResponse: _ERROR,
    api.AcquireResponse: _ACQUIRE,
    api.PreflightReason: _PREFLIGHT_REASON,
    api.PreflightResult: _PREFLIGHT_RESULT,
}


def record_definition(record_type: Type[Any]) -> _Shape:
    """Return the field checks used to validate and project a public record."""
    return _RECORD_DEFINITIONS[record_type]


_JOINT_TO_WIRE = {'base': 'b', 'shoulder': 's', 'elbow': 'e', 'wrist': 'w', 'hand': 'h'}
_JOINT_FROM_WIRE = {short: name for name, short in _JOINT_TO_WIRE.items()}
DEFAULT_JOG_SPEED = 1.0
_T = TypeVar('_T')


class _RequestShape:
    """The fields owned by one request route; GET has no JSON body."""

    def __init__(self, required: Sequence[str] = (), optional: Sequence[str] = (),
                 *, has_body: bool = True) -> None:
        self.required = frozenset(required)
        self.optional = frozenset(optional)
        self.has_body = has_body

    def body(self, value: Optional[Mapping[str, object]], route: str) -> Optional[Dict[str, object]]:
        if value is None:
            if self.has_body:
                raise ValueError(route + ' requires a JSON object')
            return None
        if not self.has_body or not isinstance(value, Mapping):
            raise ValueError(route + ' does not accept this request body')
        keys = set(value)
        if not self.required.issubset(keys) or keys - self.required - self.optional:
            raise ValueError(route + ' has unexpected or missing request fields')
        return dict(value)


_GET = _RequestShape(has_body=False)
_EMPTY = _RequestShape()
_LEASE_REQUEST = _RequestShape(('lease',))
_STOP_REQUEST = _RequestShape(optional=('lease',))
_MOTION_REQUEST = _RequestShape(('lease', 'seq'))
_IDENTIFIER_REQUEST = _RequestShape(('id',))
_DOG_ACTION_REQUEST = _RequestShape(('lease', 'seq', 'name', 'duration'), ('speed',))
_DOG_ACTION_ITEM = _RequestShape(('name', 'duration'), ('speed',))
_REQUEST_DEFINITIONS: Dict[str, _RequestShape] = {
    'status': _GET,
    'control/acquire': _RequestShape(('owner',)),
    'control/heartbeat': _LEASE_REQUEST,
    'control/release': _LEASE_REQUEST,
    'control/estop': _EMPTY,
    'control/reset': _RequestShape(('revision',)),
    'dog/stand': _MOTION_REQUEST,
    'dog/stand-up': _MOTION_REQUEST,
    'dog/stand-up-if-not': _MOTION_REQUEST,
    'dog/lie-down': _MOTION_REQUEST,
    'dog/lie-down-if-not': _MOTION_REQUEST,
    'dog/set-speed': _RequestShape(('lease', 'seq'), ('level',)),
    'dog/set-autonomous': _RequestShape(('lease', 'seq', 'enabled')),
    'dog/action': _DOG_ACTION_REQUEST,
    'dog/action/status': _IDENTIFIER_REQUEST,
    'dog/action/sequence': _RequestShape(('lease', 'seq', 'actions', 'deadline_monotonic'), ('continue_from',)),
    'dog/velocity': _RequestShape(('lease', 'seq', 'vx', 'vy', 'yaw', 'ttl')),
    'dog/stop': _STOP_REQUEST,
    'arm/jog': _RequestShape(('lease', 'seq', 'joint', 'delta', 'speed'), ('acceleration', 'tolerance')),
    'arm/action': _RequestShape(('lease', 'seq', 'targets', 'duration'), ('speed', 'acceleration', 'tolerance')),
    'arm/operation': _IDENTIFIER_REQUEST,
    'arm/state': _EMPTY,
    'arm/reconnect': _EMPTY,
    'arm/stop': _STOP_REQUEST,
    'camera/sources': _GET,
    'camera/healthz': _GET,
    'camera/snapshot.jpg': _GET,
    'camera/stream.mjpg': _GET,
    'camera/frame': _GET,
    'camera/frames/{id}': _GET,
    'camera/source': _IDENTIFIER_REQUEST,
    'camera/capture': _IDENTIFIER_REQUEST,
}


def _check_dog_request(value: Mapping[str, object], path: str) -> None:
    name = value.get('name')
    if ((name in ('forward', 'backward') and 'speed' in value) or
            (name in ('turn_left', 'turn_right') and 'speed' not in value)):
        raise ValueError(path + ' has a speed inconsistent with the action')


def request_body(route: str, value: Optional[Mapping[str, object]]) -> Optional[Dict[str, object]]:
    """Build the known body for a control or camera request."""
    if route not in _REQUEST_DEFINITIONS:
        raise ValueError('Unsupported request route: ' + route)
    body = _REQUEST_DEFINITIONS[route].body(value, route)
    if body is not None and route == 'dog/action':
        _check_dog_request(body, route)
    if body is not None and route == 'dog/action/sequence':
        actions = body['actions']
        if not isinstance(actions, list):
            raise ValueError(route + '.actions must be an array')
        for item in actions:
            entry = _DOG_ACTION_ITEM.body(item, route + '.actions')
            assert entry is not None
            _check_dog_request(entry, route + '.actions')
    return body


def camera_request_body(path: str, value: Optional[Mapping[str, object]]) -> Optional[Dict[str, object]]:
    route = 'camera/frames/{id}' if path.startswith('/frames/') else 'camera' + path
    return request_body(route, value)


def owned_request_body(route: str, values: Mapping[str, object], lease: str,
                       sequence: Optional[int]) -> Dict[str, object]:
    """Attach an owner's lease and sequence after local validation."""
    if 'lease' in values or 'seq' in values:
        raise ValueError('Motion parameters cannot replace lease or sequence')
    body = dict(values, lease=lease)
    if sequence is not None:
        body['seq'] = sequence
    result = request_body(route, body)
    assert result is not None
    # Check JSON encodability before the owner consumes the sequence number.
    json.dumps(result, allow_nan=False)
    return result


def joint_to_wire(joint: api.ArmJoint) -> _wire.ArmJoint:
    if not isinstance(joint, str) or joint not in _JOINT_TO_WIRE:
        raise ValueError('joint must be base, shoulder, elbow, wrist or hand')
    return cast(_wire.ArmJoint, _JOINT_TO_WIRE[joint])


def targets_to_wire(targets: api.ArmTargets) -> Dict[_wire.ArmJoint, Angle]:
    if not isinstance(targets, api.ArmTargets):
        raise TypeError('targets must be an ArmTargets dataclass')
    return {joint_to_wire(cast(api.ArmJoint, field.name)): cast(Angle, getattr(targets, field.name))
            for field in fields(targets) if getattr(targets, field.name) is not None}


def dog_action_parameters(name: _wire.DogActionName, speed: Optional[float],
                          duration: float) -> Dict[str, object]:
    """Normalize one dog action for preflight, submission, or a batch."""
    values: Dict[str, object] = {'name': name, 'duration': duration}
    if name in ('turn_left', 'turn_right'):
        values['speed'] = .2 if speed is None else speed
    elif speed is not None:
        # Keep invalid translation speeds visible to the parameter validator.
        values['speed'] = speed
    return values


def _arm_angle_values(angles: Sequence[Angle], speed: Optional[Angle],
                      acceleration: Optional[Angle]) -> List[float]:
    return _degrees(list(angles) + ([speed] if speed is not None else []) +
                    ([acceleration] if acceleration is not None else []))


def arm_jog_parameters(joint: _wire.ArmJoint, delta: Angle, speed: Optional[Angle],
                       acceleration: Optional[Angle], tolerance: Angle) -> Dict[str, object]:
    converted = iter(_arm_angle_values([delta], speed, acceleration))
    values: Dict[str, object] = {'joint': joint, 'delta': next(converted),
                                 'speed': next(converted) if speed is not None else DEFAULT_JOG_SPEED}
    if acceleration is not None:
        values['acceleration'] = next(converted)
    values['tolerance'] = _degrees([tolerance])[0]
    return values


def arm_action_parameters(targets: Mapping[_wire.ArmJoint, Angle], duration: float,
                          speed: Optional[Angle], acceleration: Optional[Angle],
                          tolerance: Angle) -> Dict[str, object]:
    copied = dict(targets)
    converted = iter(_arm_angle_values(list(copied.values()), speed, acceleration))
    values: Dict[str, object] = {'targets': {joint: next(converted) for joint in copied},
                                 'duration': duration}
    if speed is not None:
        values['speed'] = next(converted)
    if acceleration is not None:
        values['acceleration'] = next(converted)
    values['tolerance'] = _degrees([tolerance])[0]
    return values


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
        if api.SimulatedArmOperation in choices:
            return cast(_T, from_wire(_arm_operation_type(value, 'response'), value))
        if api.ObservedArmState in choices:
            return cast(_T, from_wire(_arm_state_type(value, 'response'), value))
        if api.ArmGatewayReconnect in choices:
            return cast(_T, from_wire(_arm_reconnect_type(value, 'response'), value))
        raise TypeError('Unsupported record union: {}'.format(record_type))
    if origin in (list,):
        return cast(_T, [from_wire(args[0], item) for item in value])
    if isinstance(record_type, type) and is_dataclass(record_type):
        if record_type in (api.ArmPosition, api.ArmJointValues):
            value = {_JOINT_FROM_WIRE[key]: item for key, item in value.items() if key in _JOINT_FROM_WIRE}
        hints = _hints(record_type)
        values = {}
        definition = _RECORD_DEFINITIONS.get(record_type)
        names = (tuple(definition.required) + tuple(definition.optional) if definition is not None
                 else tuple(field.name for field in fields(record_type)))
        if record_type in (api.ArmPosition, api.ArmJointValues):
            names = tuple(_JOINT_FROM_WIRE[name] for name in names)
        for name in names:
            if name not in value or name not in hints:
                continue
            item = value[name]
            if name == 'joint' and record_type in (api.ArmDiagnosticOperation, api.ArmHardwareOperation):
                item = _JOINT_FROM_WIRE[item]
            elif name == 'joints' and record_type is api.ArmCapabilities:
                item = [_JOINT_FROM_WIRE[joint] for joint in item]
            else:
                item = from_wire(hints[name], item)
            values[name] = item
        return cast(_T, record_type(**values))
    return cast(_T, value)


def to_wire(value: Any) -> Any:
    """Convert a public record to protocol data, retaining required null fields."""
    if isinstance(value, (list, tuple)):
        return [to_wire(item) for item in value]
    if is_dataclass(value) and not isinstance(value, type):
        record_type = type(value)
        result: Dict[str, Any] = {}
        record_fields = {field.name: field for field in fields(value)}
        definition = _RECORD_DEFINITIONS.get(record_type)
        names = (tuple(definition.required) + tuple(definition.optional) if definition is not None
                 else tuple(record_fields))
        for wire_name in names:
            field_name = (_JOINT_FROM_WIRE[wire_name]
                          if record_type in (api.ArmPosition, api.ArmJointValues) else wire_name)
            field = record_fields[field_name]
            item = getattr(value, field.name)
            if item is None and field.default is not MISSING:
                continue
            key = _JOINT_TO_WIRE[field.name] if record_type in (api.ArmPosition, api.ArmJointValues, api.ArmTargets) else field.name
            if field.name == 'joint' and record_type in (api.ArmDiagnosticOperation, api.ArmHardwareOperation):
                item = joint_to_wire(item)
            elif field.name == 'joints' and record_type is api.ArmCapabilities:
                item = [joint_to_wire(joint) for joint in item]
            else:
                item = to_wire(item)
            result[key] = item
        return result
    if isinstance(value, dict):
        raise TypeError('public structured values must use dataclasses')
    return value
