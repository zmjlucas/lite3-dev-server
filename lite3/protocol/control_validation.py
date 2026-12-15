"""Validation for shared control wire responses."""
from typing import cast, get_args

from ._fields import _Fields, _boolean, _choice, _lease, _list, _nullable, _number, _shape, _string
from .arm_validation import _ARM_STATUS
from .dog_validation import _DOG_STATUS
from .common import ControlMode, Environment, ErrorResponse, MotionOperation, TargetTransport
from .control import AcquireResponse, ControlStatus


_CONTROL_CAPABILITIES = _shape({
    'dog': _boolean, 'arm': _boolean, 'concurrent_dog_arm': _boolean,
})


_CONTROL_FIELDS: _Fields = {
    'environment': _choice(*get_args(Environment)),
    'estop': _boolean,
    'safety_revision': _string,
    'lease_active': _boolean,
    'owner': _nullable(_string),
    'capabilities': _CONTROL_CAPABILITIES,
    'deployment_reserved': _boolean,
    'server_monotonic': _number,
    'dog': _DOG_STATUS,
    'arm': _ARM_STATUS,
}


_CONTROL_STATUS = _shape(dict(_CONTROL_FIELDS, mode=_choice(*get_args(ControlMode))))


_ACQUIRE = _shape({'lease': _lease, 'status': _CONTROL_STATUS})


_ERROR = _shape({'error': _string}, {'code': _string})


def control_status(value: object) -> ControlStatus:
    _CONTROL_STATUS(value, 'response')
    return cast(ControlStatus, value)


def acquire(value: object) -> AcquireResponse:
    _ACQUIRE(value, 'response')
    return cast(AcquireResponse, value)


def error_response(value: object) -> ErrorResponse:
    _ERROR(value, 'response')
    return cast(ErrorResponse, value)


_PREFLIGHT_REASON = _shape({'code': _string, 'message': _string})


_PREFLIGHT_RESULT = _shape({
    'ok': _boolean, 'operation': _choice(*get_args(MotionOperation)),
    'target': _choice(*get_args(TargetTransport)), 'reasons': _list(_PREFLIGHT_REASON),
    'status': _CONTROL_STATUS,
})
