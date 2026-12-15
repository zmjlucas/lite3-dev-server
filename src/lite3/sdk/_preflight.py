"""Read-only action decisions from a validated snapshot and explicit intent."""
from typing import List, Mapping, Optional, get_args

from . import _records
from ._defaults import get_default_strict
from lite3.protocol.dog import DOG_ACTIONS
from lite3.protocol.verification import balance_lost, feedback_missing
from lite3.protocol.wire import (
    ControlStatus, MotionOperation, PreflightReason,
    PreflightResult, TargetTransport,
)
from ._validation import _validate_parameters
from ._posture import posture_source


def check_preflight(status: ControlStatus, operation: MotionOperation, target: TargetTransport, *,
                    owns_lease: bool = False, strict: Optional[bool] = None,
                    parameters: Optional[Mapping[str, object]] = None) -> PreflightResult:
    """Return blockers without I/O or mutation; a snapshot grants no ownership.

    ``owns_lease`` means the caller holds the private lease from acquisition.
    Check acquisition separately from preparation and action readiness. An
    acquisition response is checked with ``owns_lease=True``; a prospective
    acquisition uses False. DevClient.preflight always checks prospective work.
    The server validates the current state again when a command arrives.
    ``parameters=None`` checks readiness; a mapping also checks request values.
    """
    if strict is None:
        strict = get_default_strict()
    if target not in get_args(TargetTransport):
        raise ValueError('target must be hardware')
    if operation not in get_args(MotionOperation):
        raise ValueError('Unsupported preflight operation')
    if not isinstance(owns_lease, bool):
        raise ValueError('owns_lease must be boolean')
    status = _records.control_status(status)
    reasons: List[PreflightReason] = []

    def block(code: str, message: str) -> None:
        reasons.append({'code': code, 'message': message})

    if status['mode'] != 'hardware':
        block('control_' + status['mode'], 'Control mode is ' + status['mode'])
    if status['estop']:
        block('estop_latched', 'Software emergency stop is latched; inspect status and reset explicitly')
    dog, arm = status['dog'], status['arm']
    if dog['error'] is not None:
        block('control_error', dog['error'])

    if operation == 'acquire' and not owns_lease:
        if status['deployment_reserved']:
            block('deployment_reserved', 'A release is being activated')
        if status['lease_active']:
            block('lease_busy', 'Control already has an active lease')
    elif not owns_lease or not status['lease_active']:
        block('lease_required', 'An explicitly acquired, active lease is required')

    active_arm = arm.get('hardware_operation')
    arm_busy = active_arm is not None and active_arm['phase'] in ('preflight', 'moving', 'stopping')
    elasticity = arm.get('elasticity_operation')
    arm_busy = arm_busy or (elasticity is not None and elasticity['phase'] in ('preflight', 'moving', 'stopping'))
    if operation == 'acquire':
        if dog['phase'] == 'stopping':
            block('stop_in_progress', 'Wait for the bounded dog stop attempt')
        if arm_busy:
            block('arm_busy', 'An arm operation is still active')
    elif operation.startswith('dog/'):
        feedback = dog['feedback']
        missing_allowed = not strict and feedback_missing(feedback)
        if balance_lost(feedback):
            block('dog_unbalanced', 'Dog lost balance')
        if not dog['motion_enabled']:
            block('capability_unavailable', 'Dog output is unavailable')
        action = dog['action']
        if action is not None and action['phase'] == 'running':
            block('action_running', 'Stop the current timed dog action before further motion')
        if operation in ('dog/stand-up', 'dog/stand-up-if-not', 'dog/lie-down', 'dog/lie-down-if-not'):
            if dog['phase'] not in ('disarmed', 'ready'):
                block('dog_busy', 'Stop current motion or wait for posture completion')
            posture = feedback.get('posture', 'unknown')
            destination = 'lying' if operation.startswith('dog/lie-down') else 'standing'
            if posture_source(feedback, destination) is None:
                block('feedback_unavailable', 'Fresh stationary posture feedback is required')
            if posture == destination and not operation.endswith('-if-not'):
                hint = 'lie_down_if_not' if destination == 'lying' else 'stand_up_if_not'
                block('already_at_target', 'Dog is already {}. Call {}() explicitly.'.format(destination, hint))
        elif operation == 'dog/toggle-crawl':
            if not dog['crawl_supported']:
                block('capability_unavailable', 'Target does not support crawl switching')
            if dog['phase'] not in ('disarmed', 'ready') or (not missing_allowed and posture_source(feedback) != 'standing'):
                block('dog_not_ready', 'Stationary standing feedback is required to toggle crawl')
        elif operation == 'dog/velocity':
            ready = (dog['relaxed_velocity_ready'] if missing_allowed else
                     dog['raw_velocity_ready'] and feedback['motion_ready']
                     and feedback['gait_state'] == 0)
            if dog['phase'] not in ('ready', 'moving') or not ready:
                block('dog_not_ready', 'Prepare low-speed autonomous mode before raw velocity')
        else:
            if dog['phase'] != 'ready':
                block('dog_not_ready', 'Wait for idle readiness after explicit dog preparation')
            caps = dog['capabilities']
            if ((not dog['actions_enabled'] and not missing_allowed)
                    or not any(name in caps['actions'] for name in DOG_ACTIONS)):
                block('capability_unavailable', 'Timed dog actions or their limits are unavailable')
            if not missing_allowed and (not feedback['fresh'] or not feedback['standing'] or not feedback['motion_ready']
                    or not feedback['observed']):
                block('feedback_unavailable', feedback['reason'] or 'Fresh stable standing feedback is required')
    else:
        arm_caps = arm.get('capabilities')
        if not arm['motion_enabled'] or arm_caps is None:
            block('capability_unavailable', arm['reason'] or 'Arm motion is unavailable')
        elif operation == 'arm/adaptive-elasticity':
            if not arm_caps['adaptive_elasticity_supported']:
                block('capability_unavailable', 'Target does not support adaptive elasticity')
        elif not arm_caps['joints']:
            block('capability_unavailable', 'No arm joints are available')
        if arm_busy:
            block('arm_busy', 'An arm operation is still active')

    if parameters is not None:
        try:
            _validate_parameters(operation, parameters, status)
        except ValueError as error:
            block('invalid_parameters', str(error))
    return {'ok': not reasons, 'operation': operation, 'target': target,
            'reasons': reasons, 'status': status}
