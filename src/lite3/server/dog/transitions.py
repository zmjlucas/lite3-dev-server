"""Dog motion transitions owned by the serialized control writer."""
import secrets
import struct
from typing import TYPE_CHECKING, cast

from lite3.server.dog.actions import (
    CONTINUATION_WINDOW, DogActions, MAX_SEQUENCE_ACTIONS,
    action_capabilities, action_velocity, feedback_status,
)
from lite3.protocol.dog import DEFAULT_TRANSLATION_SPEED, DEFAULT_TURN_SPEED
from lite3.server.dog.state import posture_source
from lite3.server.dog.crawl import CrawlToggle

if TYPE_CHECKING:
    from typing import Dict, Optional, Tuple
    from lite3.protocol.wire import (
        DogAutonomousStatus, DogCrawlStatus, DogFeedback, DogPhase, DogPostureName, DogPostureStatus,
        DogStatus, VelocityAxis, VelocityLimit,
    )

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
CRAWL_TOGGLE = 0x21010406
AUTONOMOUS = 0x21010C03
MANUAL = 0x21010C02
MANUAL_AXES = (('vx', 0x21010130), ('vy', 0x21010131), ('yaw', 0x21010135))
MANUAL_PERIOD = 0.04
DRIVE_PREPARE_TIMEOUT = 3.0
ACTION_FIELDS = ('name', 'speed', 'duration', 'timeout', 'preparation_timeout')
AXES: 'Tuple[Tuple[VelocityAxis, int], ...]' = (('vx', 0x0140), ('vy', 0x0145), ('yaw', 0x0141))
LIMITS: 'Dict[VelocityLimit, float]' = {'vx': 1.0, 'vy': 0.1, 'yaw': 0.3, 'ttl': 0.5}


def _command(code, value=0):
    return struct.pack('<III', code, value & 0xffffffff, 0)


def _velocity(code, value):
    return struct.pack('<IIId', code, 8, 1, value)


class DogTransitions:
    """Dog lifecycle under the shared control owner's lock and writer.

    Shared ownership and transport remain with the control owner. The private
    context supplies only the capabilities required to coordinate with it.
    """

    def __init__(self, context, clock) -> None:
        self._context = context
        self._clock = clock
        self._actions = DogActions(clock)
        self._crawl = CrawlToggle(context, clock)
        self._phase: 'DogPhase' = 'disarmed'
        self._velocity: 'Dict[VelocityAxis, float]' = dict((name, 0.0) for name, _ in AXES)
        self._velocity_deadline = None
        self._drive_manual = False
        self._drive_stage = None
        self._drive_deadline = None
        self._drive_next_at = 0.0
        self._drive_gait_sent_at = None
        self._drive_velocity = dict(self._velocity)
        self._stage = 0
        self._stage_deadline = 0.0
        self._posture_action: 'Optional[DogPostureStatus]' = None
        self._posture_target = None
        self._posture_source = None
        self._posture_sent_at = None
        self._posture_gait_sent_at = None
        self._posture_deadline = None
        self._autonomous_action: 'Optional[DogAutonomousStatus]' = None
        self._autonomous_source = None
        self._autonomous_previous_phase = 'disarmed'

    @property
    def phase(self):
        return self._phase

    @property
    def manual_output(self):
        return self._drive_manual

    @property
    def posture_target(self):
        return self._posture_target

    def posture_write_authorized(self, now):
        return self._posture_deadline is not None and now < self._posture_deadline

    def deadlines(self):
        drive_deadline = self._drive_deadline if self._drive_stage is not None else self._actions.duration_deadline
        return drive_deadline, self._actions.timeout_deadline, self._velocity_deadline

    def lookup(self, action_id):
        return self._actions.lookup(action_id)

    def prune(self):
        self._actions.prune()

    def invalidate_continuation(self):
        self._actions.invalidate_continuation()

    def stop(self, reason, action_phase):
        self._actions.stop(action_phase, reason)
        self._crawl.stop(action_phase, reason)
        if self._posture_running():
            self._posture_action.update(phase=action_phase, reason=reason)
        if self._autonomous_running():
            self._autonomous_action.update(phase=action_phase, reason=reason)
        self._velocity = dict((name, 0.0) for name, _ in AXES)
        self._velocity_deadline = None
        self._drive_manual = False
        self._drive_stage = None
        self._drive_deadline = None
        self._stage = 0

    def stop_started(self, stopping, error):
        self._phase = 'stopping' if stopping else ('error' if error else 'disarmed')

    def stop_finished(self, error):
        self._phase = 'error' if error else 'disarmed'

    def feedback(self) -> 'DogFeedback':
        return self._feedback_locked()

    def _raw_velocity_ready(self, feedback):
        return (self._phase in ('ready', 'moving') and not self._drive_manual
                and self._drive_stage is None and not self._actions.running
                and feedback['motion_ready'] and feedback['gait_state'] == 0)

    def status(self, feedback: 'DogFeedback', error: 'Optional[str]',
               stop_revision: 'Optional[str]', actions_allowed: bool, motion_allowed: bool) -> 'DogStatus':
        return {
            'phase': self._phase,
            'velocity': dict(self._velocity),
            'limits': dict(LIMITS),
            'capabilities': action_capabilities(LIMITS),
            'raw_velocity_ready': self._raw_velocity_ready(feedback),
            'error': error,
            'stop_verified': False,
            'stop_revision': stop_revision,
            'simulated': False,
            'feedback': feedback,
            'action': self._actions.status(),
            'sequence': self._actions.sequence_status(),
            'posture_action': (cast('DogPostureStatus', dict(self._posture_action))
                               if self._posture_action else None),
            'autonomous_action': (cast('DogAutonomousStatus', dict(self._autonomous_action))
                                  if self._autonomous_action else None),
            'crawl_action': (cast('DogCrawlStatus', dict(self._crawl.action))
                             if self._crawl.action else None),
            'crawl_supported': True,
            'actions_enabled': (actions_allowed and self._phase == 'ready' and feedback['standing']),
            'motion_enabled': motion_allowed,
        }

    def request(self, action, body):
        if not self._context.dog_enabled:
            raise self._context.error_type('locked', 'Dog output is disabled')
        if action in POSTURE_ROUTES:
            return self._request_posture(action, body)
        if action == 'dog/set-autonomous':
            return self._request_mode(body)
        if action == 'dog/toggle-crawl':
            self._crawl.request(body, self._phase, self._feedback_locked())
            self._actions.invalidate_continuation()
            self._phase = 'preparing'
            self._context.schedule(self._clock())
            return
        if action == 'dog/action':
            return self._request_action(body)
        if action == 'dog/action/sequence':
            return self._request_sequence(body)
        if action == 'dog/velocity':
            return self._request_velocity(body)
        raise ValueError('Unknown dog request')

    def _request_posture(self, action, body):
        self._context.fields(body, ('lease', 'seq'), ('lease', 'seq'))
        sequence = self._context.motion(body)
        posture_name, destination, conditional = POSTURE_ROUTES[action]
        if self._posture_running():
            raise self._context.error_type('conflict', 'A posture transition is in progress')
        feedback = self._feedback_locked()
        posture = self._checked_posture(feedback, destination)
        if posture == destination and not conditional:
            hint = 'stand_up_if_not' if destination == 'standing' else 'lie_down_if_not'
            managed = 'standUpIfNot' if destination == 'standing' else 'lieDownIfNot'
            label = 'standing' if destination == 'standing' else 'lying down'
            raise self._context.error_type(
                'conflict', "Dog is already {}. Call {}() or run DogPosture('{}').".format(label, hint, managed))
        if self._phase not in ('disarmed', 'ready') or self._context.stop_remaining or self._actions.running:
            raise self._context.error_type('conflict', 'Stop current motion before changing posture')
        self._context.accept(sequence, invalidate=True)
        self._actions.invalidate_continuation()
        self._posture_action = dict(id=secrets.token_urlsafe(12), name=posture_name, phase='running', reason=None)
        self._posture_target = destination
        self._posture_source = posture
        self._posture_sent_at = None
        self._posture_gait_sent_at = None
        self._posture_deadline = self._clock() + POSTURE_TIMEOUT
        self._stage = 0 if posture != destination else 1
        self._stage_deadline = self._clock()
        self._context.schedule(self._clock())
        if posture == destination and (destination == 'lying' or
                                       (self._phase == 'ready' and feedback['standing']
                                        and feedback['gait_state'] == 0
                                        and not self._drive_manual)):
            if destination == 'lying':
                self._phase = 'disarmed'
            self._posture_action['phase'] = 'completed'
        else:
            self._phase = 'preparing'

    def _request_mode(self, body):
        self._context.fields(body, ('lease', 'seq', 'enabled'), ('lease', 'seq', 'enabled'))
        sequence = self._context.motion(body)
        if type(body['enabled']) is not bool:
            raise self._context.error_type('invalid_request', 'enabled must be a boolean')
        if (self._phase not in ('disarmed', 'ready') or self._context.stop_remaining
                or self._actions.running or self._posture_running()):
            raise self._context.error_type('conflict', 'Autonomous mode requires idle control')
        source = self._checked_posture(self._feedback_locked())
        self._context.accept(sequence, invalidate=True)
        self._actions.invalidate_continuation()
        self._autonomous_action = dict(id=secrets.token_urlsafe(12), enabled=body['enabled'],
                                       phase='running', reason=None)
        self._autonomous_source = source
        self._autonomous_previous_phase = self._phase
        self._phase = 'preparing'
        self._context.schedule(self._clock())

    def _action_parameters(self, item):
        translation = item['name'] in ('forward', 'backward')
        speed = item.get('speed', DEFAULT_TRANSLATION_SPEED if translation else DEFAULT_TURN_SPEED)
        try:
            velocity = action_velocity(item['name'], speed, item['duration'], LIMITS)
        except ValueError as error:
            raise self._context.error_type('invalid_request', str(error)) from None
        action = dict(name=item['name'], speed=float(speed), duration=float(item['duration']))
        for field in ('timeout', 'preparation_timeout'):
            limit = self._context.number(item, field, 0, float('inf')) if field in item else 30.0
            if limit == 0:
                raise self._context.error_type('invalid_request', '{} must be positive'.format(field))
            action[field] = limit
        return action, velocity

    def _request_action(self, body):
        self._context.fields(body, ('lease', 'seq') + ACTION_FIELDS, ('lease', 'seq', 'name', 'duration'))
        sequence = self._context.motion(body)
        action, values = self._action_parameters(body)
        if self._phase != 'ready' or self._actions.running:
            raise self._context.error_type('conflict', 'Prepare the dog and wait for idle readiness before an action')
        feedback = self._feedback_locked()
        if not feedback['standing']:
            raise self._context.error_type('conflict', feedback['reason'] or 'Fresh stable standing feedback is required')
        self._context.accept(sequence, invalidate=True)
        self._velocity_deadline = None
        self._actions.start(action)
        self._activate_drive(values)
        self._phase = 'moving'
        self._context.schedule(self._clock())

    def _request_sequence(self, body):
        self._context.fields(body, ('lease', 'seq', 'actions', 'continue_from'), ('lease', 'seq', 'actions'))
        sequence = self._context.motion(body)
        actions = body['actions']
        if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_SEQUENCE_ACTIONS:
            raise self._context.error_type('invalid_request', 'Dog sequence must contain 1 to {} actions'.format(MAX_SEQUENCE_ACTIONS))
        velocities, normalized = [], []
        for item in actions:
            self._context.fields(item, ACTION_FIELDS, ('name', 'duration'))
            action, velocity = self._action_parameters(item)
            normalized.append(action)
            velocities.append(velocity)
        self._context.expire()
        self._context.motion(body)
        now = self._clock()
        if self._phase != 'ready' or self._actions.running:
            raise self._context.error_type('conflict', 'Prepare the dog and wait for idle readiness before an action')
        feedback = self._feedback_locked()
        previous_id = body.get('continue_from')
        if previous_id is not None and (not isinstance(previous_id, str) or not previous_id):
            raise self._context.error_type('invalid_request', 'continue_from must identify the previous sequence')
        continuing = self._actions.can_continue(previous_id, self._context.lease, now)
        if previous_id is not None and not continuing:
            raise self._context.error_type('conflict', 'Dog sequence continuation expired or was superseded')
        if not feedback['standing'] and not (continuing and feedback['motion_ready']):
            raise self._context.error_type('conflict', feedback['reason'] or 'Fresh stable standing feedback is required')
        self._context.accept(sequence, invalidate=True)
        self._velocity_deadline = None
        self._actions.start_sequence(normalized, self._context.lease)
        self._activate_drive(velocities[0])
        self._phase = 'moving'
        self._context.schedule(self._clock())

    def _request_velocity(self, body):
        self._context.fields(body, ('lease', 'seq', 'vx', 'vy', 'yaw', 'ttl'),
                             ('lease', 'seq', 'vx', 'vy', 'yaw', 'ttl'))
        sequence = self._context.motion(body)
        values = dict((name, self._context.number(body, name, -LIMITS[name], LIMITS[name]))
                      for name, _ in AXES)
        ttl = self._context.number(body, 'ttl', 0.0, LIMITS['ttl'])
        if ttl <= 0:
            raise self._context.error_type('invalid_request', 'ttl must be greater than zero')
        if self._phase not in ('ready', 'moving'):
            raise self._context.error_type('conflict', 'Explicit dog preparation is required')
        if self._actions.running:
            raise self._context.error_type('conflict', 'Stop the current dog action before sending velocity')
        if not self._raw_velocity_ready(self._feedback_locked()):
            raise self._context.error_type('conflict', 'Prepare low-speed autonomous mode before raw velocity')
        self._context.accept(sequence, invalidate=True)
        self._actions.invalidate_continuation()
        self._velocity = values
        self._velocity_deadline = self._clock() + ttl
        self._phase = 'moving'

    def expire(self, now):
        if self._velocity_deadline is not None:
            if now >= self._velocity_deadline:
                self._context.stop('expired')
            elif not self._raw_velocity_ready(self._feedback_locked()):
                self._context.stop('Dog feedback no longer permits raw velocity', 'fault')
        elif self._actions.running:
            timeout_reason = self._actions.timeout_reason(now)
            feedback = self._feedback_locked()
            if (self._drive_deadline is not None and now >= self._drive_deadline
                    and self._drive_deadline < self._actions.timeout_deadline):
                self._context.stop('Dog speed preparation timed out', 'fault')
            elif timeout_reason:
                self._context.stop(timeout_reason, 'timed_out')
            elif not feedback['motion_ready']:
                self._context.stop(feedback['reason'] or 'Dog state is unsuitable for motion', 'fault')
            elif self._drive_stage is None and feedback['gait_state'] != 0:
                self._context.stop('Dog gait changed during the action', 'fault')
            elif self._actions.duration_deadline is not None and now >= self._actions.duration_deadline:
                if self._actions.sequence_running:
                    if self._actions.sequence_finishing:
                        return
                    next_action = self._actions.advance_sequence()
                    if next_action is not None:
                        values = action_velocity(next_action['name'], next_action['speed'],
                                                 next_action['duration'], LIMITS)
                        self._activate_drive(values)
                    else:
                        self._velocity = dict((name, 0.0) for name, _ in AXES)
                    self._context.bump_generation()
                    self._context.schedule(now)
                    self._context.wake()
                else:
                    self._context.stop('duration_elapsed', 'completed')

    def _feedback_locked(self):
        return feedback_status(self._context.dog_state)

    def _posture_running(self):
        return self._posture_action is not None and self._posture_action['phase'] == 'running'

    def _autonomous_running(self):
        return self._autonomous_action is not None and self._autonomous_action['phase'] == 'running'

    def _checked_posture(self, feedback, destination=None):
        source = posture_source(feedback, destination)
        if source is None:
            raise self._context.error_type('conflict',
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
            self._context.stop('Posture transition timed out', 'fault')
            return
        if self._stage == 0:
            if not self._context.send(_command(STATIONARY), generation):
                return
            if generation != self._context.generation:
                return
            try:
                current = self._checked_posture(self._feedback_locked(), self._posture_target)
                if current != self._posture_source:
                    raise self._context.error_type('conflict', 'Dog posture changed before toggle dispatch')
            except self._context.error_type as error:
                self._context.stop(str(error), 'fault')
                return
            self._stage = 1
            if not self._context.send(_command(POSTURE_TOGGLE), generation, posture=self._posture_source):
                return
            self._posture_sent_at = self._clock()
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
            if self._stage <= 4:
                # The voice-stop command can leave the controller in voice mode.
                # Manual mode clears it before autonomous velocity is selected.
                code = (MOVE, LOW_GAIT, MANUAL, AUTONOMOUS)[self._stage - 1]
                if not self._context.send(_command(code), generation):
                    return
                if code == LOW_GAIT:
                    self._posture_gait_sent_at = self._clock()
                self._stage += 1
                self._stage_deadline = self._clock() + .2
                return
            if (not feedback['standing'] or feedback['gait_state'] != 0
                    or self._posture_gait_sent_at is None or feedback.get('sample_monotonic') is None
                    or feedback['sample_monotonic'] <= self._posture_gait_sent_at):
                return
            self._drive_manual = False
            self._drive_stage = None
            self._drive_deadline = None
            self._phase = 'ready'
        else:
            self._phase = 'disarmed'
        self._posture_action.update(phase='completed', reason=None)

    def _autonomous_tick(self, generation):
        try:
            if self._checked_posture(self._feedback_locked()) != self._autonomous_source:
                raise self._context.error_type('conflict', 'Dog posture changed before mode dispatch')
        except self._context.error_type as error:
            self._context.stop(str(error), 'fault')
            return
        for packet in self.zero_packets():
            if not self._context.send(packet, generation):
                return
        enabled = self._autonomous_action['enabled']
        command = AUTONOMOUS if enabled else MANUAL
        if not self._context.send(_command(command), generation, posture=self._autonomous_source, mode=True):
            return
        self._drive_manual = not enabled
        self._phase = self._autonomous_previous_phase if self._autonomous_source == 'standing' else 'disarmed'
        self._autonomous_action.update(phase='completed', reason=None)

    @staticmethod
    def zero_packets():
        return (tuple(_command(code) for _, code in MANUAL_AXES)
                + tuple(_velocity(code, 0.0) for _, code in AXES))

    def _activate_drive(self, values):
        """Retain a matching mode across segments; prepare changes at zero output."""
        prepare = self._drive_manual or self._feedback_locked()['gait_state'] != 0
        self._drive_manual = False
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
        for packet in self.zero_packets():
            if not self._context.send(packet, generation):
                return False
        now = self._clock()
        if now < self._drive_next_at:
            return False
        stage = self._drive_stage
        if stage < 3:
            code = (MOVE, LOW_GAIT, AUTONOMOUS)[stage]
            if not self._context.send(_command(code), generation) or generation != self._context.generation:
                return False
            if stage == 1:
                self._drive_gait_sent_at = self._clock()
            self._drive_stage += 1
            self._drive_next_at = self._clock() + .2
            return False
        feedback = self._feedback_locked()
        if (not feedback['standing'] or feedback['gait_state'] != 0
                or feedback.get('sample_monotonic') is None
                or self._drive_gait_sent_at is None
                or feedback['sample_monotonic'] <= self._drive_gait_sent_at):
            return False
        self._drive_stage = None
        self._drive_deadline = None
        self._velocity = dict(self._drive_velocity)
        return True

    def writer_step(self, generation):
        with self._context.lock:
            if generation != self._context.generation:
                return
            if self._crawl.running:
                if self._crawl.dispatch(generation, self._feedback_locked(), self.zero_packets(),
                                        _command(MOVE), _command(CRAWL_TOGGLE)):
                    self._phase = self._crawl.previous_phase
                return
            if self._autonomous_running():
                self._autonomous_tick(generation)
                return
            if self._posture_running():
                for packet in self.zero_packets():
                    if not self._context.send(packet, generation):
                        return
                self._posture_tick(generation)
                return
            if generation != self._context.generation:
                return
            manual = self._drive_manual
            if not self._drive_tick(generation):
                return
            values = dict(self._velocity)
            finishing = self._actions.sequence_finishing
            first_output = self._actions.running and self._actions.duration_deadline is None
            zero_action = not any(values.values())
        # Clear unused axes before starting the next axis. Batch completion also
        # requires zero writes on both command families.
        packets = ([(packet, False) for packet in self.zero_packets()] if finishing else [
            (_command(code, (32767 if values[name] > 0 else -32767) if values[name] else 0)
             if manual else _velocity(code, values[name]), values[name] != 0)
            for name, code in sorted(MANUAL_AXES if manual else AXES, key=lambda axis: values[axis[0]] != 0)])
        for packet, nonzero in packets:
            start_action = first_output and (nonzero or zero_action)
            if not self._context.send(packet, generation,
                                      on_dispatch=self._actions.mark_started if start_action else None):
                return
            if start_action:
                first_output = False
        with self._context.lock:
            if generation == self._context.generation and self._actions.sequence_finishing:
                self._context.expire()
                if generation == self._context.generation and self._actions.sequence_finishing:
                    self._actions.complete_sequence_zeroed()
                    self._phase = 'ready'


DOG_REQUESTS = frozenset(POSTURE_ROUTES) | frozenset((
    'dog/set-autonomous', 'dog/toggle-crawl', 'dog/action', 'dog/action/sequence', 'dog/velocity',
))
