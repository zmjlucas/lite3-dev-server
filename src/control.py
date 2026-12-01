"""Lease-based Lite3 control with one bounded, independently scheduled UDP writer.

Dev simulation opens no motion socket. Hardware UDP has no acknowledgement, so neither
successful preparation nor successful stop writes establish a physical state.
The dog and R5 share ownership and stop handling.
"""
import ipaddress
import math
import secrets
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING or not __package__:
    from arm_actions import SimulatedArmActions
    from dog_actions import DogActions, MAX_SEQUENCE_ACTIONS, SPEED_GAITS, SPEED_LEVELS, action_capabilities, action_velocity, feedback_status
    from dog_state import posture_source
else:
    from .arm_actions import SimulatedArmActions
    from .dog_actions import DogActions, MAX_SEQUENCE_ACTIONS, SPEED_GAITS, SPEED_LEVELS, action_capabilities, action_velocity, feedback_status
    from .dog_state import posture_source

if TYPE_CHECKING:
    from typing import Any, Dict, Literal, Optional, Tuple, Union
    from lite3_dev_server._wire import (
        AcquireResponse, ArmJoint, ControlMode, ControlStatus, DogPhase, Environment as EnvironmentType, VelocityAxis,
        VelocityLimit, ArmOperation, DogActionStatus, DogAutonomousStatus, DogPostureName, DogPostureStatus, SpeedLevel,
    )

    ControlErrorCode = Literal['invalid_request', 'not_found', 'conflict', 'locked', 'unavailable']

HEARTBEAT = 0x21040001
VOICE = 0x21010C0A
POSTURE_TOGGLE = 0x21010202
POSTURE_TIMEOUT = 10.0
POSTURE_ROUTES: 'Dict[str, Tuple[DogPostureName, str, bool]]' = {
    'dog/stand': ('standUp', 'standing', False),
    'dog/stand-up': ('standUp', 'standing', False),
    'dog/stand-up-if-not': ('standUpIfNot', 'standing', True),
    'dog/lie-down': ('lieDown', 'lying', False),
    'dog/lie-down-if-not': ('lieDownIfNot', 'lying', True),
}
STATIONARY = 0x21010D05
MOVE = 0x21010D06
LOW_GAIT = 0x21010300
AUTONOMOUS = 0x21010C03
MANUAL = 0x21010C02
MANUAL_AXES = (('vx', 0x21010130), ('vy', 0x21010131), ('yaw', 0x21010135))
MANUAL_PERIOD = 0.04
DRIVE_PREPARE_TIMEOUT = 3.0
AXES: 'Tuple[Tuple[VelocityAxis, int], ...]' = (('vx', 0x0140), ('vy', 0x0145), ('yaw', 0x0141))
LIMITS: 'Dict[VelocityLimit, float]' = {'vx': 0.2, 'vy': 0.1, 'yaw': 0.3, 'ttl': 0.5}
JOINT_LIMITS: 'Dict[ArmJoint, float]' = {'b': 180.0, 's': 90.0, 'e': 90.0, 'w': 90.0, 'h': 45.0}
ARM_BLOCK_REASON = 'Arm motion is unavailable.'
PERIOD = 0.05
LEASE_SECONDS = 2.0
SEND_TIMEOUT = 0.01
STOP_BURSTS = 10
CONTINUATION_WINDOW = 2.0


def _command(code, value=0):
    return struct.pack('<III', code, value & 0xffffffff, 0)


def _velocity(code, value):
    return struct.pack('<IIId', code, 8, 1, value)


class ControlError(ValueError):
    def __init__(self, code: 'ControlErrorCode', message: str) -> None:
        super().__init__(message)
        self.code = code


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
        self._actions = DogActions(clock)
        self._dog_sequence_owner: 'Optional[str]' = None
        self._dog_sequence_deadline: 'Optional[float]' = None
        self._dog_sequence_finishing = False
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
        self._phase: 'DogPhase' = 'disarmed'
        self._velocity: 'Dict[VelocityAxis, float]' = dict((name, 0.0) for name, _ in AXES)
        self._velocity_deadline = None
        self._speed_level: 'SpeedLevel' = 'low'
        self._drive_level: 'Optional[SpeedLevel]' = None
        self._drive_stage: 'Optional[int]' = None
        self._drive_deadline: 'Optional[float]' = None
        self._drive_next_at = 0.0
        self._drive_gait_sent_at: 'Optional[float]' = None
        self._drive_velocity = dict(self._velocity)
        self._positions: 'Dict[ArmJoint, float]' = dict((name, 0.0) for name in JOINT_LIMITS)
        self._stage = 0
        self._stage_deadline = 0.0
        self._next_cycle = 0.0
        self._stop_remaining = 0
        self._stop_revision: 'Optional[str]' = None
        self._next_stop = 0.0
        self._posture_action: 'Optional[DogPostureStatus]' = None
        self._posture_target: 'Optional[str]' = None
        self._posture_source = None
        self._posture_sent_at = None
        self._posture_gait_sent_at = None
        self._posture_deadline = None
        self._autonomous_action: 'Optional[DogAutonomousStatus]' = None
        self._autonomous_source: 'Optional[str]' = None
        self._autonomous_previous_phase: 'DogPhase' = 'disarmed'
        self._simulated_posture = 'lying'
        self._simulated_gait = 0
        self._simulated_sample_at = self._clock()
        self._simulated_transition = None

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
                self._phase = 'error' if self._error else 'disarmed'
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

    def _status_locked(self) -> 'ControlStatus':
        simulated = self.simulate
        feedback = self._feedback_locked()
        result: 'ControlStatus' = {
            'mode': self.mode,
            'environment': self.environment,
            'server_monotonic': self._clock(),
            'estop': self._estop,
            'safety_revision': self._safety_revision,
            'lease_active': self._lease is not None,
            'dog': {
                'phase': self._phase,
                'velocity': dict(self._velocity),
                'limits': dict(LIMITS),
                'capabilities': action_capabilities(LIMITS, self._speed_level),
                'speed_level': self._speed_level,
                'raw_velocity_ready': (self._phase in ('ready', 'moving') and self._drive_level is None
                                       and self._drive_stage is None and not self._actions.running
                                       and feedback['motion_ready'] and feedback['gait_state'] == 0),
                'error': self._error,
                'stop_verified': False,
                'stop_revision': self._stop_revision,
                'simulated': simulated,
                'feedback': feedback,
                'action': self._actions.status(),
                'sequence': self._actions.sequence_status(),
                'posture_action': cast('DogPostureStatus', dict(self._posture_action)) if self._posture_action else None,
                'autonomous_action': (cast('DogAutonomousStatus', dict(self._autonomous_action))
                                      if self._autonomous_action else None),
                'actions_enabled': (self._dog_enabled and self.mode == 'hardware'
                                    and not self._closed and not self._estop and not self._error
                                    and self._lease is not None and self._phase == 'ready'
                                    and feedback['standing']),
                'motion_enabled': (self._dog_enabled and self.mode == 'hardware'
                                   and not self._closed and not self._estop),
            },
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
                    return self._actions.lookup(body['id'])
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
                    self._phase = 'disarmed'
            elif action in ('dog/stop', 'arm/stop', 'control/estop'):
                self._fields(body, () if action == 'control/estop' else ('lease',))
                if action in ('dog/stop', 'arm/stop') and 'lease' in body:
                    self._owner_locked(body)
                if action == 'control/estop':
                    self._estop = True
                    self._safety_revision = secrets.token_urlsafe(32)
                self._stop_locked(action)
            elif action in POSTURE_ROUTES:
                if not self._dog_enabled:
                    raise ControlError('locked', 'Dog output is disabled')
                self._fields(body, ('lease', 'seq'), ('lease', 'seq'))
                sequence = self._motion_locked(body)
                posture_name, destination, conditional = POSTURE_ROUTES[action]
                if self._posture_running():
                    raise ControlError('conflict', 'A posture transition is in progress')
                feedback = self._feedback_locked()
                posture = self._checked_posture(feedback, destination)
                if posture == destination and not conditional:
                    hint = 'stand_up_if_not' if destination == 'standing' else 'lie_down_if_not'
                    label = 'standing' if destination == 'standing' else 'lying down'
                    raise ControlError('conflict', 'Dog is already {}. Call {}() explicitly.'.format(label, hint))
                if self._phase not in ('disarmed', 'ready') or self._stop_remaining or self._actions.running:
                    raise ControlError('conflict', 'Stop current motion before changing posture')
                self._sequence = sequence
                self._generation += 1
                self._dog_sequence_owner = None
                self._posture_action = dict(id=secrets.token_urlsafe(12), name=posture_name, phase='running', reason=None)
                self._posture_target = destination
                self._posture_source = posture
                self._posture_sent_at = None
                self._posture_gait_sent_at = None
                self._posture_deadline = self._clock() + POSTURE_TIMEOUT
                self._stage = 0 if posture != destination else 1
                self._stage_deadline = self._clock()
                self._next_cycle = self._clock()
                if posture == destination and (destination == 'lying' or
                                               (self._phase == 'ready' and feedback['standing']
                                                and feedback['gait_state'] == 0
                                                and self._drive_level is None)):
                    if destination == 'lying':
                        self._phase = 'disarmed'
                    self._posture_action['phase'] = 'completed'
                else:
                    self._phase = 'preparing'
            elif action == 'dog/set-speed':
                if not self._dog_enabled:
                    raise ControlError('locked', 'Dog output is disabled')
                self._fields(body, ('lease', 'seq', 'level'), ('lease', 'seq'))
                sequence = self._motion_locked(body)
                level = body.get('level', 'low')
                if not isinstance(level, str) or level not in SPEED_LEVELS:
                    raise ControlError('invalid_request', 'level must be low, medium or high')
                if self._phase not in ('disarmed', 'ready') or self._actions.running or self._posture_running():
                    raise ControlError('conflict', 'SetSpeed requires idle control')
                self._sequence = sequence
                self._speed_level = cast('SpeedLevel', level)
                self._dog_sequence_owner = None
            elif action == 'dog/set-autonomous':
                if not self._dog_enabled:
                    raise ControlError('locked', 'Dog output is disabled')
                self._fields(body, ('lease', 'seq', 'enabled'), ('lease', 'seq', 'enabled'))
                sequence = self._motion_locked(body)
                if type(body['enabled']) is not bool:
                    raise ControlError('invalid_request', 'enabled must be a boolean')
                if (self._phase not in ('disarmed', 'ready') or self._stop_remaining
                        or self._actions.running or self._posture_running()):
                    raise ControlError('conflict', 'Autonomous mode requires idle control')
                source = self._checked_posture(self._feedback_locked())
                self._sequence = sequence
                self._generation += 1
                self._dog_sequence_owner = None
                self._autonomous_action = dict(id=secrets.token_urlsafe(12), enabled=body['enabled'],
                                               phase='running', reason=None)
                self._autonomous_source = source
                self._autonomous_previous_phase = self._phase
                self._phase = 'preparing'
                self._next_cycle = self._clock()
            elif action == 'dog/action':
                if not self._dog_enabled:
                    raise ControlError('locked', 'Dog output is disabled')
                translation = body.get('name') in ('forward', 'backward')
                fields = ('lease', 'seq', 'name', 'duration') if translation else ('lease', 'seq', 'name', 'speed', 'duration')
                self._fields(body, fields, fields)
                sequence = self._motion_locked(body)
                try:
                    values = action_velocity(body['name'], body.get('speed'), body['duration'], LIMITS, self._speed_level)
                except ValueError as error:
                    raise ControlError('invalid_request', str(error)) from None
                if self._phase != 'ready' or self._actions.running:
                    raise ControlError('conflict', 'Prepare the dog and wait for idle readiness before an action')
                feedback = self._feedback_locked()
                if not feedback['standing']:
                    raise ControlError('conflict', feedback['reason'] or 'Fresh stable standing feedback is required')
                self._sequence = sequence
                self._generation += 1
                self._dog_sequence_owner = None
                self._velocity_deadline = None
                self._actions.start(body['name'], SPEED_LEVELS[self._speed_level] if translation else body['speed'],
                                    body['duration'], self._speed_level if translation else None)
                self._activate_drive(values, self._speed_level if translation else None)
                self._phase = 'moving'
                self._next_cycle = self._clock()
            elif action == 'dog/action/sequence':
                if not self._dog_enabled:
                    raise ControlError('locked', 'Dog output is disabled')
                self._fields(body, ('lease', 'seq', 'actions', 'deadline_monotonic', 'continue_from'),
                             ('lease', 'seq', 'actions', 'deadline_monotonic'))
                sequence = self._motion_locked(body)
                now = self._clock()
                deadline = self._number(body, 'deadline_monotonic', now, now + 3600.0)
                if deadline <= now:
                    raise ControlError('conflict', 'Dog sequence deadline elapsed')
                actions = body['actions']
                if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_SEQUENCE_ACTIONS:
                    raise ControlError('invalid_request', 'Dog sequence must contain 1 to {} actions'.format(MAX_SEQUENCE_ACTIONS))
                velocities, normalized = [], []
                for item in actions:
                    translation = isinstance(item, dict) and item.get('name') in ('forward', 'backward')
                    item_fields = ('name', 'duration') if translation else ('name', 'speed', 'duration')
                    self._fields(item, item_fields, item_fields)
                    try:
                        velocities.append(action_velocity(item['name'], item.get('speed'), item['duration'],
                                                          LIMITS, self._speed_level))
                    except ValueError as error:
                        raise ControlError('invalid_request', str(error)) from None
                    normalized.append(dict(item, speed=SPEED_LEVELS[self._speed_level] if translation else item['speed'],
                                           speed_level=self._speed_level if translation else None))
                self._expire_locked()
                self._motion_locked(body)
                now = self._clock()
                if deadline <= now:
                    raise ControlError('conflict', 'Dog sequence deadline elapsed')
                if self._phase != 'ready' or self._actions.running:
                    raise ControlError('conflict', 'Prepare the dog and wait for idle readiness before an action')
                feedback = self._feedback_locked()
                previous = self._actions.sequence_status()
                previous_id = body.get('continue_from')
                if previous_id is not None and (not isinstance(previous_id, str) or not previous_id):
                    raise ControlError('invalid_request', 'continue_from must identify the previous sequence')
                continuing = bool(previous_id is not None and self._dog_sequence_owner == self._lease
                                  and previous is not None and previous['id'] == previous_id
                                  and previous['phase'] == 'completed' and previous['zeroed_at'] is not None
                                  and 0 <= now - previous['zeroed_at'] <= CONTINUATION_WINDOW)
                if previous_id is not None and not continuing:
                    raise ControlError('conflict', 'Dog sequence continuation expired or was superseded')
                if not feedback['standing'] and not (continuing and feedback['motion_ready']):
                    raise ControlError('conflict', feedback['reason'] or 'Fresh stable standing feedback is required')
                self._sequence = sequence
                self._generation += 1
                self._dog_sequence_owner = self._lease
                self._dog_sequence_deadline = deadline
                self._dog_sequence_finishing = False
                self._velocity_deadline = None
                self._actions.start_sequence(normalized)
                self._activate_drive(velocities[0], normalized[0]['speed_level'])
                self._phase = 'moving'
                self._next_cycle = self._clock()
            elif action == 'dog/velocity':
                if not self._dog_enabled:
                    raise ControlError('locked', 'Dog output is disabled')
                self._fields(body, ('lease', 'seq', 'vx', 'vy', 'yaw', 'ttl'),
                             ('lease', 'seq', 'vx', 'vy', 'yaw', 'ttl'))
                sequence = self._motion_locked(body)
                values = dict((name, self._number(body, name, -LIMITS[name], LIMITS[name]))
                              for name, _ in AXES)
                ttl = self._number(body, 'ttl', 0.0, LIMITS['ttl'])
                if ttl <= 0:
                    raise ControlError('invalid_request', 'ttl must be greater than zero')
                if self._phase not in ('ready', 'moving'):
                    raise ControlError('conflict', 'Explicit dog preparation is required')
                feedback = self._feedback_locked()
                if not feedback['motion_ready'] or feedback['gait_state'] != 0 or self._drive_level is not None:
                    raise ControlError('conflict', 'Prepare low-speed autonomous mode before raw velocity')
                if self._actions.running:
                    raise ControlError('conflict', 'Stop the current dog action before sending velocity')
                self._sequence = sequence
                self._generation += 1
                self._dog_sequence_owner = None
                self._velocity = values
                self._velocity_deadline = self._clock() + ttl
                self._phase = 'moving'
            elif action == 'arm/action':
                if not self.simulate and self._arm_gateway is None:
                    raise ControlError('locked', ARM_BLOCK_REASON)
                self._fields(body, ('lease', 'seq', 'targets', 'duration', 'speed', 'acceleration', 'tolerance'),
                             ('lease', 'seq', 'targets', 'duration'))
                sequence = self._motion_locked(body)
                targets = body['targets']
                if not isinstance(targets, dict) or not targets or set(targets) - set(JOINT_LIMITS):
                    raise ControlError('invalid_request', 'targets must contain supported arm joints')
                checked = dict((joint, self._number(targets, joint, -float('inf'), float('inf')))
                               for joint in targets)
                duration = self._number(body, 'duration', 0.0, float('inf'))
                if duration <= 0:
                    raise ControlError('invalid_request', 'duration must be greater than zero')
                speed = self._number(body, 'speed', 0.0, float('inf')) if 'speed' in body else None
                acceleration = self._number(body, 'acceleration', 0.0, float('inf')) if 'acceleration' in body else 10.0
                tolerance = self._number(body, 'tolerance', 0.0, float('inf')) if 'tolerance' in body else 1.0
                if (speed is not None and speed <= 0) or acceleration <= 0:
                    raise ControlError('invalid_request', 'speed and acceleration must be greater than zero')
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
                self._dog_sequence_owner = None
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
                speed = self._number(body, 'speed', 0.0, float('inf'))
                acceleration = self._number(body, 'acceleration', 0.0, float('inf')) if 'acceleration' in body else 10.0
                tolerance = self._number(body, 'tolerance', 0.0, float('inf')) if 'tolerance' in body else 1.0
                if speed <= 0 or acceleration <= 0:
                    raise ControlError('invalid_request', 'speed and acceleration must be greater than zero')
                if self._arm_gateway is not None:
                    try:
                        self._arm_gateway.jog(joint, delta, speed, self._lease_deadline,
                                              acceleration=acceleration, tolerance=tolerance)
                    except ValueError as error:
                        raise ControlError('invalid_request', str(error)) from None
                    except RuntimeError as error:
                        raise ControlError('locked', str(error)) from None
                    self._sequence = sequence
                    self._dog_sequence_owner = None
                    return self._status_locked()
                target = self._positions[joint] + delta
                if not math.isfinite(target):
                    raise ControlError('invalid_request', 'Simulated joint target must be finite')
                self._sequence = sequence
                self._dog_sequence_owner = None
                self._positions[joint] = target
            else:
                raise ControlError('not_found', 'Unknown control action')
            self._wake.set()
            return self._status_locked()

    def _stop_locked(self, reason='stop', action_phase='cancelled'):
        self._stop_revision = secrets.token_urlsafe(12)
        self._actions.finish(action_phase, reason)
        if self._posture_running():
            self._posture_action.update(phase=action_phase, reason=reason)
        if self._autonomous_running():
            self._autonomous_action.update(phase=action_phase, reason=reason)
        self._arm_actions.cancel(reason)
        self._generation += 1
        self._lease = None
        self._dog_sequence_owner = None
        self._dog_sequence_deadline = None
        self._dog_sequence_finishing = False
        self._lease_deadline = 0.0
        self._velocity = dict((name, 0.0) for name, _ in AXES)
        self._velocity_deadline = None
        self._drive_level = None
        self._drive_stage = None
        self._drive_deadline = None
        self._stage = 0
        if self._arm_gateway is not None:
            self._arm_gateway.stop(reason)
        if self.mode == 'hardware' and not self.simulate and self._dog_enabled:
            self._stop_remaining = STOP_BURSTS
            self._next_stop = self._clock()
            self._phase = 'stopping'
        else:
            self._phase = 'error' if self._error else 'disarmed'
        self._wake.set()

    def _expire_locked(self, now=None):
        self._actions.prune()
        if now is None:
            now = self._clock()
        if ((self._lease is not None and now >= self._lease_deadline)
                or (self._velocity_deadline is not None and now >= self._velocity_deadline)):
            self._stop_locked('expired')
        elif (self._actions.sequence_running and self._dog_sequence_deadline is not None
              and now >= self._dog_sequence_deadline):
            self._stop_locked('sequence_deadline_elapsed', 'fault')
        elif self._actions.running:
            feedback = self._feedback_locked()
            if self._drive_deadline is not None and now >= self._drive_deadline:
                self._stop_locked('Dog speed preparation timed out', 'fault')
            elif self._actions.sequence_running and not feedback['motion_ready']:
                self._stop_locked(feedback['reason'] or 'Dog state is unsuitable for motion', 'fault')
            elif self._drive_stage is None and feedback['gait_state'] != (
                    SPEED_GAITS[self._drive_level][1] if self._drive_level is not None else 0):
                self._stop_locked('Dog gait changed during the action', 'fault')
            elif self._actions.deadline is not None and now >= self._actions.deadline:
                if self._actions.sequence_running:
                    if self._dog_sequence_finishing:
                        return
                    if self._actions.sequence_has_next:
                        next_action = self._actions.advance_sequence()
                        level = next_action['speed_level']
                        values = action_velocity(next_action['name'], None if level else next_action['speed'],
                                                 next_action['duration'], LIMITS, level or 'low')
                        self._activate_drive(values, level)
                    else:
                        self._velocity = dict((name, 0.0) for name, _ in AXES)
                        self._dog_sequence_finishing = True
                    self._generation += 1
                    self._next_cycle = now
                    self._wake.set()
                else:
                    self._stop_locked('duration_elapsed', 'completed')
            elif not feedback['motion_ready']:
                self._stop_locked(feedback['reason'] or 'Dog state is unsuitable for motion', 'fault')

    def _failure_locked(self):
        if self._error is None:
            self._safety_revision = secrets.token_urlsafe(32)
        self._error = 'Dog UDP send failed'
        if not self._stop_remaining:
            self._stop_locked('Dog UDP send failed', 'fault')

    def _feedback_locked(self):
        now = self._clock()
        if self._simulated_transition is not None and now >= self._simulated_transition[1]:
            self._simulated_posture = self._simulated_transition[0]
            self._simulated_sample_at = self._simulated_transition[1]
            self._simulated_transition = None
        sample_at = now if self.simulate and self._phase in ('preparing', 'ready', 'moving') else self._simulated_sample_at
        phase = 'preparing' if self._drive_stage is not None else self._phase
        return feedback_status(self.simulate, phase, self._dog_state,
                               self._simulated_posture, sample_at, self._simulated_gait)

    def _posture_running(self):
        return self._posture_action is not None and self._posture_action['phase'] == 'running'

    def _autonomous_running(self):
        return self._autonomous_action is not None and self._autonomous_action['phase'] == 'running'

    @staticmethod
    def _checked_posture(feedback, destination=None):
        source = posture_source(feedback, destination)
        if source is None:
            raise ControlError('conflict',
                               'Posture preflight rejected for {}: {} '
                               '(basic_state={}, gait_state={}, motion_state={}, age_s={}, '
                               'initialization={})'.format(
                                   destination or 'toggle', feedback.get('reason') or
                                   'Fresh stationary posture feedback is required',
                                   feedback.get('basic_state'), feedback.get('gait_state'),
                                   feedback.get('motion_state'), feedback.get('age_s'),
                                   feedback.get('initialization', 'unknown')))
        return source

    def _posture_tick(self, generation):
        """Called by the writer under its lock; a toggle is never retried."""
        now = self._clock()
        if now >= self._posture_deadline:
            self._stop_locked('Posture transition timed out', 'fault')
            return
        if self._stage == 0:
            if not self._send(_command(STATIONARY), generation):
                return
            if generation != self._generation:
                return
            try:
                current = self._checked_posture(self._feedback_locked(), self._posture_target)
                if current != self._posture_source:
                    raise ControlError('conflict', 'Dog posture changed before toggle dispatch')
            except ControlError as error:
                self._stop_locked(str(error), 'fault')
                return
            self._stage = 1
            if not self._send(_command(POSTURE_TOGGLE), generation, posture=self._posture_source):
                return
            self._posture_sent_at = self._clock()
            if self.simulate:
                self._simulated_posture = 'unknown'
                self._simulated_transition = (self._posture_target, self._clock() + 5.0)
            return
        feedback = self._feedback_locked()
        if (not feedback['fresh'] or feedback.get('posture') != self._posture_target
                or (self._posture_sent_at is not None and
                    (feedback.get('sample_monotonic') is None or
                     feedback['sample_monotonic'] <= self._posture_sent_at))):
            return
        if self._posture_target == 'standing':
            if now < self._stage_deadline:
                return
            if self._stage <= 3:
                code = (MOVE, LOW_GAIT, AUTONOMOUS)[self._stage - 1]
                if not self._send(_command(code), generation):
                    return
                if code == LOW_GAIT:
                    self._posture_gait_sent_at = self._clock()
                    if self.simulate:
                        self._simulated_gait = 0
                self._stage += 1
                self._stage_deadline = self._clock() + .2
                return
            if (not feedback['standing'] or feedback['gait_state'] != 0
                    or self._posture_gait_sent_at is None or feedback.get('sample_monotonic') is None
                    or feedback['sample_monotonic'] <= self._posture_gait_sent_at):
                return
            self._drive_level = None
            self._drive_stage = None
            self._drive_deadline = None
            self._phase = 'ready'
        else:
            self._phase = 'disarmed'
        self._posture_action.update(phase='completed', reason=None)

    def _autonomous_tick(self, generation):
        try:
            if self._checked_posture(self._feedback_locked()) != self._autonomous_source:
                raise ControlError('conflict', 'Dog posture changed before mode dispatch')
        except ControlError as error:
            self._stop_locked(str(error), 'fault')
            return
        for packet in self._zero_packets():
            if not self._send(packet, generation):
                return
        enabled = self._autonomous_action['enabled']
        command = AUTONOMOUS if enabled else MANUAL
        if not self._send(_command(command), generation, posture=self._autonomous_source, mode=True):
            return
        self._drive_level = None if enabled else self._speed_level
        self._phase = self._autonomous_previous_phase if self._autonomous_source == 'standing' else 'disarmed'
        self._autonomous_action.update(phase='completed', reason=None)

    @staticmethod
    def _zero_packets():
        return (tuple(_command(code) for _, code in MANUAL_AXES)
                + tuple(_velocity(code, 0.0) for _, code in AXES))

    def _activate_drive(self, values, level):
        """Retain a matching mode across segments; prepare changes at zero output."""
        expected_gait = SPEED_GAITS[level][1] if level is not None else 0
        prepare = self._drive_level != level or self._feedback_locked()['gait_state'] != expected_gait
        self._drive_level = level
        self._drive_stage = 0 if prepare else None
        self._drive_deadline = self._clock() + DRIVE_PREPARE_TIMEOUT if prepare else None
        self._drive_gait_sent_at = None
        self._drive_next_at = self._clock()
        self._drive_velocity = dict(values)
        self._velocity = dict((name, 0.0) for name, _ in AXES) if prepare else dict(values)

    def _drive_tick(self, generation):
        """Prepare manual or autonomous mode, then require post-dispatch telemetry."""
        if self._drive_stage is None:
            return True
        for packet in self._zero_packets():
            if not self._send(packet, generation):
                return False
        now = self._clock()
        if now < self._drive_next_at:
            return False
        gait_command, target_gait = SPEED_GAITS[self._drive_level or 'low']
        stage = self._drive_stage
        if stage < 3:
            code = (MOVE, gait_command, MANUAL if self._drive_level is not None else AUTONOMOUS)[stage]
            if not self._send(_command(code), generation) or generation != self._generation:
                return False
            if stage == 1:
                self._drive_gait_sent_at = self._clock()
                if self.simulate:
                    self._simulated_gait = target_gait
            elif stage == 2 and self.simulate:
                # Model a new sample in the next writer stage, after gait dispatch.
                self._simulated_sample_at = self._clock()
            self._drive_stage += 1
            self._drive_next_at = self._clock() + .2
            return False
        feedback = self._feedback_locked()
        if (not feedback['standing'] or feedback['gait_state'] != target_gait
                or feedback.get('sample_monotonic') is None
                or self._drive_gait_sent_at is None
                or feedback['sample_monotonic'] <= self._drive_gait_sent_at):
            return False
        self._drive_stage = None
        self._drive_deadline = None
        self._velocity = dict(self._drive_velocity)
        return True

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
                                (not mode and (self._posture_deadline is None
                                               or now >= self._posture_deadline))):
                            return None
                        return self._socket.sendto(packet, self._target)

                    sent = self._dog_state.guarded_posture_send(
                        posture, guarded_write,
                        destination=None if mode else self._posture_target)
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
                if self._phase not in ('preparing', 'ready', 'moving') or now < self._next_cycle:
                    return
                self._next_cycle = now + (MANUAL_PERIOD if self._drive_level is not None else PERIOD)
        if stopping:
            # Cancel legacy voice actions that may have been started by another
            # controller before sending the remaining stop packets.
            # Failure of any datagram must not skip the remaining stop attempts.
            for packet in ((_command(VOICE, 0), _command(HEARTBEAT)) + self._zero_packets()
                           + (_command(STATIONARY),)):
                self._send(packet)
            with self._lock:
                if generation == self._generation:
                    self._stop_remaining -= 1
                    if not self._stop_remaining:
                        self._phase = 'error' if self._error else 'disarmed'
            return
        if not self._send(_command(HEARTBEAT), generation):
            return
        with self._lock:
            if generation != self._generation:
                return
            if self._autonomous_running():
                self._autonomous_tick(generation)
                return
            if self._posture_running():
                for packet in self._zero_packets():
                    if not self._send(packet, generation):
                        return
                self._posture_tick(generation)
                return
            if generation != self._generation:
                return
            manual = self._drive_level is not None
            if not self._drive_tick(generation):
                return
            values = dict(self._velocity)
            finishing = self._dog_sequence_finishing
        # Clear unused axes before starting the next axis. Batch completion also
        # requires zero writes on both command families.
        packets = ([(packet, False) for packet in self._zero_packets()] if finishing else [
            (_command(code, (32767 if values[name] > 0 else -32767) if values[name] else 0)
             if manual else _velocity(code, values[name]), values[name] != 0)
            for name, code in sorted(MANUAL_AXES if manual else AXES, key=lambda axis: values[axis[0]] != 0)])
        for packet, nonzero in packets:
            if not self._send(packet, generation):
                return
            if nonzero:
                with self._lock:
                    if generation == self._generation:
                        self._actions.mark_started()
        with self._lock:
            if generation == self._generation and self._dog_sequence_finishing:
                self._expire_locked()
                if generation == self._generation and self._dog_sequence_finishing:
                    self._actions.advance_sequence()
                    self._actions.mark_sequence_zeroed(self._clock())
                    self._dog_sequence_finishing = False
                    self._dog_sequence_deadline = None
                    self._phase = 'ready'

    def _run(self):
        try:
            while True:
                self._tick()
                with self._lock:
                    if self._closed and not self._stop_remaining:
                        break
                    delay = MANUAL_PERIOD if self._drive_level is not None else PERIOD
                    if self._actions.deadline is not None:
                        delay = max(0.0, min(delay, self._actions.deadline - self._clock()))
                    if self._dog_sequence_deadline is not None:
                        delay = max(0.0, min(delay, self._dog_sequence_deadline - self._clock()))
                self._wake.wait(delay)
                self._wake.clear()
        finally:
            with self._lock:
                if self._socket is not None:
                    self._socket.close()
                    self._socket = None
