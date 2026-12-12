"""State of the active or most recent R5 operation."""
import secrets
import threading

from lite3.server.arm.worker import finite_number


def _number(value, name):
    try:
        return finite_number(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError('{} must be a finite number'.format(name)) from None


def _positive(value, name):
    number = _number(value, name)
    if number <= 0:
        raise ValueError('{} must be greater than zero'.format(name))
    return number


class _Operation:
    def __init__(self, requested, duration, lease_deadline, joint=None, delta=None, speed=None,
                 acceleration=10.0, tolerance=5.0, *, interpolation, completion_interval, timeout):
        timeout = _positive(timeout, 'timeout')
        self.deadline = None
        self.requested = requested
        self.duration = duration
        self.joint = joint
        self.delta = delta
        self.speed = speed
        self.acceleration = acceleration
        self.tolerance = tolerance
        self.interpolation = interpolation
        self.completion_interval = completion_interval
        self.lease_deadline = lease_deadline
        self.preparation_deadline = float('inf')
        self.cancel = threading.Event()
        self.writing = False
        self.state = {'operation_id': secrets.token_hex(12), 'kind': 'hardware_targets',
                      'simulated': False, 'phase': 'preflight', 'reason': None,
                      'action_started': False, 'timeout_s': timeout,
                      'planned_duration': None, 'requested_targets': dict(requested),
                      'interpolation': interpolation,
                      'acceleration_deg_s2': acceleration, 'target_position_deg': None,
                      'commanded_position_deg': None, 'writes': 0,
                      'tolerance_deg': tolerance, 'observed_position_deg': None, 'observed_moving': None,
                      'hold_status': 'not_needed', 'stop_verified': False}
        if joint is not None:
            self.state.update(joint=joint, delta_deg=delta, speed_deg_s=speed)


class _ElasticityOperation:
    def __init__(self, enabled, lease_deadline):
        self.enabled = enabled
        self.lease_deadline = lease_deadline
        self.preparation_deadline = float('inf')
        self.cancel = threading.Event()
        self.writing = False
        self.state = {'operation_id': secrets.token_hex(12), 'kind': 'adaptive_elasticity',
                      'enabled': enabled, 'phase': 'preflight', 'reason': None, 'writes': 0,
                      'hold_status': 'not_needed', 'stop_verified': False}
