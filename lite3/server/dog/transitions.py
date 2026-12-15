"""Dog motion transitions owned by the serialized control writer."""
import secrets
import struct
from typing import TYPE_CHECKING, cast

from lite3.server.dog.actions import (
    DogActions, MAX_SEQUENCE_ACTIONS,
    action_capabilities, feedback_status,
)
from lite3.protocol.dog import MAX_ACTION_DURATION, VELOCITY_LIMITS as LIMITS, dog_action_spec
from lite3.protocol.verification import balance_lost, feedback_missing
from lite3.server.dog.state import ModeGuard
from lite3.server.dog.posture import (
    POSTURE_ROUTES, PostureTransition, checked_posture,
)
from lite3.server.dog.crawl import CrawlToggle
from lite3.server.dog.drive import Drive, require_standing

if TYPE_CHECKING:
    from typing import Optional, Tuple
    from lite3.protocol.wire import (
        DogAutonomousStatus, DogCrawlStatus, DogFeedback, DogPhase, DogPostureStatus,
        DogStatus, VelocityAxis,
    )

HEARTBEAT = 0x21040001
VOICE = 0x21010C0A
POSTURE_TOGGLE = 0x21010202
STATIONARY = 0x21010D05
MOVE = 0x21010D06
LOW_GAIT = 0x21010300
CRAWL_TOGGLE = 0x21010406
AUTONOMOUS = 0x21010C03
MANUAL = 0x21010C02
MANUAL_AXES = (('vx', 0x21010130), ('vy', 0x21010131), ('yaw', 0x21010135))
MANUAL_PERIOD = 0.04
ACTION_FIELDS = ('name', 'speed', 'duration', 'timeout', 'preparation_timeout')
AXES: 'Tuple[Tuple[VelocityAxis, int], ...]' = (('vx', 0x0140), ('vy', 0x0145), ('yaw', 0x0141))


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
        self._stop_reason_code: 'Optional[str]' = None
        self._drive = Drive(context, clock, self._actions, tuple(
            _command(code) for code in (MOVE, LOW_GAIT, AUTONOMOUS)), self.zero_packets())
        # Manual mode clears voice mode before we select autonomous velocity.
        self._posture = PostureTransition(
            context, clock, _command(STATIONARY), _command(POSTURE_TOGGLE),
            tuple(_command(code) for code in (MOVE, LOW_GAIT, MANUAL, AUTONOMOUS)))
        self._autonomous_action: 'Optional[DogAutonomousStatus]' = None
        self._autonomous_guard = None
        self._autonomous_previous_phase = 'disarmed'

    @property
    def phase(self):
        return self._phase

    @property
    def driving(self):
        return self._drive.input_deadline is not None

    @property
    def manual_output(self):
        return self._drive.manual

    @property
    def posture_target(self):
        return self._posture.target

    def posture_write_authorized(self, now):
        return self._posture.deadline is not None and now < self._posture.deadline

    def deadlines(self):
        drive_deadline = self._drive.prepare_deadline or self._actions.duration_deadline
        return drive_deadline, self._actions.timeout_deadline, self._drive.input_deadline

    def lookup(self, action_id):
        return self._actions.lookup(action_id)

    def prune(self):
        self._actions.prune()

    def invalidate_continuation(self):
        self._actions.invalidate_continuation()

    def stop(self, reason, action_phase, reason_code=None):
        if reason_code is None and action_phase == 'cancelled':
            reason_code = 'control_unavailable' if reason == 'expired' else 'cancelled'
        # Velocity has no action ID. Preserve the cause through cleanup.
        if self.driving or self._drive.ending:
            self._stop_reason_code = reason_code
        self._actions.stop(action_phase, reason, reason_code)
        self._crawl.stop(action_phase, reason, reason_code)
        self._posture.stop(action_phase, reason, reason_code)
        if self._autonomous_running():
            self._autonomous_action.update(phase=action_phase, reason=reason)
            if reason_code is not None:
                self._autonomous_action['reason_code'] = reason_code
        self._drive.clear()

    def stop_started(self, stopping, error):
        self._phase = 'stopping' if stopping else ('error' if error else 'disarmed')

    def stop_finished(self, error):
        self._phase = 'error' if error else 'disarmed'

    def feedback(self) -> 'DogFeedback':
        return self._feedback_locked()

    def status(self, feedback: 'DogFeedback', error: 'Optional[str]',
               stop_revision: 'Optional[str]', actions_allowed: bool, motion_allowed: bool) -> 'DogStatus':
        return {
            'phase': self._phase,
            'velocity': dict(self._drive.velocity),
            'limits': dict(LIMITS),
            'capabilities': action_capabilities(),
            'raw_velocity_ready': self._drive.ready(self._phase, feedback),
            'relaxed_velocity_ready': self._drive.ready(self._phase, feedback, strict=False),
            'error': error,
            'stop_verified': False,
            'stop_revision': stop_revision,
            'stop_reason_code': self._stop_reason_code,
            'feedback': feedback,
            'action': self._actions.status(),
            'sequence': self._actions.sequence_status(),
            'posture_action': (cast('DogPostureStatus', dict(self._posture.action))
                               if self._posture.action else None),
            'autonomous_action': (cast('DogAutonomousStatus', dict(self._autonomous_action))
                                  if self._autonomous_action else None),
            'crawl_action': (cast('DogCrawlStatus', dict(self._crawl.action))
                             if self._crawl.action else None),
            'crawl_supported': True,
            'actions_enabled': (actions_allowed and self._phase in ('disarmed', 'ready') and feedback['standing']),
            'motion_enabled': motion_allowed,
        }

    def request(self, action, body):
        if not self._context.dog_enabled:
            raise self._context.error_type('locked', 'Dog output is disabled')
        body = dict(body)
        strict = body.pop('strict', True)
        if type(strict) is not bool:
            raise self._context.error_type('invalid_request', 'strict must be a boolean')
        if action in POSTURE_ROUTES:
            self._phase = self._posture.request(action, body, strict, self._phase, self._drive.manual)
            self._actions.invalidate_continuation()
            self._context.schedule(self._clock())
        elif action == 'dog/set-autonomous':
            self._request_mode(body, strict)
        elif action == 'dog/toggle-crawl':
            self._crawl.request(body, self._phase, self._feedback_locked(), strict)
            self._actions.invalidate_continuation()
            self._phase = 'preparing'
            self._context.schedule(self._clock())
        elif action == 'dog/action':
            self._request_action(body, strict)
        elif action == 'dog/action/sequence':
            self._request_sequence(body, strict)
        elif action in ('dog/prepare-drive', 'dog/velocity', 'dog/end-drive'):
            self._phase = self._drive.request(action, body, self._phase, strict)
        else:
            raise ValueError('Unknown dog request')
        self._stop_reason_code = None

    def _request_mode(self, body, strict):
        self._context.fields(body, ('lease', 'seq', 'enabled'), ('lease', 'seq', 'enabled'))
        sequence = self._context.motion(body)
        if type(body['enabled']) is not bool:
            raise self._context.error_type('invalid_request', 'enabled must be a boolean')
        if (self._phase not in ('disarmed', 'ready') or self._context.stop_remaining
                or self._actions.running or self._posture.running):
            raise self._context.error_type('conflict', 'Autonomous mode requires idle control')
        feedback = self._feedback_locked()
        source = checked_posture(self._context, feedback, allow_missing=not strict)
        self._context.accept(sequence, invalidate=True)
        self._actions.invalidate_continuation()
        self._autonomous_action = dict(id=secrets.token_urlsafe(12), enabled=body['enabled'],
                                       phase='running', reason=None)
        self._autonomous_guard = ModeGuard(source, strict)
        self._autonomous_previous_phase = self._phase
        self._phase = 'preparing'
        self._context.schedule(self._clock())

    def _action_parameters(self, item):
        try:
            spec = dog_action_spec(item['name'])
        except ValueError as error:
            raise self._context.error_type('invalid_request', str(error)) from None
        speed = self._context.number(item, 'speed', 0, spec.max_speed) if 'speed' in item else spec.default_speed
        duration = self._context.number(item, 'duration', 0, MAX_ACTION_DURATION)
        if duration == 0:
            raise self._context.error_type('invalid_request', 'duration must be positive')
        action = dict(name=item['name'], speed=speed, duration=duration)
        for field in ('timeout', 'preparation_timeout'):
            limit = self._context.number(item, field, 0, float('inf')) if field in item else 30.0
            if limit == 0:
                raise self._context.error_type('invalid_request', '{} must be positive'.format(field))
            action[field] = limit
        return action

    def _request_action(self, body, strict):
        self._context.fields(body, ('lease', 'seq') + ACTION_FIELDS, ('lease', 'seq', 'name', 'duration'))
        sequence = self._context.motion(body)
        action = self._action_parameters(body)
        feedback = self._feedback_locked()
        require_standing(self._context, self._phase, feedback, strict)
        self._context.accept(sequence, invalidate=True)
        self._actions.start(action, strict)
        self._drive.activate(action, feedback, self._phase)
        self._phase = 'moving'
        self._context.schedule(self._clock())

    def _request_sequence(self, body, strict):
        self._context.fields(body, ('lease', 'seq', 'actions', 'continue_from'), ('lease', 'seq', 'actions'))
        sequence = self._context.motion(body)
        actions = body['actions']
        if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_SEQUENCE_ACTIONS:
            raise self._context.error_type('invalid_request', 'Dog sequence must contain 1 to {} actions'.format(MAX_SEQUENCE_ACTIONS))
        normalized = []
        for item in actions:
            self._context.fields(item, ACTION_FIELDS, ('name', 'duration'))
            normalized.append(self._action_parameters(item))
        self._context.expire()
        self._context.motion(body)
        now = self._clock()
        previous_id = body.get('continue_from')
        if previous_id is not None and (not isinstance(previous_id, str) or not previous_id):
            raise self._context.error_type('invalid_request', 'continue_from must identify the previous sequence')
        continuing = self._actions.can_continue(previous_id, self._context.lease, now)
        if previous_id is not None and not continuing:
            raise self._context.error_type('conflict', 'Dog sequence continuation expired or was superseded')
        feedback = self._feedback_locked()
        require_standing(self._context, self._phase, feedback, strict, continuing)
        self._context.accept(sequence, invalidate=True)
        self._actions.start_sequence(normalized, self._context.lease, strict)
        self._drive.activate(normalized[0], feedback, self._phase)
        self._phase = 'moving'
        self._context.schedule(self._clock())

    def expire(self, now):
        if self.driving or self._drive.ending or (self._phase == 'preparing' and self._drive.prepare_deadline):
            self._drive.expire(self._phase, now)
        elif self._actions.running:
            timeout_reason = self._actions.timeout_reason(now)
            feedback = self._feedback_locked()
            missing = feedback_missing(feedback)
            if missing and not self._actions.strict:
                self._actions.note_missing_feedback()
            if balance_lost(feedback):
                self._context.stop('Dog lost balance', 'fault', 'dog_unbalanced')
            elif (self._drive.prepare_deadline is not None and now >= self._drive.prepare_deadline
                    and self._drive.prepare_deadline < self._actions.timeout_deadline):
                self._context.stop('Dog speed preparation timed out', 'fault', 'preparation_timeout')
            elif timeout_reason:
                self._context.stop(timeout_reason, 'timed_out', timeout_reason)
            elif not feedback['motion_ready'] and (self._actions.strict or not missing):
                self._context.stop(feedback['reason'] or 'Dog state is unsuitable for motion', 'fault',
                                   'feedback_unavailable' if missing else 'incomplete_command')
            elif not missing and self._drive.prepare_deadline is None and feedback['gait_state'] != 0:
                self._context.stop('Dog gait changed during the action', 'fault', 'incomplete_command')
            elif self._actions.duration_deadline is not None and now >= self._actions.duration_deadline:
                if self._actions.finishing:
                    return
                next_action = self._actions.advance()
                if next_action is not None:
                    self._drive.activate(next_action, feedback, self._phase)
                else:
                    self._drive.velocity = dict(vx=0., vy=0., yaw=0.)
                self._context.bump_generation()
                self._context.schedule(now)
                self._context.wake()

    def _feedback_locked(self):
        return feedback_status(self._context.dog_state)

    def _autonomous_running(self):
        return self._autonomous_action is not None and self._autonomous_action['phase'] == 'running'

    def _autonomous_tick(self, generation):
        feedback = self._feedback_locked()
        if not self._autonomous_guard.accepts(feedback):
            self._context.stop('Dog posture changed before mode dispatch', 'fault',
                               'dog_unbalanced' if balance_lost(feedback) else 'command_construction_failed')
            return
        for packet in self.zero_packets():
            if not self._context.send(packet, generation):
                return
        enabled = self._autonomous_action['enabled']
        command = AUTONOMOUS if enabled else MANUAL
        guard = self._autonomous_guard if self._context.dog_state is not None else None
        if not self._context.send(_command(command), generation, posture=guard, mode=True):
            return
        self._drive.manual = not enabled
        self._phase = 'disarmed' if self._autonomous_guard.source == 'lying' else self._autonomous_previous_phase
        self._autonomous_action.update(phase='completed', reason=None)
        if self._autonomous_guard.missing:
            self._autonomous_action.update(reason='Mode sent without posture feedback',
                                           reason_code='feedback_unavailable')

    @staticmethod
    def zero_packets():
        return (tuple(_command(code) for _, code in MANUAL_AXES)
                + tuple(_velocity(code, 0.0) for _, code in AXES))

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
            if self._posture.running:
                for packet in self.zero_packets():
                    if not self._context.send(packet, generation):
                        return
                phase = self._posture.dispatch(generation)
                if phase is not None:
                    self._phase = phase
                    if phase == 'ready':
                        self._drive.clear()
                return
            if generation != self._context.generation:
                return
            manual = self._drive.manual
            if not self._drive.tick(generation):
                return
            if self._phase == 'preparing':
                self._phase = 'ready'
            values = dict(self._drive.velocity)
            finishing = self._actions.finishing or self._drive.ending
            first_output = self._actions.running and self._actions.duration_deadline is None
            start_at_zero = first_output and not any(values.values())
        # Clear unused axes before starting the next axis. Batch completion also
        # requires zero writes on both command families.
        if finishing:
            packets = [(packet, False) for packet in self.zero_packets()]
        elif manual:
            packets = [(_command(code, 0), False) for _, code in MANUAL_AXES]
        else:
            packets = [(_velocity(code, values[name]), values[name] != 0)
                       for name, code in sorted(AXES, key=lambda axis: values[axis[0]] != 0)]
        for packet, nonzero in packets:
            on_dispatch = self._actions.mark_started if first_output and nonzero else None
            if not self._context.send(packet, generation, on_dispatch=on_dispatch):
                return
        # A zero-speed interval starts only after all axes have been cleared.
        if not (start_at_zero or finishing):
            return
        with self._context.lock:
            if generation != self._context.generation:
                return
            self._context.expire()
            if generation != self._context.generation:
                return
            if start_at_zero:
                self._actions.mark_started()
            elif finishing:
                if self._actions.finishing:
                    self._actions.complete_zeroed()
                self._drive.ending = False
                self._phase = 'ready'


DOG_REQUESTS = frozenset(POSTURE_ROUTES) | frozenset((
    'dog/set-autonomous', 'dog/toggle-crawl', 'dog/action', 'dog/action/sequence',
    'dog/prepare-drive', 'dog/velocity', 'dog/end-drive',
))
