"""Velocity input and gait preparation for an already standing dog."""
from lite3.protocol.dog import DOG_ACTIONS, VELOCITY_LIMITS
from lite3.protocol.verification import balance_lost, feedback_missing
from lite3.server.dog.actions import feedback_status
from lite3.server.dog.posture import DRIVE_PREPARE_TIMEOUT


def require_standing(context, phase, feedback, strict, continuing=False):
    if balance_lost(feedback):
        raise context.error_type('dog_unbalanced', 'Dog lost balance')
    if phase not in ('disarmed', 'ready'):
        raise context.error_type('conflict', 'Wait for the current dog operation to finish')
    if feedback['standing'] or (continuing and feedback['motion_ready']):
        return
    if feedback_missing(feedback):
        if not strict and phase == 'ready':
            return
        raise context.error_type('feedback_unavailable', 'Fresh standing feedback is required')
    raise context.error_type('dog_not_standing', 'The dog must be standing. Request stand_up() first.')


class Drive:
    """Prepare at zero output. Only new input can extend the velocity deadline."""

    def __init__(self, context, clock, actions, commands, zeros):
        self.context = context
        self.clock = clock
        self.actions = actions
        self.commands = commands
        self.zeros = zeros
        self.clear()

    def clear(self):
        self.velocity = dict(vx=0., vy=0., yaw=0.)
        self.input_deadline = None
        self.ending = False
        self.strict = True
        self.manual = False
        self.prepare_deadline = None

    def ready(self, phase, feedback, strict=True):
        return (phase in ('ready', 'moving') and not self.manual and not self.ending
                and self.prepare_deadline is None and not self.actions.running
                and not balance_lost(feedback)
                and ((feedback['motion_ready'] and feedback['gait_state'] == 0)
                     or (not strict and feedback_missing(feedback))))

    def request(self, route, body, phase, strict):
        fields = ('lease', 'seq')
        if route == 'dog/velocity':
            fields += ('vx', 'vy', 'yaw', 'ttl')
        self.context.fields(body, fields, fields)
        sequence = self.context.motion(body)
        feedback = feedback_status(self.context.dog_state)
        if route == 'dog/end-drive':
            if self.input_deadline is None:
                raise self.context.error_type('conflict', 'No live velocity input is active')
            self.context.accept(sequence, invalidate=True)
            self.velocity = dict(vx=0., vy=0., yaw=0.)
            self.input_deadline = None
            self.ending = True
            self.context.schedule(self.clock())
            return 'moving'
        if route == 'dog/prepare-drive':
            require_standing(self.context, phase, feedback, strict=True)
            self.context.accept(sequence, invalidate=True)
            self.actions.invalidate_continuation()
            if self.ready(phase, feedback):
                return 'ready'
            self.prepare(dict(vx=0., vy=0., yaw=0.))
            return 'preparing'
        values = {name: self.context.number(body, name, -VELOCITY_LIMITS[name], VELOCITY_LIMITS[name])
                  for name in ('vx', 'vy', 'yaw')}
        ttl = self.context.number(body, 'ttl', 0.0, VELOCITY_LIMITS['ttl'])
        if ttl <= 0:
            raise self.context.error_type('invalid_request', 'ttl must be greater than zero')
        if balance_lost(feedback):
            raise self.context.error_type('dog_unbalanced', 'Dog lost balance')
        if feedback.get('posture') == 'lying':
            raise self.context.error_type('dog_not_standing', 'Request stand_up() before driving')
        if not self.ready(phase, feedback, strict):
            raise self.context.error_type('conflict', 'Prepare low-speed autonomous mode before raw velocity')
        self.context.accept(sequence, invalidate=True)
        self.actions.invalidate_continuation()
        self.velocity = values
        self.strict = strict
        self.input_deadline = self.clock() + ttl
        return 'moving'

    def expire(self, phase, now):
        feedback = feedback_status(self.context.dog_state)
        if balance_lost(feedback):
            self.context.stop('Dog lost balance', 'fault', 'dog_unbalanced')
        elif self.prepare_deadline is not None:
            if now >= self.prepare_deadline:
                self.context.stop('Dog speed preparation timed out', 'fault', 'preparation_timeout')
            elif not feedback['standing']:
                self.context.stop('Dog lost standing readiness', 'fault',
                                  'feedback_unavailable' if feedback_missing(feedback) else 'dog_not_standing')
        elif self.input_deadline is not None and now >= self.input_deadline:
            self.context.stop('expired')
        elif not self.ending and not self.ready(phase, feedback, self.strict):
            self.context.stop('Dog feedback no longer permits raw velocity', 'fault',
                              'feedback_unavailable' if feedback_missing(feedback) else 'incomplete_command')

    def activate(self, action, feedback, phase):
        """Keep the current gait across segments when the mode is ready."""
        missing = feedback_missing(feedback)
        if missing:
            self.actions.note_missing_feedback()
        velocity = DOG_ACTIONS[action['name']].velocity(action['speed'])
        if phase == 'disarmed' or self.manual or (not missing and feedback['gait_state'] != 0):
            self.prepare(velocity)
        else:
            self.velocity = velocity

    def prepare(self, velocity):
        self.clear()
        self._target = velocity
        self._stage = 0
        self._gait_sent_at = None
        self._next_at = self.clock()
        self.prepare_deadline = self._next_at + DRIVE_PREPARE_TIMEOUT
        self.context.schedule(self._next_at)

    def tick(self, generation):
        if self.prepare_deadline is None:
            return True
        for packet in self.zeros:
            if not self.context.send(packet, generation):
                return False
        if self.clock() < self._next_at:
            return False
        if self._stage < len(self.commands):
            if (not self.context.send(self.commands[self._stage], generation)
                    or generation != self.context.generation):
                return False
            if self._stage == 1:
                self._gait_sent_at = self.clock()
            self._stage += 1
            self._next_at = self.clock() + .2
            return False
        feedback = feedback_status(self.context.dog_state)
        if self.actions.running and not self.actions.strict and feedback_missing(feedback):
            self.actions.note_missing_feedback()
        elif (not feedback['standing'] or feedback['gait_state'] != 0
              or feedback.get('sample_monotonic') is None or self._gait_sent_at is None
              or feedback['sample_monotonic'] <= self._gait_sent_at):
            return False
        self.prepare_deadline = None
        self.velocity = self._target
        return True
