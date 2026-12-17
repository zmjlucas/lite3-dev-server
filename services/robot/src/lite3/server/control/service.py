"""Lease-based Lite3 control with one bounded, independently scheduled UDP writer.

Hardware UDP has no acknowledgement, so neither
successful preparation nor successful stop writes establish a physical state.
The dog and R5 share ownership and stop handling.
"""
from contextlib import contextmanager
import ipaddress
import math
import os
import secrets
import socket
import threading
import time
from typing import TYPE_CHECKING

from lite3.server.control.ownership import ControlError as ControlError, Ownership, OWNERSHIP_REQUESTS
from lite3.server.dog.transitions import (
    DogTransitions, DOG_REQUESTS, HEARTBEAT, VOICE, STATIONARY, MANUAL_PERIOD, _command,
)
from lite3.server.dog.speaker import SpeakerSwitch

if TYPE_CHECKING:
    from typing import Any, Optional, Union
    from lite3.protocol.control import DeploymentApproval
    from lite3.protocol.wire import (
        AcquireResponse, ControlMode, ControlStatus, Environment as EnvironmentType,
        ArmOperation, DogActionStatus,
    )

ARM_BLOCK_REASON = 'Arm motion is unavailable.'
PERIOD = 0.05
SEND_TIMEOUT = 0.01
STOP_BURSTS = 10
DEPLOYMENT_SECONDS = 10.0


class ControlService:
    """In-memory ownership and conservative hardware dog commands.

    ``start`` runs the watchdog independently of request/camera/arm threads.
    A short private mutex serializes state changes and individual UDP writes;
    every write has a 10 ms socket timeout. No external subsystem uses it.
    Every stop revokes the lease, invalidating even delayed high-sequence work.
    """

    def __init__(self, mode: 'ControlMode' = 'hardware', dog_host='192.168.1.120',
                 dog_port=43893, clock=time.monotonic, arm_gateway=None, dog_enabled=True,
                 environment: 'EnvironmentType' = 'dist', dog_state=None, concurrent_dog_arm=False):
        if mode not in ('disabled', 'readonly', 'hardware'):
            raise ValueError('Unsupported control mode')
        if environment not in ('dev', 'dist'):
            raise ValueError('Unsupported environment')
        if type(dog_enabled) is not bool:
            raise ValueError('dog_enabled must be boolean')
        if arm_gateway is not None and mode != 'hardware':
            raise ValueError('A hardware arm gateway requires hardware control')
        if type(concurrent_dog_arm) is not bool or (concurrent_dog_arm and (not dog_enabled or arm_gateway is None)):
            raise ValueError('Concurrent control requires both dog and arm hardware')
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
        self._target = (dog_host, dog_port)
        self._clock = clock
        self._dog_state = dog_state
        self._dog_state_to_close = dog_state
        self.speaker = SpeakerSwitch(self._target, mode == 'hardware' and dog_enabled, clock)
        if dog_state is not None:
            dog_state.speaker = self.speaker
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread = None
        self._socket = None
        self._closed = False
        self._owner = Ownership(self, concurrent_dog_arm)
        self._deployment_deadline = 0.0
        self._generation = 0
        self._next_cycle = 0.0
        self._stop_remaining = 0
        self._stop_revision: 'Optional[str]' = None
        self._next_stop = 0.0
        self._dog = DogTransitions(self._owner, clock)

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
        self.speaker.close()
        with self._lock:
            if not self._closed:
                self._closed = True
                self._stop_locked('shutdown')
            worker = self._thread
            if worker is None:
                # No production writer ever ran: there is no transport to stop.
                self._stop_remaining = 0
                self._dog.stop_finished(bool(self._owner.error))
                if self._socket is not None:
                    self._socket.close()
                    self._socket = None
        self._wake.set()
        if worker is not None and worker is not threading.current_thread():
            worker.join(2.0)
            if worker.is_alive():
                with self._lock:
                    self._owner.error = 'UDP worker shutdown timed out'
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

    @contextmanager
    def arm_observation(self):
        """Reserve idle control during a serial read or reconnect. Stops remain available."""
        with self._lock:
            if self._closed or self.mode == 'disabled' or self._owner.estop:
                raise ControlError('conflict', 'Arm observation is unavailable')
            self._owner.require_idle()
            self._owner.observing = True
        try:
            yield
        finally:
            with self._lock:
                self._owner.observing = False

    def _status_locked(self) -> 'ControlStatus':
        feedback = self._dog.feedback()
        result: 'ControlStatus' = {
            'mode': self.mode,
            'environment': self.environment,
            'server_monotonic': self._clock(),
            'estop': self._owner.estop,
            'safety_revision': self._owner.revision,
            'lease_active': self._owner.lease is not None,
            'owner': self._owner.label,
            'capabilities': {
                'dog': self.mode == 'hardware' and self._dog_enabled,
                'arm': self._arm_gateway is not None,
                'concurrent_dog_arm': self._owner.concurrent_dog_arm,
            },
            'deployment_reserved': self._clock() < self._deployment_deadline,
            'dog': self._dog.status(
                feedback, self._owner.error, self._stop_revision,
                self._dog_enabled and self.mode == 'hardware' and not self._closed
                and not self._owner.estop and not self._owner.error and self._owner.lease is not None,
                self._dog_enabled and self.mode == 'hardware' and not self._closed and not self._owner.estop),
            'arm': {
                'motion_enabled': False,
                'reason': ARM_BLOCK_REASON,
                'connected': False,
                'reconnect_required': False,
                'cached_feedback': None,
            },
        }
        if self._arm_gateway is not None:
            arm = self._arm_gateway.status()
            operation = arm['active_operation'] or arm['last_operation']
            result['arm'].update({
                'motion_enabled': bool(arm['motion_enabled'] and not self._closed and not self._owner.estop),
                'reason': arm['reason'],
                'connected': arm['connected'],
                'reconnect_required': arm['reconnect_required'],
                'cached_feedback': arm['cached_feedback'],
                'hardware_operation': operation if operation and operation['kind'] == 'hardware_targets' else None,
                'elasticity_operation': operation if operation and operation['kind'] == 'adaptive_elasticity' else None,
                'capabilities': {'joints': ['b', 's', 'e', 'w', 'h'],
                                 'asynchronous': True, 'stop_verified': False,
                                 'gripper_feedback': True, 'adaptive_elasticity_supported': True},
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

    def dispatch(self, action: str, body: 'Any') -> 'Union[AcquireResponse, ControlStatus, ArmOperation, DogActionStatus, DeploymentApproval]':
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
            if not self._closed and action in ('deployment/check', 'deployment/reserve'):
                self._fields(body, ())
                self._owner.require_idle()
                if action == 'deployment/reserve':
                    self._deployment_deadline = self._clock() + DEPLOYMENT_SECONDS
                    return {'pid': os.getpid(), 'expires_at': self._deployment_deadline}
                return {'pid': os.getpid(), 'expires_at': None}
            if self._closed or self.mode in ('disabled', 'readonly'):
                raise ControlError('unavailable', 'Control service is unavailable')
            self._fields(body, body.keys() if isinstance(body, dict) else ())
            if action == 'arm/operation':
                self._fields(body, ('id',), ('id',))
                if not isinstance(body['id'], str) or not 1 <= len(body['id']) <= 128:
                    raise ControlError('invalid_request', 'id must identify an arm operation')
                if self._arm_gateway is None:
                    raise ControlError('not_found', 'No hardware arm operation is available')
                try:
                    return self._arm_gateway.operation(body['id'])
                except KeyError:
                    raise ControlError('not_found', 'Unknown or superseded arm operation') from None
            if action in OWNERSHIP_REQUESTS:
                return self._owner.request(action, body)
            if action in DOG_REQUESTS or action in ('arm/action', 'arm/jog', 'arm/adaptive-elasticity'):
                self._owner.require_device(action)
            if action in DOG_REQUESTS:
                self._dog.request(action, body)
            elif action == 'arm/adaptive-elasticity':
                if self._arm_gateway is None:
                    raise ControlError('locked', ARM_BLOCK_REASON)
                self._fields(body, ('lease', 'seq', 'enabled', 'timeout', 'preparation_timeout', 'strict'),
                             ('lease', 'seq', 'enabled'))
                sequence = self._owner.motion(body)
                try:
                    self._arm_gateway.set_adaptive_elasticity(
                        body['enabled'], self._owner.deadline, timeout=body.get('timeout', 30.0),
                        preparation_timeout=body.get('preparation_timeout', 30.0))
                except ValueError as error:
                    raise ControlError('invalid_request', str(error)) from None
                except RuntimeError as error:
                    raise ControlError('locked', str(error)) from None
                self._owner.accept(sequence)
                self._dog.invalidate_continuation()
            elif action == 'arm/action':
                if self._arm_gateway is None:
                    raise ControlError('locked', ARM_BLOCK_REASON)
                self._fields(body, ('lease', 'seq', 'targets', 'speed', 'acceleration', 'tolerance',
                                    'interpolation', 'completion_frequency', 'timeout', 'preparation_timeout', 'strict'),
                             ('lease', 'seq', 'targets'))
                sequence = self._owner.motion(body)
                targets = body['targets']
                if not isinstance(targets, dict) or not targets:
                    raise ControlError('invalid_request', 'targets must contain supported arm joints')
                options = {key: body[key] for key in ('speed', 'acceleration', 'tolerance', 'interpolation',
                                                       'completion_frequency', 'timeout', 'preparation_timeout', 'strict') if key in body}
                try:
                    self._arm_gateway.action(targets, self._owner.deadline,
                                             speed_is_explicit='speed' in body, **options)
                except ValueError as error:
                    raise ControlError('invalid_request', str(error)) from None
                except RuntimeError as error:
                    raise ControlError('locked', str(error)) from None
                self._owner.accept(sequence)
                self._dog.invalidate_continuation()
            elif action == 'arm/jog':
                # Capability check precedes lease handling and any possible IO.
                if self._arm_gateway is None:
                    raise ControlError('locked', ARM_BLOCK_REASON)
                self._fields(body, ('lease', 'seq', 'joint', 'delta', 'speed', 'acceleration', 'tolerance',
                                    'completion_frequency', 'timeout', 'preparation_timeout', 'strict'),
                             ('lease', 'seq', 'joint', 'delta', 'speed'))
                sequence = self._owner.motion(body)
                options = {key: body[key] for key in ('acceleration', 'tolerance', 'completion_frequency', 'timeout', 'preparation_timeout', 'strict')
                           if key in body}
                try:
                    self._arm_gateway.jog(body['joint'], body['delta'], body['speed'], self._owner.deadline,
                                          **options)
                except ValueError as error:
                    raise ControlError('invalid_request', str(error)) from None
                except RuntimeError as error:
                    raise ControlError('locked', str(error)) from None
                self._owner.accept(sequence)
                self._dog.invalidate_continuation()
                return self._status_locked()
            else:
                raise ControlError('not_found', 'Unknown control action')
            self._wake.set()
            return self._status_locked()

    def _stop_locked(self, reason='stop', action_phase='cancelled', reason_code=None):
        self._stop_revision = secrets.token_urlsafe(12)
        stopping = self.mode == 'hardware' and self._dog_enabled
        self._dog.stop(reason, action_phase, reason_code)
        self._generation += 1
        self._owner.revoke()
        if self._arm_gateway is not None:
            if reason_code == 'dog_unbalanced':
                self._arm_gateway.stop(reason, reason_code=reason_code)
            else:
                self._arm_gateway.stop(reason)
        if stopping:
            self._stop_remaining = STOP_BURSTS
            self._next_stop = self._clock()
        self._dog.stop_started(stopping, bool(self._owner.error))
        self._wake.set()

    def _expire_locked(self, now=None):
        self._dog.prune()
        if now is None:
            now = self._clock()
        if self._owner.lease is not None and now >= self._owner.deadline:
            self._stop_locked('expired')
        elif (self._owner.concurrent_dog_arm and self._dog.driving
              and self._arm_gateway.status()['reconnect_required']):
            self._stop_locked('Arm transport failed', 'fault', 'transport_error')
        else:
            self._dog.expire(now)

    def _failure_locked(self):
        if self._owner.error is None:
            self._owner.revision = secrets.token_urlsafe(32)
        self._owner.error = 'Dog UDP send failed'
        if not self._stop_remaining:
            self._stop_locked('Dog UDP send failed', 'fault', 'transport_error')

    def _send(self, packet, generation=None, posture=None, *, mode=False, on_dispatch=None):
        """Only the writer calls this; guarded writes cannot outlive their lease."""
        with self._lock:
            if generation is not None:
                self._expire_locked()
                if (generation != self._generation or self._owner.lease is None
                        or self._owner.estop or self._owner.error or self._closed):
                    return False
            if self.mode != 'hardware' or not self._dog_enabled:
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
                        if (generation != self._generation or self._owner.lease is None
                                or self._closed or self._owner.estop or self._owner.error
                                or now >= self._owner.deadline or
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
                    if on_dispatch is not None:
                        on_dispatch()
                    sent = self._socket.sendto(packet, self._target)
                if sent != len(packet):
                    raise OSError('Incomplete UDP datagram')
            except ValueError as error:
                self._stop_locked(str(error), 'fault', 'command_construction_failed')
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
                        self._dog.stop_finished(bool(self._owner.error))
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
