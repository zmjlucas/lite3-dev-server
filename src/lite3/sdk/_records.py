"""SDK response normalization and public record conversion."""
from dataclasses import MISSING, fields, is_dataclass
from functools import lru_cache
from typing import Any, Dict, List, Mapping, Optional, Sequence, Type, TypeVar, Union, cast, get_args, get_origin, get_type_hints

from . import api
from .angles import Angle, _degrees
from lite3.protocol import arm_validation as arm_records
from lite3.protocol import camera_validation as camera_records
from lite3.protocol import control_validation as control_records
from lite3.protocol import dog_validation as dog_records
from lite3.protocol import speaker as speaker_records
from lite3.protocol.dog import DEFAULT_TRANSLATION_SPEED, DEFAULT_TURN_SPEED
from lite3.protocol import wire as _wire
from lite3.protocol._fields import _Shape
from lite3.protocol.arm_validation import arm_operation as arm_operation
from lite3.protocol.camera_validation import camera_health as camera_health, camera_sources as camera_sources
from lite3.protocol.control_validation import error_response as error_response
from lite3.protocol.dog_validation import dog_action_status as dog_action_status, dog_capabilities as dog_capabilities
from lite3.protocol.speaker import speaker_sent as speaker_sent, speaker_status as speaker_status
from lite3.protocol.requests import request_body as request_body, camera_request_body as camera_request_body, owned_request_body as owned_request_body
from lite3.protocol.wire import AcquireResponse, ArmReconnectResponse, ArmState, ControlStatus


def _normalize_arm(arm: _wire.ArmStatus) -> None:
    if 'hardware_capabilities' in arm:
        arm['capabilities'] = arm['hardware_capabilities']
    if 'hardware_operation' in arm:
        arm['operation'] = arm['hardware_operation']


def control_status(value: object) -> ControlStatus:
    status = control_records.control_status(value)
    _normalize_arm(status['arm'])
    return status


def acquire(value: object) -> AcquireResponse:
    response = control_records.acquire(value)
    _normalize_arm(response['status']['arm'])
    return response


def _arm_operation_type(value: object, path: str) -> Type[Any]:
    if isinstance(value, dict) and value.get('kind') == 'adaptive_elasticity':
        return api.ArmElasticityOperation
    return api.ArmHardwareOperation if arm_records.is_hardware_operation(value, path) else api.ArmDiagnosticOperation


def _arm_state_type(value: object, path: str) -> Type[Any]:
    return api.ObservedArmState if arm_records.is_observed_arm(value, path) else api.UnobservedArmState


def arm_state(value: object) -> ArmState:
    state = arm_records.arm_state(value)
    if state['observed'] is False:
        _normalize_arm(cast(_wire.ArmStatus, state))
    return state


def _arm_reconnect_type(value: object, path: str) -> Type[Any]:
    return api.UnobservedArmState if arm_records.is_unobserved_reconnect(value, path) else api.ArmGatewayReconnect


def arm_reconnect(value: object) -> ArmReconnectResponse:
    state = arm_records.arm_reconnect(value)
    if arm_records.is_unobserved_reconnect(state):
        _normalize_arm(cast(_wire.ArmStatus, state))
    return state


_RECORD_DEFINITIONS: Dict[Type[Any], _Shape] = {
    api.ControlStatus: control_records._CONTROL_STATUS,
    api.DogStatus: dog_records._DOG_STATUS,
    api.SpeakerStatus: speaker_records._SPEAKER_STATUS,
    api.DogFeedback: dog_records._DOG_FEEDBACK,
    api.DogActionStatus: dog_records._DOG_ACTION_FIELDS,
    api.DogSequenceActionStatus: dog_records._DOG_SEQUENCE_ACTION,
    api.DogSequenceStatus: dog_records._DOG_SEQUENCE,
    api.DogPostureStatus: dog_records._DOG_POSTURE,
    api.DogAutonomousStatus: dog_records._DOG_AUTONOMOUS,
    api.DogCrawlStatus: dog_records._DOG_CRAWL,
    api.DogCapabilities: dog_records._DOG_CAPABILITIES,
    api.DogActionCapabilities: dog_records._DOG_ACTION_CAPABILITIES,
    api.DogActionCapability: cast(_Shape, dog_records._DOG_ACTION_CAPABILITIES.optional['forward']),
    api.Velocity: dog_records._VELOCITY,
    api.VelocityLimits: dog_records._VELOCITY_LIMITS,
    api.ArmStatus: arm_records._ARM_STATUS,
    api.ArmCapabilities: arm_records._ARM_CAPABILITIES,
    api.ArmDiagnosticOperation: arm_records._ARM_DIAGNOSTIC_OPERATION,
    api.ArmHardwareOperation: arm_records._HARDWARE_ARM_OPERATION_FIELDS,
    api.ArmElasticityOperation: arm_records._ARM_ELASTICITY_OPERATION_FIELDS,
    api.ArmSample: arm_records._ARM_SAMPLE,
    api.ArmCachedFeedback: arm_records._ARM_CACHED_FEEDBACK,
    api.ArmCommissioning: arm_records._ARM_COMMISSIONING,
    api.ArmObservationStatus: arm_records._ARM_OBSERVATION_STATUS,
    api.ArmPosition: arm_records._ARM_POSITION,
    api.ArmJointValues: arm_records._ARM_PARTIAL_POSITION,
    api.ObservedArmState: arm_records._OBSERVED_ARM,
    api.UnobservedArmState: arm_records._UNOBSERVED_ARM,
    api.ArmGatewayReconnect: arm_records._GATEWAY_RECONNECT,
    api.CameraSource: camera_records._CAMERA_SOURCE,
    api.CameraSourceCatalog: camera_records._CAMERA_CATALOG,
    api.CameraHealth: camera_records._CAMERA_HEALTH,
    api.ErrorResponse: control_records._ERROR,
    api.AcquireResponse: control_records._ACQUIRE,
    api.PreflightReason: control_records._PREFLIGHT_REASON,
    api.PreflightResult: control_records._PREFLIGHT_RESULT,
}


def record_definition(record_type: Type[Any]) -> _Shape:
    """Return the field checks used to validate and project a public record."""
    return _RECORD_DEFINITIONS[record_type]


_JOINT_TO_WIRE = {'base': 'b', 'shoulder': 's', 'elbow': 'e', 'wrist': 'w', 'hand': 'h'}


_JOINT_FROM_WIRE = {short: name for name, short in _JOINT_TO_WIRE.items()}


DEFAULT_JOG_SPEED = 1.0


_T = TypeVar('_T')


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
                          duration: float, *, timeout: Optional[float] = None,
                          preparation_timeout: Optional[float] = None) -> Dict[str, object]:
    """Normalize one dog action for preflight, submission, or a batch."""
    default = DEFAULT_TRANSLATION_SPEED if name in ('forward', 'backward') else DEFAULT_TURN_SPEED
    values: Dict[str, object] = {'name': name, 'duration': duration, 'speed': default if speed is None else speed}
    if timeout is not None:
        values['timeout'] = timeout
    if preparation_timeout is not None:
        values['preparation_timeout'] = preparation_timeout
    return values


def _arm_angle_values(angles: Sequence[Angle], speed: Optional[Angle],
                      acceleration: Optional[Angle]) -> List[float]:
    return _degrees(list(angles) + ([speed] if speed is not None else []) +
                    ([acceleration] if acceleration is not None else []))


def arm_jog_parameters(joint: _wire.ArmJoint, delta: Angle, speed: Optional[Angle],
                       acceleration: Optional[Angle], tolerance: Angle, timeout: float = 30.0) -> Dict[str, object]:
    converted = iter(_arm_angle_values([delta], speed, acceleration))
    values: Dict[str, object] = {'joint': joint, 'delta': next(converted),
                                 'speed': next(converted) if speed is not None else DEFAULT_JOG_SPEED}
    if acceleration is not None:
        values['acceleration'] = next(converted)
    values['tolerance'] = _degrees([tolerance])[0]
    values['timeout'] = timeout
    return values


def arm_action_parameters(targets: Mapping[_wire.ArmJoint, Angle], speed: Optional[Angle],
                          acceleration: Optional[Angle], tolerance: Angle,
                          interpolation: Optional[str] = None, timeout: float = 30.0) -> Dict[str, object]:
    copied = dict(targets)
    converted = iter(_arm_angle_values(list(copied.values()), speed, acceleration))
    values: Dict[str, object] = {'targets': {joint: next(converted) for joint in copied}}
    if speed is not None:
        values['speed'] = next(converted)
    if acceleration is not None:
        values['acceleration'] = next(converted)
    if interpolation is not None:
        values['interpolation'] = interpolation
    values['tolerance'] = _degrees([tolerance])[0]
    values['timeout'] = timeout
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
        if api.ArmHardwareOperation in choices:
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
