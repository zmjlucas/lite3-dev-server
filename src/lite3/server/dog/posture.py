"""One-shot dog posture changes and preparation for autonomous movement."""
import secrets
from typing import TYPE_CHECKING

from lite3.protocol.verification import balance_lost, feedback_missing
from lite3.server.dog.actions import feedback_status
from lite3.server.dog.state import posture_source

if TYPE_CHECKING:
    from typing import Dict, Tuple
    from lite3.protocol.dog import DogPostureName

POSTURE_TIMEOUT = 10.0
DRIVE_PREPARE_TIMEOUT = 3.0
POSTURE_ROUTES: 'Dict[str, Tuple[DogPostureName, str, bool]]' = {
    'dog/stand': ('standUp', 'standing', False),
    'dog/stand-up': ('standUp', 'standing', False),
    'dog/stand-up-if-not': ('standUpIfNot', 'standing', True),
    'dog/lie-down': ('lieDown', 'lying', False),
    'dog/lie-down-if-not': ('lieDownIfNot', 'lying', True),
}


def checked_posture(context, feedback, destination=None, allow_missing=False):
    if balance_lost(feedback):
        raise context.error_type('dog_unbalanced', 'Dog lost balance')
    source = posture_source(feedback, destination)
    if source is not None or (allow_missing and feedback_missing(feedback)):
        return source
    raise context.error_type(
        'feedback_unavailable' if feedback_missing(feedback) else 'conflict',
        'Posture preflight rejected for {}: {} '
        '(basic_state={}, gait_state={}, motion_state={}, age_s={}, initialization={})'.format(
            destination or 'toggle', feedback.get('reason') or 'Fresh stationary posture feedback is required',
            feedback.get('basic_state'), feedback.get('gait_state'), feedback.get('motion_state'),
            feedback.get('age_s'), feedback.get('initialization', 'unknown')))


class PostureTransition:
    """Keep the direction guard and confirmation window with the accepted request."""

    def __init__(self, context, clock, stationary, toggle, drive_commands):
        self._context = context
        self._clock = clock
        self._stationary = stationary
        self._toggle = toggle
        self._drive_commands = drive_commands
        self.action = None
        self.target = None
        self.deadline = None

    @property
    def running(self):
        return self.action is not None and self.action['phase'] == 'running'

    def request(self, route, body, strict, phase, manual):
        allowed = ('lease', 'seq')
        if not strict and route == 'dog/stand-up-if-not':
            allowed += ('prepare_for_motion',)
        self._context.fields(body, allowed, ('lease', 'seq'))
        sequence = self._context.motion(body)
        prepare = body.get('prepare_for_motion', False)
        if type(prepare) is not bool:
            raise self._context.error_type('invalid_request', 'prepare_for_motion must be a boolean')
        name, destination, conditional = POSTURE_ROUTES[route]
        if self.running:
            raise self._context.error_type('conflict', 'A posture transition is in progress')
        feedback = feedback_status(self._context.dog_state)
        source = checked_posture(self._context, feedback, destination, allow_missing=prepare)
        if source == destination and not conditional:
            hint = 'stand_up_if_not' if destination == 'standing' else 'lie_down_if_not'
            managed = 'standUpIfNot' if destination == 'standing' else 'lieDownIfNot'
            label = 'standing' if destination == 'standing' else 'lying down'
            raise self._context.error_type(
                'conflict', "Dog is already {}. Call {}() or run DogPosture('{}').".format(label, hint, managed))
        if phase not in ('disarmed', 'ready') or self._context.stop_remaining:
            raise self._context.error_type('conflict', 'Stop current motion before changing posture')
        self._context.accept(sequence, invalidate=True)
        self.action = dict(id=secrets.token_urlsafe(12), name=name, phase='running', reason=None)
        self.target = destination
        self._source = source
        self._strict = strict
        self._prepare = prepare
        self._sent_at = None
        self._gait_sent_at = None
        self._confirmation_expired = False
        self._next_at = self._clock()
        self.deadline = self._next_at + POSTURE_TIMEOUT
        self._stage = 0 if source is not None and source != destination else 1
        if source == destination and (destination == 'lying' or
                                      (phase == 'ready' and feedback['standing']
                                       and feedback['gait_state'] == 0 and not manual)):
            self.action['phase'] = 'completed'
            return 'disarmed' if destination == 'lying' else 'ready'
        return 'preparing'

    def stop(self, phase, reason, reason_code):
        if self.running:
            self.action.update(phase=phase, reason=reason)
            if reason_code is not None:
                self.action['reason_code'] = reason_code

    def dispatch(self, generation):
        """Return a new control phase only after a terminal posture decision."""
        now = self._clock()
        feedback = feedback_status(self._context.dog_state)
        if balance_lost(feedback):
            self._context.stop('Dog lost balance', 'fault', 'dog_unbalanced')
            return
        missing = feedback_missing(feedback)
        if now >= self.deadline:
            if self._sent_at is None or self._confirmation_expired:
                self._context.stop('Posture transition timed out', 'fault', 'preparation_timeout')
                return
            if self._prepare and missing:
                # The toggle has already had its full confirmation window.
                # Allow time for the mode writes without another toggle.
                self._confirmation_expired = True
                self.deadline = now + DRIVE_PREPARE_TIMEOUT
            else:
                self.stop('commanded_unverified', 'Posture was not confirmed', 'feedback_unavailable')
                if self._strict:
                    self._context.stop('Posture transition timed out', 'fault', 'feedback_unavailable')
                    return
                return 'disarmed'
        if self._stage == 0:
            if not self._context.send(self._stationary, generation) or generation != self._context.generation:
                return
            feedback = feedback_status(self._context.dog_state)
            if self._prepare and feedback_missing(feedback):
                self._stage = 1
                return
            if posture_source(feedback, self.target) != self._source:
                self._context.stop('Dog posture changed before toggle dispatch', 'fault',
                                   'dog_unbalanced' if balance_lost(feedback) else 'command_construction_failed')
                return
            self._stage = 1
            if self._context.send(self._toggle, generation, posture=self._source):
                self._sent_at = self._clock()
            return
        unverified = self._prepare and missing and (self._sent_at is None or self._confirmation_expired)
        sample = feedback.get('sample_monotonic')
        if not unverified and (not feedback['fresh'] or feedback.get('posture') != self.target
                               or (self._sent_at is not None and (sample is None or sample <= self._sent_at))):
            return
        if self.target == 'lying':
            self.action['phase'] = 'completed'
            return 'disarmed'
        if now < self._next_at:
            return
        if self._stage <= len(self._drive_commands):
            if not self._context.send(self._drive_commands[self._stage - 1], generation):
                return
            if self._stage == 2:
                self._gait_sent_at = self._clock()
            self._stage += 1
            self._next_at = self._clock() + .2
            return
        if unverified:
            self.stop('commanded_unverified', 'Standing was not confirmed', 'feedback_unavailable')
        elif (not feedback['standing'] or feedback['gait_state'] != 0 or self._gait_sent_at is None
              or sample is None or sample <= self._gait_sent_at):
            return
        else:
            self.action['phase'] = 'completed'
        return 'ready'
