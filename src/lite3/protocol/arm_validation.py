"""Validation and variant selection for arm wire responses."""
from typing import cast, get_args

from ._fields import (_Fields, _boolean, _choice, _list, _literal, _nonnegative_integer, _nonnegative_number,
                      _nullable, _number, _object, _positive, _shape, _string)
from .arm import (ArmFeedbackJoint, ArmHardwareOperation, ArmJoint, ArmOperation, ArmReconnectResponse,
                  ArmState)


_ARM_DIAGNOSTIC_AXES = ('b', 'e', 'h')


_ARM_POSITION = _shape(dict.fromkeys(get_args(ArmJoint), _number))


_ARM_FEEDBACK = _shape(dict.fromkeys(get_args(ArmFeedbackJoint), _number))


_ARM_PARTIAL_POSITION = _shape({}, dict.fromkeys(get_args(ArmJoint), _number))


_ARM_SAMPLE = _shape({'position_deg': _ARM_FEEDBACK, 'sample_monotonic': _number})


_ARM_CACHED_FEEDBACK = _shape({
    'position_deg': _ARM_FEEDBACK, 'moving': _boolean, 'sample_monotonic': _number,
    'source': _choice('local_serial', 'ssh_serial'), 'age_s': _nonnegative_number,
    'fresh': _boolean, 'observed': _literal(True),
})


_ARM_COMMISSIONING = _shape({
    'state': _choice('unavailable', 'readonly', 'pending_preflight',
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


_HARDWARE_ARM_OPERATION_FIELDS = _shape({
    'operation_id': _string, 'kind': _choice('hardware_targets'), 'simulated': _literal(False),
    'phase': _choice('preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault',
                     'failed', 'timed_out'),
    'action_started': _boolean, 'timeout_s': _positive,
    'reason': _nullable(_string), 'interpolation': _nullable(_choice('quintic')),
    'requested_targets': _ARM_PARTIAL_POSITION,
    'acceleration_deg_s2': _positive,
    'target_position_deg': _nullable(_ARM_POSITION), 'commanded_position_deg': _nullable(_ARM_POSITION),
    'tolerance_deg': _nonnegative_number, 'observed_position_deg': _nullable(_ARM_FEEDBACK),
    'observed_moving': _nullable(_boolean),
    'writes': _nonnegative_integer, 'hold_status': _choice('not_needed', 'unavailable'),
    'stop_verified': _literal(False),
}, {'joint': _choice(*get_args(ArmJoint)), 'delta_deg': _number, 'speed_deg_s': _number,
    'controller_speed': _number, 'planned_duration': _nullable(_nonnegative_number)})


_ARM_ELASTICITY_OPERATION_FIELDS = _shape({
    'operation_id': _string, 'kind': _choice('adaptive_elasticity'), 'enabled': _boolean,
    'phase': _choice('preflight', 'moving', 'stopping', 'cancelled', 'fault', 'commanded_unverified', 'timed_out'),
    'reason': _nullable(_string), 'writes': _nonnegative_integer,
    'hold_status': _choice('not_needed', 'unavailable'), 'stop_verified': _literal(False),
})


def _validate_preparation_timeout(value: object, path: str) -> None:
    operation = _object(value, path)
    if operation['phase'] != 'timed_out':
        return
    if (operation['writes'] or not operation['reason'] or operation['hold_status'] != 'not_needed'
            or operation.get('action_started') or operation.get('target_position_deg') is not None
            or operation.get('commanded_position_deg') is not None or operation.get('observed_position_deg') is not None
            or operation.get('observed_moving') is not None):
        raise ValueError(path + ' has inconsistent preparation timeout evidence')


def _validate_elasticity_operation(value: object, path: str) -> None:
    _ARM_ELASTICITY_OPERATION_FIELDS(value, path)
    _validate_preparation_timeout(value, path)


def _validate_hardware_arm_operation(value: object, path: str) -> None:
    _HARDWARE_ARM_OPERATION_FIELDS(value, path)
    _validate_preparation_timeout(value, path)
    operation = cast(ArmHardwareOperation, value)
    requested = operation['requested_targets']
    jog_fields = {'joint', 'delta_deg', 'speed_deg_s'} & set(operation)
    if (set(requested) - set(get_args(ArmJoint)) or
            (requested and jog_fields) or
            (not requested and jog_fields != {'joint', 'delta_deg', 'speed_deg_s'})):
        raise ValueError(path + ' has invalid arm operation fields')
    phase = operation['phase']
    if phase not in ('completed', 'failed'):
        return
    target = operation['target_position_deg']
    observed = operation['observed_position_deg']
    if (not operation['action_started'] or observed is None or operation['observed_moving'] is None or
            (operation['writes'] == 0) != (operation['commanded_position_deg'] is None)):
        raise ValueError(path + ' has inconsistent terminal feedback')
    if phase == 'failed' and not operation['reason']:
        raise ValueError(path + ' is missing the failure reason')
    if target is None:
        if phase == 'failed' and jog_fields and operation['writes'] == 0:
            return
        raise ValueError(path + ' is missing the final goal')
    if any(target[axis] != value for axis, value in requested.items()):
        raise ValueError(path + ' has inconsistent requested targets')
    outside = any(abs(observed[axis] - target[axis]) > operation['tolerance_deg'] for axis in get_args(ArmJoint))
    if outside != (phase == 'failed'):
        raise ValueError(path + ' has inconsistent terminal feedback')


def is_hardware_operation(value: object, path: str = 'response') -> bool:
    fields = _object(value, path)
    kind = fields.get('kind')
    if kind is not None and kind not in ('hardware_targets', 'adaptive_elasticity'):
        raise ValueError(path + '.kind has an unsupported value')
    return kind in ('hardware_targets', 'adaptive_elasticity')


def _arm_operation(value: object, path: str) -> None:
    hardware = is_hardware_operation(value, path)
    if hardware and _object(value, path)['kind'] == 'adaptive_elasticity':
        _validate_elasticity_operation(value, path)
    elif hardware:
        _validate_hardware_arm_operation(value, path)
    else:
        _ARM_DIAGNOSTIC_OPERATION(value, path)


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
    'capabilities': _ARM_CAPABILITIES,
    'hardware_operation': _nullable(_validate_hardware_arm_operation),
    'elasticity_operation': _nullable(_validate_elasticity_operation),
}


_ARM_STATUS = _shape(_ARM_FIELDS, _ARM_OPTIONAL)


_OBSERVED_ARM = _shape({
    'observed': _literal(True),
    'position_deg': _ARM_FEEDBACK,
    'moving': _boolean,
    'motion_enabled': _boolean,
    'reason': _nullable(_string),
}, {'sample_monotonic': _number})


_UNOBSERVED_ARM = _shape(dict(_ARM_FIELDS, observed=_literal(False)), _ARM_OPTIONAL)


_GATEWAY_RECONNECT = _shape({
    'connected': _literal(False),
    'reconnect_required': _literal(False),
    'motion_enabled': _boolean,
    'reason': _nullable(_string),
})


_ARM_OBSERVATION_STATUS = _shape({
    'connected': _boolean, 'reconnect_required': _boolean,
    'commissioning': _ARM_COMMISSIONING, 'cached_feedback': _nullable(_ARM_CACHED_FEEDBACK),
})


def is_observed_arm(value: object, path: str = 'response') -> bool:
    return _object(value, path).get('observed') is True


def is_unobserved_reconnect(value: object, path: str = 'response') -> bool:
    return 'observed' in _object(value, path)


def arm_state(value: object) -> ArmState:
    check = _OBSERVED_ARM if is_observed_arm(value) else _UNOBSERVED_ARM
    check(value, 'response')
    return cast(ArmState, value)


def arm_reconnect(value: object) -> ArmReconnectResponse:
    check = _UNOBSERVED_ARM if is_unobserved_reconnect(value) else _GATEWAY_RECONNECT
    check(value, 'response')
    fields = _object(value, 'response')
    if check is _GATEWAY_RECONNECT and fields['motion_enabled'] != (fields['reason'] is None):
        raise ValueError('response has inconsistent reconnect status')
    return cast(ArmReconnectResponse, value)


def arm_operation(value: object) -> ArmOperation:
    _arm_operation(value, 'response')
    return cast(ArmOperation, value)
