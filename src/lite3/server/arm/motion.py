"""Asynchronous R5 motion using one local or SSH serial owner."""
import copy
import math
import secrets
import sys
import threading
import time

from lite3.server.arm.gateway import ArmGateway, ArmGatewayError, FEEDBACK_FRESH_S
from lite3.server.arm.worker import command_speed, command_target, finite_number, validate_device


JOINTS = frozenset('bsewh')
UPDATE_INTERVAL = 0.05
VERIFY_INTERVAL = 0.05
_DEFAULT_COMPLETION_FREQUENCY = object()
DEFAULT_CONTROLLER_SPEED = 10.0
MAX_PLANNED_SPEED_DEG_S = 359.0
PEAK_PROFILE_SPEED = 1.875
PEAK_PROFILE_ACCELERATION = 10.0 / math.sqrt(3.0)
MAX_FLOAT_LOG = math.log(sys.float_info.max)


def _number(value, name):
    try:
        return finite_number(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError('{} must be a finite number'.format(name)) from None


def _completion_interval(value):
    if value is _DEFAULT_COMPLETION_FREQUENCY:
        return VERIFY_INTERVAL
    frequency = _number(value, 'completion_frequency')
    if frequency <= 0:
        raise ValueError('completion_frequency must be greater than zero')
    return 1.0 / frequency


def _largest_distance_log(start, goal):
    """Return the logarithm of the largest distance, including overflow-sized differences."""
    distances = []
    for joint in JOINTS:
        difference = abs(goal[joint] - start[joint])
        if difference == 0:
            continue
        if math.isfinite(difference):
            distances.append(math.log(difference))
        else:
            larger, smaller = sorted((abs(start[joint]), abs(goal[joint])), reverse=True)
            distances.append(math.log(larger) + math.log1p(smaller / larger))
    return max(distances) if distances else None


def _finite_exp(value, name):
    if value > MAX_FLOAT_LOG:
        raise ValueError('{} cannot be represented'.format(name))
    try:
        return _number(math.exp(value), name)
    except OverflowError:
        raise ValueError('{} cannot be represented'.format(name)) from None


def _motion_profile(start, goal, duration, speed, acceleration):
    distance_log = _largest_distance_log(start, goal)
    if distance_log is None:
        return duration, speed if speed is not None else 1.0
    acceleration_duration = _finite_exp(
        (math.log(PEAK_PROFILE_ACCELERATION) + distance_log - math.log(acceleration)) / 2.0,
        'planned duration')
    duration = max(duration, acceleration_duration)
    planning_speed = speed if speed is not None else MAX_PLANNED_SPEED_DEG_S
    speed_duration = _finite_exp(
        math.log(PEAK_PROFILE_SPEED) + distance_log - math.log(planning_speed), 'planned duration')
    duration = max(duration, speed_duration)
    if speed is None:
        speed = min(MAX_PLANNED_SPEED_DEG_S, _finite_exp(
            math.log(PEAK_PROFILE_SPEED) + distance_log - math.log(duration), 'speed'))
        if speed == 0:
            speed = 1.0
    return duration, speed


def _smooth_fraction(fraction):
    # The quintic has zero velocity and acceleration at both endpoints.
    if fraction > 0.5:
        return 1.0 - _smooth_fraction(1.0 - fraction)
    return fraction ** 3 * (10.0 + fraction * (-15.0 + 6.0 * fraction))


def _interpolate(start, goal, fraction):
    if start == goal:
        return start
    value = _number((1.0 - fraction) * start + fraction * goal, 'target')
    return min(max(start, goal), max(min(start, goal), value))


class _Cancelled(Exception):
    pass


class _Operation:
    def __init__(self, requested, duration, lease_deadline, joint=None, delta=None, speed=None,
                 acceleration=10.0, tolerance=5.0, interpolation=None, completion_interval=VERIFY_INTERVAL):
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
        self.cancel = threading.Event()
        self.writing = False
        self.state = {'operation_id': secrets.token_hex(12), 'kind': 'hardware_targets',
                      'simulated': False, 'phase': 'preflight', 'reason': None,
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
        self.cancel = threading.Event()
        self.writing = False
        self.state = {'operation_id': secrets.token_hex(12), 'kind': 'adaptive_elasticity',
                      'enabled': enabled, 'phase': 'preflight', 'reason': None, 'writes': 0,
                      'hold_status': 'not_needed', 'stop_verified': False}


class ArmMotionGateway:
    """One motion owner; cancellation prevents starting additional target writes.

    A serial or SSH write already submitted when cancellation arrives can still
    take effect. Controller position feedback does not verify physical stopping.
    """

    def __init__(self, device, host=None, clock=time.monotonic, transport=None):
        self.device = validate_device(device)
        self._clock = clock
        self._transport = transport if transport is not None else ArmGateway(device=device, host=host, clock=clock)
        self._gate = threading.Condition()
        self._active = None
        self._last = None
        self._busy = False
        self._reading = False
        self._closed = False
        self._failed = False
        self._targets = None
        self._reason = None

    def status(self):
        transport = self._transport.status()
        with self._gate:
            return {'motion_enabled': not self._closed and not self._failed,
                    'reason': self._reason, 'connected': transport['connected'],
                    'reconnect_required': self._failed or transport['reconnect_required'],
                    'cached_feedback': transport.get('cached_feedback'),
                    'targets_initialized': self._targets is not None,
                    'gripper_initialized': self._targets is not None,
                    'active_operation': copy.deepcopy(self._active.state) if self._active else None,
                    'last_operation': copy.deepcopy(self._last.state) if self._last else None}

    def _available(self, allow_read=False):
        if self._closed:
            raise ArmGatewayError('Arm gateway is closed.')
        if self._failed:
            raise ArmGatewayError('Arm transport failed; explicit reconnect required.')
        if (self._busy and not (allow_read and self._reading)) or self._active is not None:
            raise ArmGatewayError('Arm gateway is busy.')

    def read_state(self):
        with self._gate:
            self._available()
            self._busy = True
            self._reading = True
        return self.read_reserved_observation()

    def reserve_observation(self):
        """Reserve an idle gateway without waiting for device I/O."""
        with self._gate:
            if self._closed or self._failed or self._busy or self._active is not None:
                return False
            self._busy = True
            self._reading = True
            return True

    def read_reserved_observation(self):
        """Read one sample after reserving the gateway."""
        try:
            state = self._transport.read_state()
            with self._gate:
                return dict(state, motion_enabled=not self._closed and not self._failed,
                            reason=self._reason)
        except Exception:
            with self._gate:
                self._failed = True
                self._targets = None
                self._reason = 'Arm read failed; explicit reconnect required.'
            raise ArmGatewayError(self._reason) from None
        finally:
            with self._gate:
                self._busy = False
                self._reading = False
                self._gate.notify_all()

    def reconnect(self):
        with self._gate:
            if self._closed:
                raise ArmGatewayError('Arm gateway is closed.')
            if self._busy or self._active:
                raise ArmGatewayError('Arm gateway is busy.')
            self._busy = True
            self._targets = None
        try:
            self._transport.reconnect()
            with self._gate:
                self._failed = False
                self._reason = None
                return {'connected': False, 'reconnect_required': False,
                        'motion_enabled': False,
                        'reason': 'Set all five joint targets using arm/action first.'}
        except Exception:
            with self._gate:
                self._failed = True
                self._reason = 'Arm reconnect failed; explicit reconnect required.'
            raise ArmGatewayError(self._reason) from None
        finally:
            with self._gate:
                self._busy = False
                self._gate.notify_all()

    def operation(self, operation_id):
        with self._gate:
            operation = self._active or self._last
            if operation is None or operation.state['operation_id'] != operation_id:
                raise KeyError('Unknown arm operation.')
            return copy.deepcopy(operation.state)

    def _start(self, operation):
        with self._gate:
            self._available(allow_read=True)
            if not math.isfinite(operation.lease_deadline) or operation.lease_deadline <= self._clock():
                raise ArmGatewayError('Arm lease expired.')
            if isinstance(operation, _Operation) and self._targets is None and (operation.joint is not None or set(operation.requested) != JOINTS):
                raise ArmGatewayError('Set all five joint targets using arm/action first.')
            if isinstance(operation, _Operation) and self._targets is None and operation.interpolation is not None:
                raise ArmGatewayError('Interpolation requires saved five-joint targets.')
            if isinstance(operation, _Operation) and operation.joint is not None:
                command_target(operation.joint, self._targets[operation.joint] + operation.delta)
            self._active = operation
            worker = threading.Thread(target=self._run, args=(operation,), name='r5-motion', daemon=True)
            try:
                worker.start()
            except BaseException:
                self._active = None
                raise
            return copy.deepcopy(operation.state)

    def action(self, targets, lease_deadline, speed=None, acceleration=10.0, tolerance=5.0,
               *, speed_is_explicit=False, interpolation=None, completion_frequency=_DEFAULT_COMPLETION_FREQUENCY):
        if not isinstance(targets, dict) or not targets or set(targets) - JOINTS:
            raise ValueError('targets must contain supported arm joints')
        values = {axis: command_target(axis, _number(value, axis)) for axis, value in targets.items()}
        if interpolation is not None and interpolation != 'quintic':
            raise ValueError('Unsupported arm interpolation')
        # A supplied request speed must be numeric.
        if speed is not None or speed_is_explicit:
            speed = command_speed(_number(speed, 'speed'))
        else:
            speed = DEFAULT_CONTROLLER_SPEED
        acceleration = _number(acceleration, 'acceleration')
        if acceleration <= 0:
            raise ValueError('acceleration must be greater than zero')
        tolerance = _number(tolerance, 'tolerance')
        if tolerance < 0:
            raise ValueError('tolerance must be nonnegative')
        interval = _completion_interval(completion_frequency)
        return self._start(_Operation(values, 0.0, lease_deadline, speed=speed,
                                      acceleration=acceleration, tolerance=tolerance,
                                      interpolation=interpolation, completion_interval=interval))

    def set_adaptive_elasticity(self, enabled, lease_deadline):
        if type(enabled) is not bool:
            raise ValueError('enabled must be a boolean')
        return self._start(_ElasticityOperation(enabled, lease_deadline))

    def jog(self, joint, delta, speed, lease_deadline, acceleration=10.0, tolerance=5.0,
            completion_frequency=_DEFAULT_COMPLETION_FREQUENCY):
        if not isinstance(joint, str) or joint not in JOINTS:
            raise ValueError('Unsupported arm joint')
        delta, speed = _number(delta, 'delta'), command_speed(_number(speed, 'speed'))
        acceleration = _number(acceleration, 'acceleration')
        if acceleration <= 0:
            raise ValueError('acceleration must be greater than zero')
        tolerance = _number(tolerance, 'tolerance')
        if tolerance < 0:
            raise ValueError('tolerance must be nonnegative')
        interval = _completion_interval(completion_frequency)
        duration = abs(delta) / speed
        if not math.isfinite(duration):
            raise ValueError('Arm duration must be finite')
        return self._start(_Operation({}, duration, lease_deadline, joint, delta, speed, acceleration, tolerance,
                                      interpolation='quintic', completion_interval=interval))

    def _cancel(self, operation, reason):
        if not operation.cancel.is_set():
            operation.state.update(phase='stopping', reason=reason)
            if operation.writing or operation.state['writes']:
                operation.state['hold_status'] = 'unavailable'
            operation.cancel.set()
            self._gate.notify_all()

    def renew(self, deadline):
        with self._gate:
            operation = self._active
            if operation and not operation.cancel.is_set():
                now = self._clock()
                if now >= operation.lease_deadline or not math.isfinite(deadline) or deadline <= now:
                    self._cancel(operation, 'lease_expired')
                else:
                    operation.lease_deadline = deadline

    def stop(self, reason='stop'):
        with self._gate:
            if self._active:
                self._cancel(self._active, reason)
                return copy.deepcopy(self._active.state)
            return None

    def _check(self, operation):
        if self._clock() >= operation.lease_deadline:
            self._cancel(operation, 'lease_expired')
        if operation.cancel.is_set():
            raise _Cancelled()

    def _write(self, operation, targets, speed):
        with self._gate:
            self._check(operation)
            operation.writing = True
        try:
            if isinstance(operation, _ElasticityOperation):
                self._transport.set_adaptive_elasticity(operation.enabled)
            else:
                self._transport.write_targets(targets, speed, operation.acceleration)
        except Exception:
            with self._gate:
                operation.writing = False
                operation.state['hold_status'] = 'unavailable'
            raise
        with self._gate:
            # Publish the acknowledgement and clear the in-flight flag together,
            # so a concurrent stop always sees that a write may need holding.
            operation.writing = False
            operation.state['writes'] += 1
            if isinstance(operation, _Operation):
                self._targets = None if self._closed else dict(targets)
                operation.state['commanded_position_deg'] = dict(targets)
            else:
                # The mode change can allow joints to leave their last targets.
                self._targets = None
            operation.state['hold_status'] = 'unavailable'
            self._check(operation)

    def _verify_target(self, operation, goal, preflight=False):
        joints = {operation.joint} if operation.joint is not None else set(operation.requested)
        while True:
            with self._gate:
                self._check(operation)
            started = self._clock()
            feedback = self._transport.read_state()
            positions = feedback.get('position_deg') if isinstance(feedback, dict) else None
            if (not isinstance(feedback, dict) or feedback.get('observed') is not True or
                    not isinstance(positions, dict) or set(positions) != JOINTS or
                    type(feedback.get('moving')) is not bool):
                raise ValueError('Arm feedback does not contain observed positions and movement')
            positions = {joint: _number(positions[joint], joint) for joint in JOINTS}
            with self._gate:
                self._check(operation)
                now = self._clock()
                if now - started <= FEEDBACK_FRESH_S:
                    operation.state['observed_position_deg'] = dict(positions)
                    operation.state['observed_moving'] = feedback['moving']
                    within_tolerance = all(abs(positions[joint] - goal[joint]) <= operation.tolerance
                                           for joint in joints)
                    if preflight and not within_tolerance:
                        return False
                    if not feedback['moving']:
                        return within_tolerance
            remaining = max(0.0, operation.completion_interval - (self._clock() - started))
            operation.cancel.wait(min(remaining, threading.TIMEOUT_MAX))

    def _run(self, operation):
        phase, reason = 'commanded_unverified', None
        try:
            with self._gate:
                while self._reading:
                    self._check(operation)
                    self._gate.wait(timeout=max(0.0, operation.lease_deadline - self._clock()))
                self._check(operation)
                if self._failed:
                    raise ArmGatewayError('Arm transport failed; explicit reconnect required.')
                if isinstance(operation, _ElasticityOperation):
                    operation.state['phase'] = 'moving'
                else:
                    operation.state['phase'] = 'preflight'
            if isinstance(operation, _ElasticityOperation):
                self._write(operation, None, None)
                reason = 'Adaptive elasticity command sent; controller state is unverified.'
                return
            with self._gate:
                self._check(operation)
                initial = self._targets is None
                speed = operation.speed if operation.speed is not None else DEFAULT_CONTROLLER_SPEED
                if initial:
                    # The first request supplies a complete target.
                    goal = dict(operation.requested)
                    start = None
                else:
                    start = dict(self._targets)
                    goal = dict(start)
                    if operation.joint is not None:
                        goal[operation.joint] = _number(goal[operation.joint] + operation.delta, 'target')
                    else:
                        goal.update(operation.requested)
                duration = operation.duration
                if operation.interpolation is not None:
                    duration, speed = _motion_profile(start, goal, duration, operation.speed,
                                                      operation.acceleration)
                if not math.isfinite(speed):
                    raise ValueError('Arm speed must be finite')
                operation.state.update(target_position_deg=dict(goal), controller_speed=speed,
                                       planned_duration=duration if operation.interpolation is not None else None)
            if operation.joint is None and self._verify_target(operation, goal, preflight=True):
                with self._gate:
                    self._check(operation)
                    if initial:
                        self._targets = dict(goal)
                phase = 'completed'
                reason = 'Arm action skipped: requested targets are within tolerance.'
                return
            with self._gate:
                self._check(operation)
                operation.state['phase'] = 'moving'
            started = self._clock()
            if operation.interpolation is None:
                self._write(operation, goal, speed)
            while operation.interpolation is not None:
                with self._gate:
                    self._check(operation)
                    elapsed = max(0.0, self._clock() - started)
                    fraction = 1.0 if duration <= 0 else min(1.0, elapsed / duration)
                    fraction = _smooth_fraction(fraction)
                    targets = {j: _interpolate(start[j], goal[j], fraction) for j in JOINTS}
                    if fraction >= 1.0:
                        targets = dict(goal)
                self._write(operation, targets, speed)
                if fraction >= 1.0:
                    break
                operation.cancel.wait(min(UPDATE_INTERVAL, max(0.0, duration - elapsed)))
            if self._verify_target(operation, goal):
                phase = 'completed'
            else:
                phase = 'commanded_out_of_tolerance'
                reason = 'Arm stopped outside the target tolerance.'
        except _Cancelled:
            phase = 'cancelled'
        except Exception as error:
            phase = 'fault'
            reason = str(error) or 'Arm transport failed.'
            with self._gate:
                self._failed = True
                self._targets = None
                self._reason = 'Arm operation failed; explicit reconnect required.'
                if operation.writing or operation.state['writes']:
                    operation.state['hold_status'] = 'unavailable'
        finally:
            with self._gate:
                if phase in ('completed', 'commanded_unverified', 'commanded_out_of_tolerance'):
                    try:
                        self._check(operation)
                    except _Cancelled:
                        phase = 'cancelled'
                        reason = None
                operation.state.update(phase=phase, reason=reason or operation.state['reason'])
                self._last, self._active = operation, None
                closed = self._closed
                self._gate.notify_all()
            if closed:
                self._transport.close()

    def close(self):
        with self._gate:
            if self._closed:
                return
            self._closed = True
            self._reason = 'Arm gateway is closed.'
            self._targets = None
            if self._active:
                self._cancel(self._active, 'shutdown')
                return
        self._transport.close()
