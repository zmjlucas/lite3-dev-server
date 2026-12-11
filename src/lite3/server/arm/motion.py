"""Asynchronous R5 motion using one local or SSH serial owner."""
import copy
import math
import secrets
import sys
import threading
import time

from lite3.server.arm.gateway import ArmGateway, ArmGatewayError, FEEDBACK_FRESH_S, warn_observed_limits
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


def _within_tolerance(positions, goal, tolerance):
    return all(abs(positions[joint] - goal[joint]) <= tolerance for joint in JOINTS)


class _Cancelled(Exception):
    pass


class _Operation:
    def __init__(self, requested, duration, lease_deadline, joint=None, delta=None, speed=None,
                 acceleration=10.0, tolerance=5.0, interpolation=None, completion_interval=VERIFY_INTERVAL,
                 timeout=30.0):
        timeout = _number(timeout, 'timeout')
        if timeout <= 0:
            raise ValueError('timeout must be greater than zero')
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
        self._reason = None

    def status(self):
        transport = self._transport.status()
        with self._gate:
            return {'motion_enabled': not self._closed and not self._failed,
                    'reason': self._reason, 'connected': transport['connected'],
                    'reconnect_required': self._failed or transport['reconnect_required'],
                    'cached_feedback': transport.get('cached_feedback'),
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

    def _read_feedback(self):
        feedback = self._transport.read_state()
        # The local/SSH gateway validates the worker reply and logs its limits.
        if isinstance(self._transport, ArmGateway):
            return feedback
        positions = feedback.get('position_deg') if isinstance(feedback, dict) else None
        if (not isinstance(feedback, dict) or feedback.get('observed') is not True or
                not isinstance(positions, dict) or set(positions) != JOINTS or
                type(feedback.get('moving')) is not bool):
            raise ValueError('Arm feedback does not contain observed positions and movement')
        positions = {joint: _number(value, joint) for joint, value in positions.items()}
        warn_observed_limits(positions)
        return dict(feedback, position_deg=positions)

    def read_reserved_observation(self):
        """Read one sample after reserving the gateway."""
        try:
            state = self._read_feedback()
            with self._gate:
                return dict(state, motion_enabled=not self._closed and not self._failed,
                            reason=self._reason)
        except Exception:
            with self._gate:
                self._failed = True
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
        try:
            self._transport.reconnect()
            with self._gate:
                self._failed = False
                self._reason = None
                return {'connected': False, 'reconnect_required': False,
                        'motion_enabled': True, 'reason': None}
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
            self._active = operation
            worker = threading.Thread(target=self._run, args=(operation,), name='r5-motion', daemon=True)
            try:
                worker.start()
            except BaseException:
                self._active = None
                raise
            return copy.deepcopy(operation.state)

    def action(self, targets, lease_deadline, speed=None, acceleration=10.0, tolerance=5.0,
               *, speed_is_explicit=False, interpolation=None, completion_frequency=_DEFAULT_COMPLETION_FREQUENCY,
               timeout=30.0):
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
                                      interpolation=interpolation, completion_interval=interval, timeout=timeout))

    def set_adaptive_elasticity(self, enabled, lease_deadline):
        if type(enabled) is not bool:
            raise ValueError('enabled must be a boolean')
        return self._start(_ElasticityOperation(enabled, lease_deadline))

    def jog(self, joint, delta, speed, lease_deadline, acceleration=10.0, tolerance=5.0,
            completion_frequency=_DEFAULT_COMPLETION_FREQUENCY, timeout=30.0):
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
                                      interpolation='quintic', completion_interval=interval, timeout=timeout))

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
            if isinstance(operation, _Operation) and self._clock() >= operation.deadline:
                return False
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
                operation.state['commanded_position_deg'] = dict(targets)
            operation.state['hold_status'] = 'unavailable'
            self._check(operation)

        return True

    def _wait_for_next_read(self, operation, query_started):
        next_read = query_started + operation.completion_interval
        if operation.deadline is not None:
            next_read = min(next_read, operation.deadline)
        now = self._clock()
        while now < next_read:
            with self._gate:
                self._check(operation)
                wake_at = min(next_read, operation.lease_deadline)
            operation.cancel.wait(min(wake_at - now, threading.TIMEOUT_MAX))
            now = self._clock()

    def _observe(self, operation):
        while True:
            with self._gate:
                self._check(operation)
            started = self._clock()
            feedback = self._read_feedback()
            positions = feedback['position_deg']
            with self._gate:
                self._check(operation)
                now = self._clock()
                if now - started <= FEEDBACK_FRESH_S:
                    if operation.deadline is None:
                        operation.deadline = now + operation.state['timeout_s']
                        operation.state['action_started'] = True
                    operation.state.update(observed_position_deg=positions, observed_moving=feedback['moving'])
                    break
                if operation.deadline is not None and started >= operation.deadline:
                    raise ArmGatewayError('Final arm feedback was stale.')
            self._wait_for_next_read(operation, started)
        return positions, feedback['moving'], started

    def _run_targets(self, operation):
        start, moving, query_started = self._observe(operation)
        goal = dict(start)
        if operation.joint is not None:
            joint = operation.joint
            target = start[joint] + operation.delta
            try:
                goal[joint] = command_target(joint, target)
            except ValueError:
                return 'failed', 'Jog target {} degrees for {} exceeds its command limit.'.format(target, joint)
        else:
            goal.update(operation.requested)
        duration, speed = operation.duration, operation.speed
        if operation.interpolation is not None:
            duration, speed = _motion_profile(start, goal, duration, speed, operation.acceleration)
        skip = operation.joint is None and _within_tolerance(start, goal, operation.tolerance)
        with self._gate:
            self._check(operation)
            operation.state.update(target_position_deg=goal, controller_speed=speed,
                                   planned_duration=duration if operation.interpolation else None)
            if not skip:
                operation.state['phase'] = 'moving'
        if not skip:
            if operation.interpolation is None:
                self._write(operation, goal, speed)
            else:
                started = self._clock()
                while self._clock() < operation.deadline:
                    elapsed = max(0.0, self._clock() - started)
                    fraction = 1.0 if duration <= 0 else _smooth_fraction(min(1.0, elapsed / duration))
                    targets = goal if fraction >= 1.0 else {
                        j: _interpolate(start[j], goal[j], fraction) for j in JOINTS}
                    if not self._write(operation, targets, speed) or fraction >= 1.0:
                        break
                    remaining = min(duration - elapsed, operation.deadline - self._clock())
                    operation.cancel.wait(max(0.0, min(UPDATE_INTERVAL, remaining)))
        positions = start
        needs_read = not skip

        # A query that crosses the deadline cannot replace the final T105.
        # Waits are measured between query starts and end at the deadline.
        while True:
            if needs_read:
                positions, moving, query_started = self._observe(operation)
            at_deadline = needs_read and query_started >= operation.deadline
            now = self._clock()
            if at_deadline or (now < operation.deadline and not moving):
                if _within_tolerance(positions, goal, operation.tolerance):
                    reason = 'Arm action skipped: targets are within tolerance.' if skip else None
                    return 'completed', reason
                reason = ('Arm outside the target tolerance at its deadline.' if at_deadline
                          else 'Arm stopped outside the target tolerance.')
                return 'failed', reason
            self._wait_for_next_read(operation, query_started)
            needs_read = True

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
            phase, reason = self._run_targets(operation)
        except _Cancelled:
            phase = 'cancelled'
        except Exception as error:
            phase = 'fault'
            reason = str(error) or 'Arm transport failed.'
            with self._gate:
                self._failed = True
                self._reason = 'Arm operation failed; explicit reconnect required.'
                if operation.writing or operation.state['writes']:
                    operation.state['hold_status'] = 'unavailable'
        finally:
            with self._gate:
                if phase in ('completed', 'commanded_unverified', 'failed'):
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
            if self._active:
                self._cancel(self._active, 'shutdown')
                return
        self._transport.close()
