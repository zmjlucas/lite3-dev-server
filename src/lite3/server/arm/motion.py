"""Asynchronous R5 motion using one local or SSH serial owner."""
import copy
import math
import threading
import time

from lite3.server.arm.gateway import ArmGateway, ArmGatewayError, FEEDBACK_FRESH_S, warn_observed_limits
from lite3.server.arm.operations import _ElasticityOperation, _Operation, _number, _positive
from lite3.server.arm.trajectory import JOINTS, _interpolate, _trajectory_duration, _smooth_fraction
from lite3.server.arm.worker import FeedbackUnavailable, command_speed, command_target, validate_device


UPDATE_INTERVAL = 0.05
VERIFY_INTERVAL = 0.05
_DEFAULT_COMPLETION_FREQUENCY = object()
DEFAULT_CONTROLLER_SPEED = 10.0


def _completion_interval(value):
    if value is _DEFAULT_COMPLETION_FREQUENCY:
        return VERIFY_INTERVAL
    return 1.0 / _positive(value, 'completion_frequency')


def _within_tolerance(positions, goal, tolerance):
    return all(abs(positions[joint] - goal[joint]) <= tolerance for joint in JOINTS)


class _Cancelled(Exception):
    pass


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
            self._expire_preparation(self._clock())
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
        except FeedbackUnavailable:
            raise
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
            self._expire_preparation(self._clock())
            operation = self._active or self._last
            if operation is None or operation.state['operation_id'] != operation_id:
                raise KeyError('Unknown arm operation.')
            return copy.deepcopy(operation.state)

    def _start(self, operation, preparation_timeout):
        preparation_timeout = _positive(preparation_timeout, 'preparation_timeout')
        with self._gate:
            now = self._clock()
            self._expire_preparation(now)
            self._available(allow_read=True)
            if not math.isfinite(operation.lease_deadline) or operation.lease_deadline <= now:
                raise ArmGatewayError('Arm lease expired.')
            operation.preparation_deadline = now + preparation_timeout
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
               timeout=30.0, preparation_timeout=30.0, strict=True):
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
        acceleration = _positive(acceleration, 'acceleration')
        tolerance = _number(tolerance, 'tolerance')
        if tolerance < 0:
            raise ValueError('tolerance must be nonnegative')
        interval = _completion_interval(completion_frequency)
        operation = _Operation(values, 0.0, lease_deadline, speed=speed, acceleration=acceleration,
                               tolerance=tolerance, interpolation=interpolation,
                               completion_interval=interval, timeout=timeout, strict=strict)
        return self._start(operation, preparation_timeout)

    def set_adaptive_elasticity(self, enabled, lease_deadline, *, preparation_timeout=30.0, timeout=30.0):
        if type(enabled) is not bool:
            raise ValueError('enabled must be a boolean')
        return self._start(_ElasticityOperation(enabled, lease_deadline, timeout), preparation_timeout)

    def jog(self, joint, delta, speed, lease_deadline, acceleration=10.0, tolerance=5.0,
            completion_frequency=_DEFAULT_COMPLETION_FREQUENCY, timeout=30.0, preparation_timeout=30.0, *,
            strict=True):
        if not isinstance(joint, str) or joint not in JOINTS:
            raise ValueError('Unsupported arm joint')
        delta, speed = _number(delta, 'delta'), command_speed(_number(speed, 'speed'))
        acceleration = _positive(acceleration, 'acceleration')
        tolerance = _number(tolerance, 'tolerance')
        if tolerance < 0:
            raise ValueError('tolerance must be nonnegative')
        interval = _completion_interval(completion_frequency)
        duration = abs(delta) / speed
        if not math.isfinite(duration):
            raise ValueError('Arm duration must be finite')
        operation = _Operation({}, duration, lease_deadline, joint=joint, delta=delta, speed=speed,
                               acceleration=acceleration, tolerance=tolerance,
                               interpolation='quintic', completion_interval=interval, timeout=timeout, strict=strict)
        return self._start(operation, preparation_timeout)

    def _expire_preparation(self, now):
        """Publish the timeout while an outstanding first read still owns the transport."""
        operation = self._active
        if (operation is None or operation.cancel.is_set() or now < operation.preparation_deadline
                or operation.lease_deadline <= operation.preparation_deadline):
            return
        operation.state.update(phase='timed_out', reason='preparation_timeout', reason_code='preparation_timeout')
        operation.cancel.set()
        self._last, self._active = operation, None
        self._gate.notify_all()

    def _cancel(self, operation, reason, reason_code=None):
        if not operation.cancel.is_set():
            operation.state.update(phase='stopping', reason=reason)
            if reason_code is not None:
                operation.state['reason_code'] = reason_code
            if operation.writing or operation.state['writes']:
                operation.state['hold_status'] = 'unavailable'
            operation.cancel.set()
            self._gate.notify_all()

    def renew(self, deadline):
        with self._gate:
            now = self._clock()
            self._expire_preparation(now)
            operation = self._active
            if operation and not operation.cancel.is_set():
                if now >= operation.lease_deadline or not math.isfinite(deadline) or deadline <= now:
                    self._cancel(operation, 'lease_expired')
                else:
                    operation.lease_deadline = deadline

    def stop(self, reason='stop', reason_code=None):
        with self._gate:
            self._expire_preparation(self._clock())
            if self._active:
                self._cancel(self._active, reason, reason_code)
                return copy.deepcopy(self._active.state)
            return None

    def _check(self, operation):
        now = self._clock()
        self._expire_preparation(now)
        if now >= operation.lease_deadline:
            self._cancel(operation, 'lease_expired')
        if operation.cancel.is_set():
            raise _Cancelled()
        return now

    def _write(self, operation, targets, speed):
        with self._gate:
            now = self._check(operation)
            if isinstance(operation, _ElasticityOperation):
                operation.preparation_deadline = float('inf')
                operation.state['phase'] = 'moving'
            elif operation.deadline is None:
                # A full direct target can start here after an optional read.
                operation.start(now)
                operation.state.update(initial_feedback_unavailable=True, phase='moving',
                                       target_position_deg=targets, controller_speed=speed)
            elif now >= operation.deadline:
                return False
            operation.writing = True
        try:
            if isinstance(operation, _ElasticityOperation):
                self._transport.set_adaptive_elasticity(operation.enabled)
                on_time = self._clock() - now < operation.timeout
            else:
                self._transport.write_targets(targets, speed, operation.acceleration)
                on_time = True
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

        return on_time

    def _wait_for_next_read(self, operation, query_started):
        deadline = operation.deadline if operation.deadline is not None else operation.preparation_deadline
        next_read = min(query_started + operation.completion_interval, deadline)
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
                started = self._check(operation)
                preparing = operation.deadline is None
                if preparing:
                    # A subsequent operation can queue behind a read that outlives this one.
                    self._busy = self._reading = True
            try:
                feedback = self.read_reserved_observation() if preparing else self._read_feedback()
            except FeedbackUnavailable:
                feedback = None
            with self._gate:
                now = self._check(operation)
                if feedback is not None and now - started <= FEEDBACK_FRESH_S:
                    if preparing:
                        operation.start(now)
                    positions = feedback['position_deg']
                    operation.state.update(observed_position_deg=positions, observed_moving=feedback['moving'])
                    return positions, feedback['moving'], started
                if preparing and (operation.start_optional or feedback is None):
                    return None, None, started
                if operation.deadline is not None and started >= operation.deadline:
                    return None, None, started
            self._wait_for_next_read(operation, started)

    def _run_targets(self, operation):
        start, moving, query_started = self._observe(operation)
        if start is None and not operation.start_optional:
            return 'failed', 'Starting arm feedback unavailable.', 'feedback_unavailable'
        goal = dict(start or {})
        if operation.joint is not None:
            joint = operation.joint
            target = start[joint] + operation.delta
            try:
                goal[joint] = command_target(joint, target)
            except ValueError:
                reason = 'Jog target {} degrees for {} exceeds its command limit.'.format(target, joint)
                return 'failed', reason, 'command_construction_failed'
        else:
            goal.update(operation.requested)
        duration, speed = operation.duration, operation.speed
        if operation.interpolation is not None:
            duration = _trajectory_duration(start, goal, duration, speed, operation.acceleration)
        skip = operation.joint is None and start is not None and _within_tolerance(start, goal, operation.tolerance)
        if start is not None:
            with self._gate:
                self._check(operation)
                operation.state.update(target_position_deg=goal, controller_speed=speed,
                                       planned_duration=duration if operation.interpolation else None)
                if not skip:
                    operation.state['phase'] = 'moving'
        goal_sent = False
        if not skip:
            if operation.interpolation is None:
                goal_sent = self._write(operation, goal, speed)
            else:
                started = self._clock()
                while self._clock() < operation.deadline:
                    elapsed = max(0.0, self._clock() - started)
                    fraction = 1.0 if duration <= 0 else _smooth_fraction(min(1.0, elapsed / duration))
                    targets = goal if fraction >= 1.0 else {
                        j: _interpolate(start[j], goal[j], fraction) for j in JOINTS}
                    if not self._write(operation, targets, speed):
                        break
                    if fraction >= 1.0:
                        goal_sent = True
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
            if not skip and not goal_sent:
                return 'failed', 'The deadline expired before the final arm target write.', 'incomplete_command'
            if positions is None:
                phase = 'commanded_unverified' if goal_sent else 'failed'
                return phase, 'Final arm feedback unavailable.', 'feedback_unavailable'
            at_deadline = needs_read and query_started >= operation.deadline
            now = self._clock()
            if at_deadline or (now < operation.deadline and not moving):
                if _within_tolerance(positions, goal, operation.tolerance):
                    reason = 'Arm action skipped: targets are within tolerance.' if skip else None
                    return 'completed', reason, None
                if skip:
                    return 'failed', 'Arm left tolerance after the initial skip. No target was sent.', 'incomplete_command'
                reason = ('Arm outside the target tolerance at its deadline.' if at_deadline
                          else 'Arm stopped outside the target tolerance.')
                return 'failed', reason, 'target_outside_tolerance'
            self._wait_for_next_read(operation, query_started)
            needs_read = True

    def _run(self, operation):
        phase, reason, code = 'commanded_unverified', None, None
        try:
            with self._gate:
                while self._reading:
                    now = self._check(operation)
                    wake = min(operation.lease_deadline, operation.preparation_deadline)
                    self._gate.wait(timeout=min(wake - now, threading.TIMEOUT_MAX))
                self._check(operation)
                if self._failed:
                    raise ArmGatewayError('Arm transport failed; explicit reconnect required.')
            if isinstance(operation, _ElasticityOperation):
                if self._write(operation, None, None):
                    reason = 'Adaptive elasticity command sent. Controller state is unverified.'
                else:
                    phase, code = 'timed_out', 'action_timeout'
                    reason = 'Adaptive elasticity write acknowledged after the action deadline.'
                return
            phase, reason, code = self._run_targets(operation)
        except _Cancelled:
            phase = 'cancelled'
        except Exception as error:
            phase, code = 'fault', 'transport_error'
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
                        phase, reason, code = 'cancelled', None, None
                if self._active is operation:
                    operation.state.update(phase=phase, reason=operation.state['reason'] or reason)
                    if code:
                        operation.state.setdefault('reason_code', code)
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
