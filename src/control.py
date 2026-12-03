"""Lease-based Lite3 control with one bounded, independently scheduled UDP writer.

Dev simulation opens no motion socket. Hardware UDP has no acknowledgement, so neither
successful preparation nor successful stop writes establish a physical state.
The dog and R5 share ownership and stop handling.
"""
import ipaddress
import math
import secrets
import socket
import threading
import time
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING or not __package__:
    from arm_actions import SimulatedArmActions
    from remote.arm_worker import LIMITS_DEG as JOINT_LIMITS, MAX_SPEED_DEG_S
    from dog_transitions import (
        DogTransitions, DOG_REQUESTS, HEARTBEAT, VOICE, STATIONARY, MANUAL_PERIOD, _command,
    )
else:
    from .arm_actions import SimulatedArmActions
    from .remote.arm_worker import LIMITS_DEG as JOINT_LIMITS, MAX_SPEED_DEG_S
    from .dog_transitions import (
        DogTransitions, DOG_REQUESTS, HEARTBEAT, VOICE, STATIONARY, MANUAL_PERIOD, _command,
    )

if TYPE_CHECKING:
    from typing import Any, Dict, Literal, Optional, Union
    from lite3_dev_server._wire import (
        AcquireResponse, ArmJoint, ControlMode, ControlStatus, Environment as EnvironmentType,
        ArmOperation, DogActionStatus,
    )

    ControlErrorCode = Literal['invalid_request', 'not_found', 'conflict', 'locked', 'unavailable']

ARM_BLOCK_REASON = 'Arm motion is unavailable.'
PERIOD = 0.05
LEASE_SECONDS = 2.0
SEND_TIMEOUT = 0.01
STOP_BURSTS = 10


class ControlError(ValueError):
    def __init__(self, code: 'ControlErrorCode', message: str) -> None:
        super().__init__(message)
        self.code = code


class _DogControlContext:
    """Private shared-control capabilities used by dog transitions."""

    error_type = ControlError

    def __init__(self, owner):
        self._owner = owner

    @property
    def lock(self):
        return self._owner._lock

    @property
    def generation(self):
        return self._owner._generation

    @property
    def lease(self):
        return self._owner._lease

    @property
    def stop_remaining(self):
        return self._owner._stop_remaining

    @property
    def simulate(self):
        return self._owner.simulate

    @property
    def dog_enabled(self):
        return self._owner._dog_enabled

    @property
    def dog_state(self):
        return self._owner._dog_state

    def fields(self, body, allowed, required=()):
        return self._owner._fields(body, allowed, required)

    def number(self, body, name, low, high):
        return self._owner._number(body, name, low, high)

    def motion(self, body):
        return self._owner._motion_locked(body)

    def accept(self, sequence, invalidate=False):
        self._owner._sequence = sequence
        if invalidate:
            self._owner._generation += 1

    def bump_generation(self):
        self._owner._generation += 1

    def schedule(self, when):
        self._owner._next_cycle = when

    def wake(self):
        self._owner._wake.set()

    def expire(self):
        self._owner._expire_locked()

    def stop(self, reason, action_phase='cancelled'):
        self._owner._stop_locked(reason, action_phase)

    def send(self, packet, generation=None, posture=None, *, mode=False):
        return self._owner._send(packet, generation, posture, mode=mode)


class ControlService:
    """In-memory ownership, simulation, and conservative hardware dog commands.

    ``start`` runs the watchdog independently of request/camera/arm threads.
    A short private mutex serializes state changes and individual UDP writes;
    every write has a 10 ms socket timeout. No external subsystem uses it.
    Every stop revokes the lease, invalidating even delayed high-sequence work.
    """

    def __init__(self, mode: 'ControlMode' = 'hardware', dog_host='192.168.1.120',
                 dog_port=43893, clock=time.monotonic, arm_gateway=None, dog_enabled=True,
                 environment: 'EnvironmentType' = 'dist', simulate=False, dog_state=None):
        if mode not in ('disabled', 'readonly', 'hardware'):
            raise ValueError('Unsupported control mode')
        if environment not in ('dev', 'dist'):
            raise ValueError('Unsupported environment')
        if type(simulate) is not bool:
            raise ValueError('simulate must be boolean')
        if simulate and (environment != 'dev' or mode != 'hardware'):
            raise ValueError('Simulation requires dev environment and hardware control mode')
        if type(dog_enabled) is not bool:
            raise ValueError('dog_enabled must be boolean')
        if arm_gateway is not None and (simulate or mode != 'hardware'):
            raise ValueError('A hardware arm gateway requires hardware control without simulation')
        self._arm_gateway = arm_gateway
        self._gateway_to_close = arm_gateway
        self._dog_enabled = dog_enabled
        if mode == 'hardware':
            if not isinstance(dog_host, str):
                raise ValueError('dog_host must be a numeric IPv4 address')
            try:
                address = ipaddress.ip_address(dog_host)
            except (ValueError, TypeError):
                raise ValueError('dog_host must be a numeric IPv4 address')
            if address.version != 4 or address.is_unspecified or address.is_multicast:
                raise ValueError('dog_host must be a unicast IPv4 address')
            if type(dog_port) is not int or not 1 <= dog_port <= 65535:
                raise ValueError('dog_port must be an integer from 1 to 65535')
        self.mode: 'ControlMode' = mode
        self.environment: 'EnvironmentType' = environment
        self.simulate = simulate
        self._target = (dog_host, dog_port)
        self._clock = clock
        self._dog_state = dog_state
        self._dog_state_to_close = dog_state
        self._arm_actions = SimulatedArmActions(clock)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread = None
        self._socket = None
        self._closed = False
        self._estop = False
        self._error = None
        self._safety_revision = secrets.token_urlsafe(32)
        self._lease: 'Optional[str]' = None
        self._lease_deadline = 0.0
        self._sequence = 0
        self._generation = 0
        self._positions: 'Dict[ArmJoint, float]' = dict((name, 0.0) for name in JOINT_LIMITS)
        self._next_cycle = 0.0
        self._stop_remaining = 0
        self._stop_revision: 'Optional[str]' = None
        self._next_stop = 0.0
        self._dog = DogTransitions(_DogControlContext(self), clock)

    def start(self):
        with self._lock:
            if self._closed:
                raise ControlError('unavailable', 'Control service is closed')
            if self._thread is None:
                if self._dog_state is not None:
                    self._dog_state.start()
                worker = threading.Thread(target=self._run, name='lite3-dog-writer', daemon=True)
                worker.start()
                self._thread = worker
        return self

    @property
    def arm_diagnostics(self):
        return self._arm_gateway is not None

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._stop_locked('shutdown')
            worker = self._thread
            if worker is None:
                # No production writer ever ran: there is no transport to stop.
                self._stop_remaining = 0
                self._dog.stop_finished(bool(self._error))
                if self._socket is not None:
                    self._socket.close()
                    self._socket = None
        self._wake.set()
        if worker is not None and worker is not threading.current_thread():
            worker.join(2.0)
            if worker.is_alive():
                with self._lock:
                    self._error = 'UDP worker shutdown timed out'
        # Each resource remains retryable if cleanup fails while control stays revoked.
        with self._lock:
            gateway, self._gateway_to_close = self._gateway_to_close, None
            dog_state, self._dog_state_to_close = self._dog_state_to_close, None
        try:
            if gateway is not None:
                try:
                    gateway.close()
                except BaseException:
                    with self._lock:
                        self._gateway_to_close = gateway
                    raise
        finally:
            if dog_state is not None:
                try:
                    dog_state.close()
                except BaseException:
                    with self._lock:
                        self._dog_state_to_close = dog_state
                    raise

    def status(self) -> 'ControlStatus':
        with self._lock:
            self._expire_locked()
            return self._status_locked()

    def snapshot(self) -> 'ControlStatus':
        """Inspect cached state without advancing actions or expiring ownership."""
        with self._lock:
            return self._status_locked()

    def reserve_arm_observation(self):
        """Reserve an idle arm read when there is no current lease."""
        with self._lock:
            gateway = self._arm_gateway
            if (self._closed or self.mode != 'hardware' or self._lease is not None or
                    self._stop_remaining or gateway is None or not gateway.reserve_observation()):
                return None
            return gateway

    def _status_locked(self) -> 'ControlStatus':
        simulated = self.simulate
        feedback = self._dog.feedback()
        result: 'ControlStatus' = {
            'mode': self.mode,
            'environment': self.environment,
            'server_monotonic': self._clock(),
            'estop': self._estop,
            'safety_revision': self._safety_revision,
            'lease_active': self._lease is not None,
            'dog': self._dog.status(
                feedback, simulated, self._error, self._stop_revision,
                self._dog_enabled and self.mode == 'hardware' and not self._closed
                and not self._estop and not self._error and self._lease is not None,
                self._dog_enabled and self.mode == 'hardware' and not self._closed and not self._estop),
            'arm': {
                'motion_enabled': simulated and not self._estop and not self._closed,
                'reason': ('Simulated joint targets only; no hardware feedback.'
                           if simulated else ARM_BLOCK_REASON),
                'position_deg': dict(self._positions) if simulated else None,
                'simulated': simulated,
                'connected': False,
                'reconnect_required': False,
                'cached_feedback': None,
            },
        }
        simulated_operation = self._arm_actions.status()
        if simulated_operation is not None:
            result['arm']['operation'] = simulated_operation
        if self._arm_gateway is not None:
            arm = self._arm_gateway.status()
            result['arm'].update({
                'motion_enabled': bool(arm['motion_enabled'] and not self._closed and not self._estop),
                'reason': arm['reason'],
                'connected': arm['connected'],
                'reconnect_required': arm['reconnect_required'],
                'cached_feedback': arm['cached_feedback'],
                'targets_initialized': arm.get('targets_initialized', False),
                'gripper_initialized': arm.get('gripper_initialized', False),
                'hardware_operation': arm['active_operation'] or arm['last_operation'],
                'hardware_capabilities': {'joints': ['b', 's', 'e', 'w', 'h'],
                                          'asynchronous': True, 'stop_verified': False,
                                          'gripper_feedback': True},
            })
        return result

    @staticmethod
    def _fields(body, allowed, required=()):
        if not isinstance(body, dict):
            raise ControlError('invalid_request', 'Expected a JSON object')
        if set(body) - set(allowed) or set(required) - set(body):
            raise ControlError('invalid_request', 'Unexpected or missing request fields')

    @staticmethod
    def _number(body, name, low, high):
        value = body.get(name)
        try:
            valid = (not isinstance(value, bool) and isinstance(value, (float, int))
                     and low <= value <= high and math.isfinite(value))
        except OverflowError:
            valid = False
        if not valid:
            raise ControlError('invalid_request', '{} is outside the permitted range'.format(name))
        return float(value)

    def _owner_locked(self, body):
        if (self._lease is None or not isinstance(body.get('lease'), str)
                or not secrets.compare_digest(body['lease'].encode('ascii', 'replace'),
                                              self._lease.encode('ascii'))):
            raise ControlError('conflict', 'A current control lease is required')

    def _motion_locked(self, body):
        self._owner_locked(body)
        sequence = body.get('seq')
        if type(sequence) is not int or sequence < 1:
            raise ControlError('invalid_request', 'seq must be a positive integer')
        if sequence <= self._sequence:
            raise ControlError('conflict', 'Motion sequence has already been superseded')
        if self._estop or self._error:
            raise ControlError('locked', 'Control is latched; explicit reset is required')
        return sequence

    def dispatch(self, action: str, body: 'Any') -> 'Union[AcquireResponse, ControlStatus, ArmOperation, DogActionStatus]':
        """Dispatch an allowlisted operation from a trusted LAN client."""
        with self._lock:
            # Observers leave expiry and stopping to the independently scheduled writer.
            if action == 'dog/action/status':
                self._fields(body, ('id',), ('id',))
                if not isinstance(body['id'], str) or not 1 <= len(body['id']) <= 128:
                    raise ControlError('invalid_request', 'id must identify a dog action')
                try:
                    return self._dog.lookup(body['id'])
                except KeyError:
                    raise ControlError('not_found', 'Unknown or expired dog action') from None
            self._expire_locked()
            if self._closed or self.mode in ('disabled', 'readonly'):
                raise ControlError('unavailable', 'Control service is unavailable')
            self._fields(body, body.keys() if isinstance(body, dict) else ())
            if action == 'arm/operation':
                self._fields(body, ('id',), ('id',))
                if not isinstance(body['id'], str) or not 1 <= len(body['id']) <= 128:
                    raise ControlError('invalid_request', 'id must identify an arm operation')
                if self.simulate:
                    operation = self._arm_actions.status()
                    if operation is None or operation['operation_id'] != body['id']:
                        raise ControlError('not_found', 'Unknown or superseded arm operation')
                    return operation
                if self._arm_gateway is None:
                    raise ControlError('not_found', 'No hardware arm operation is available')
                try:
                    return self._arm_gateway.operation(body['id'])
                except KeyError:
                    raise ControlError('not_found', 'Unknown or superseded arm operation') from None
            if action == 'control/acquire':
                self._fields(body, ('owner',), ('owner',))
                owner = body['owner']
                if (not isinstance(owner, str) or not owner.strip() or len(owner) > 80
                        or any(ord(char) < 32 for char in owner)):
                    raise ControlError('invalid_request', 'owner must be a short nonempty label')
                if self._estop or self._error:
                    raise ControlError('locked', 'Control is latched; explicit reset is required')
                if (self._lease is not None or self._stop_remaining or
                        (self._arm_gateway is not None and self._arm_gateway.status()['active_operation'])):
                    raise ControlError('conflict', 'Control is owned or a stop is still in progress')
                self._lease = secrets.token_urlsafe(32)
                self._lease_deadline = self._clock() + LEASE_SECONDS
                self._sequence = 0
                self._wake.set()
                return {'lease': self._lease, 'status': self._status_locked()}
            if action in ('control/heartbeat', 'control/release'):
                self._fields(body, ('lease',), ('lease',))
                self._owner_locked(body)
                if action == 'control/heartbeat':
                    self._lease_deadline = self._clock() + LEASE_SECONDS
                    if self._arm_gateway is not None:
                        self._arm_gateway.renew(self._lease_deadline)
                else:
                    self._stop_locked('release')
            elif action == 'control/reset':
                self._fields(body, ('revision',), ('revision',))
                revision = body['revision']
                if (not isinstance(revision, str) or not 1 <= len(revision) <= 128
                        or any(ord(character) > 127 for character in revision)):
                    raise ControlError('invalid_request', 'revision must be an observed safety revision')
                if not secrets.compare_digest(revision, self._safety_revision):
                    raise ControlError('conflict', 'Safety state changed; inspect status before resetting')
                if self._stop_remaining:
                    raise ControlError('conflict', 'Wait for the bounded stop attempt before resetting')
                self._error = None
                self._estop = False
                # Consume the observation so delayed duplicate resets cannot
                # affect a later session, even across service restarts.
                self._safety_revision = secrets.token_urlsafe(32)
                # Reset does not renew or recover a controller lease.
                if self._lease is not None:
                    self._stop_locked()
                else:
                    self._dog.stop_finished(False)
            elif action in ('dog/stop', 'arm/stop', 'control/estop'):
                self._fields(body, () if action == 'control/estop' else ('lease',))
                if action in ('dog/stop', 'arm/stop') and 'lease' in body:
                    self._owner_locked(body)
                if action == 'control/estop':
                    self._estop = True
                    self._safety_revision = secrets.token_urlsafe(32)
                self._stop_locked(action)
            elif action in DOG_REQUESTS:
                self._dog.request(action, body)
            elif action == 'arm/action':
                if not self.simulate and self._arm_gateway is None:
                    raise ControlError('locked', ARM_BLOCK_REASON)
                self._fields(body, ('lease', 'seq', 'targets', 'duration', 'speed', 'acceleration', 'tolerance'),
                             ('lease', 'seq', 'targets', 'duration'))
                sequence = self._motion_locked(body)
                targets = body['targets']
                if not isinstance(targets, dict) or not targets or set(targets) - set(JOINT_LIMITS):
                    raise ControlError('invalid_request', 'targets must contain supported arm joints')
                checked = dict((joint, self._number(targets, joint, -JOINT_LIMITS[joint], JOINT_LIMITS[joint]))
                               for joint in targets)
                duration = self._number(body, 'duration', 0.0, float('inf'))
                if duration <= 0:
                    raise ControlError('invalid_request', 'duration must be greater than zero')
                speed = self._number(body, 'speed', 0.0, MAX_SPEED_DEG_S) if 'speed' in body else None
                acceleration = self._number(body, 'acceleration', 0.0, float('inf')) if 'acceleration' in body else 10.0
                tolerance = self._number(body, 'tolerance', 0.0, float('inf')) if 'tolerance' in body else 1.0
                if acceleration <= 0:
                    raise ControlError('invalid_request', 'acceleration must be greater than zero')
                if self._arm_actions.running:
                    raise ControlError('conflict', 'Stop the current arm action before submitting another')
                if self._arm_gateway is not None:
                    try:
                        self._arm_gateway.action(checked, duration, self._lease_deadline,
                                                 speed=speed, acceleration=acceleration, tolerance=tolerance)
                    except ValueError as error:
                        raise ControlError('invalid_request', str(error)) from None
                    except RuntimeError as error:
                        raise ControlError('locked', str(error)) from None
                else:
                    self._arm_actions.start(self._positions, checked, duration)
                self._sequence = sequence
                self._dog.invalidate_continuation()
            elif action == 'arm/jog':
                # Capability check precedes lease handling and any possible IO.
                if not self.simulate and self._arm_gateway is None:
                    raise ControlError('locked', ARM_BLOCK_REASON)
                self._fields(body, ('lease', 'seq', 'joint', 'delta', 'speed', 'acceleration', 'tolerance'),
                             ('lease', 'seq', 'joint', 'delta', 'speed'))
                sequence = self._motion_locked(body)
                if self._arm_actions.running:
                    raise ControlError('conflict', 'Stop the current arm action before jogging')
                name = body['joint']
                if not isinstance(name, str) or name not in JOINT_LIMITS:
                    raise ControlError('invalid_request', 'Unsupported arm joint')
                joint = cast('ArmJoint', name)
                delta = self._number(body, 'delta', -float('inf'), float('inf'))
                speed = self._number(body, 'speed', 0.0, MAX_SPEED_DEG_S)
                acceleration = self._number(body, 'acceleration', 0.0, float('inf')) if 'acceleration' in body else 10.0
                tolerance = self._number(body, 'tolerance', 0.0, float('inf')) if 'tolerance' in body else 1.0
                if acceleration <= 0:
                    raise ControlError('invalid_request', 'acceleration must be greater than zero')
                if self._arm_gateway is not None:
                    try:
                        self._arm_gateway.jog(joint, delta, speed, self._lease_deadline,
                                              acceleration=acceleration, tolerance=tolerance)
                    except ValueError as error:
                        raise ControlError('invalid_request', str(error)) from None
                    except RuntimeError as error:
                        raise ControlError('locked', str(error)) from None
                    self._sequence = sequence
                    self._dog.invalidate_continuation()
                    return self._status_locked()
                target = self._positions[joint] + delta
                self._number({'target': target}, 'target', -JOINT_LIMITS[joint], JOINT_LIMITS[joint])
                self._sequence = sequence
                self._dog.invalidate_continuation()
                self._positions[joint] = target
            else:
                raise ControlError('not_found', 'Unknown control action')
            self._wake.set()
            return self._status_locked()

    def _stop_locked(self, reason='stop', action_phase='cancelled'):
        self._stop_revision = secrets.token_urlsafe(12)
        stopping = self.mode == 'hardware' and not self.simulate and self._dog_enabled
        self._dog.stop(reason, action_phase)
        self._arm_actions.cancel(reason)
        self._generation += 1
        self._lease = None
        self._lease_deadline = 0.0
        if self._arm_gateway is not None:
            self._arm_gateway.stop(reason)
        if stopping:
            self._stop_remaining = STOP_BURSTS
            self._next_stop = self._clock()
        self._dog.stop_started(stopping, bool(self._error))
        self._wake.set()

    def _expire_locked(self, now=None):
        self._dog.prune()
        if now is None:
            now = self._clock()
        if self._lease is not None and now >= self._lease_deadline:
            self._stop_locked('expired')
        else:
            self._dog.expire(now)

    def _failure_locked(self):
        if self._error is None:
            self._safety_revision = secrets.token_urlsafe(32)
        self._error = 'Dog UDP send failed'
        if not self._stop_remaining:
            self._stop_locked('Dog UDP send failed', 'fault')

    def _send(self, packet, generation=None, posture=None, *, mode=False):
        """Only the writer calls this; guarded writes cannot outlive their lease."""
        with self._lock:
            if generation is not None:
                self._expire_locked()
                if (generation != self._generation or self._lease is None
                        or self._estop or self._error or self._closed):
                    return False
            if self.mode != 'hardware' or self.simulate or not self._dog_enabled:
                return True
            try:
                if self._socket is None:
                    candidate = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    try:
                        candidate.settimeout(SEND_TIMEOUT)
                    except OSError:
                        candidate.close()
                        raise
                    self._socket = candidate
                if posture is not None:
                    if self._dog_state is None:
                        raise ValueError('Dog state feedback is unavailable')

                    def guarded_write():
                        # Both locks are held here. Time may have advanced while
                        # waiting for telemetry publication; do not re-enter its
                        # lock through _expire_locked or snapshot in this callback.
                        now = self._clock()
                        if (generation != self._generation or self._lease is None
                                or self._closed or self._estop or self._error
                                or now >= self._lease_deadline or
                                (not mode and not self._dog.posture_write_authorized(now))):
                            return None
                        return self._socket.sendto(packet, self._target)

                    sent = self._dog_state.guarded_posture_send(
                        posture, guarded_write,
                        destination=None if mode else self._dog.posture_target)
                    if sent is None:
                        self._expire_locked()
                        if generation == self._generation:
                            reason = ('Mode authorization expired before dispatch' if mode else
                                      'Posture authorization expired before toggle dispatch')
                            self._stop_locked(reason, 'fault')
                        return False
                else:
                    sent = self._socket.sendto(packet, self._target)
                if sent != len(packet):
                    raise OSError('Incomplete UDP datagram')
            except ValueError as error:
                self._stop_locked(str(error), 'fault')
                return False
            except OSError:
                self._failure_locked()
                return False
            return True

    def _tick(self):
        """One scheduled writer iteration, with fresh guards before every packet."""
        with self._lock:
            now = self._clock()
            self._expire_locked(now)
            self._arm_actions.advance(self._positions, now)
            generation = self._generation
            stopping = self._stop_remaining > 0
            if stopping:
                if now < self._next_stop:
                    return
                self._next_stop = now + PERIOD
            else:
                if self._dog.phase not in ('preparing', 'ready', 'moving') or now < self._next_cycle:
                    return
                self._next_cycle = now + (MANUAL_PERIOD if self._dog.manual_output else PERIOD)
        if stopping:
            # Cancel legacy voice actions that may have been started by another
            # controller before sending the remaining stop packets.
            # Failure of any datagram must not skip the remaining stop attempts.
            for packet in ((_command(VOICE, 0), _command(HEARTBEAT)) + DogTransitions.zero_packets()
                           + (_command(STATIONARY),)):
                self._send(packet)
            with self._lock:
                if generation == self._generation:
                    self._stop_remaining -= 1
                    if not self._stop_remaining:
                        self._dog.stop_finished(bool(self._error))
            return
        if not self._send(_command(HEARTBEAT), generation):
            return
        self._dog.writer_step(generation)

    def _run(self):
        try:
            while True:
                self._tick()
                with self._lock:
                    if self._closed and not self._stop_remaining:
                        break
                    delay = MANUAL_PERIOD if self._dog.manual_output else PERIOD
                    for deadline in self._dog.deadlines():
                        if deadline is not None:
                            delay = max(0.0, min(delay, deadline - self._clock()))
                self._wake.wait(delay)
                self._wake.clear()
        finally:
            with self._lock:
                if self._socket is not None:
                    self._socket.close()
                    self._socket = None
