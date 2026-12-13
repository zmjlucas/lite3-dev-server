"""Bounded action parameters and progress, owned by the control writer's lock.

Native yaw sign follows DeepRoboticsLab/Lite3_ROS at e4ab5dc1c7f3ff46274162a1ef302253936578aa,
src/transfer/src/Jetson2Motion.cpp: CmdVelCallback negates ROS angular.z.
"""
from collections import OrderedDict
import math
import secrets

ACTION_AXES = {'forward': ('vx', 1), 'backward': ('vx', -1),
               'turn_left': ('yaw', -1), 'turn_right': ('yaw', 1)}
MAX_DURATION = 10.0
MAX_SEQUENCE_ACTIONS = 128
MAX_TERMINAL_ACTIONS = 128
TERMINAL_RETENTION_SECONDS = 300.0
CONTINUATION_WINDOW = 2.0


def action_capabilities(limits):
    return {
        'actions': {
            name: dict(axis=axis, sign=sign, max_speed=limits[axis],
                       speed_unit='m/s' if axis == 'vx' else 'rad/s')
            for name, (axis, sign) in ACTION_AXES.items()
        },
        'max_duration': MAX_DURATION,
        'max_sequence_actions': MAX_SEQUENCE_ACTIONS,
    }


def action_velocity(name, speed, duration, limits):
    if not isinstance(name, str) or name not in ACTION_AXES:
        raise ValueError('Unsupported dog action')
    axis, sign = ACTION_AXES[name]
    for field, value, maximum in (('speed', speed, limits[axis]),
                                  ('duration', duration, MAX_DURATION)):
        if (isinstance(value, bool) or not isinstance(value, (float, int))
                or not 0 <= value <= maximum or (field == 'duration' and value == 0)
                or not math.isfinite(value)):
            raise ValueError('{} is outside the permitted range up to {}'.format(field, maximum))
    velocity = dict(vx=0.0, vy=0.0, yaw=0.0)
    velocity[axis] = sign * float(speed)
    return velocity


class DogActions:
    def __init__(self, clock):
        self._clock = clock
        self._current = None
        self.strict = True
        self._terminal = OrderedDict()
        self.duration_deadline = None
        self._sequence = None
        self._sequence_index = -1
        self._sequence_owner = None
        self.timeout_deadline = None
        self.sequence_finishing = False

    @property
    def running(self):
        return self._current is not None and self._current['phase'] == 'running'

    def _activate(self, action):
        self._current = action
        action['phase'] = 'running'
        self.duration_deadline = None
        self.timeout_deadline = self._clock() + action['preparation_timeout']

    def start(self, action, strict):
        self.prune()
        self.strict = strict
        self._sequence = None
        self._sequence_index = -1
        self._sequence_owner = None
        self.sequence_finishing = False
        self._activate(dict(action, id=secrets.token_urlsafe(12), reason=None))

    def start_sequence(self, actions, owner, strict):
        self.prune()
        self.strict = strict
        records = [dict(action, id=secrets.token_urlsafe(12), phase='queued', reason=None)
                   for action in actions]
        self._sequence = dict(id=secrets.token_urlsafe(12), phase='running', actions=records, zeroed_at=None)
        self._sequence_index = 0
        self._sequence_owner = owner
        self.sequence_finishing = False
        self._activate(records[0])

    @property
    def sequence_running(self):
        return self._sequence is not None and self._sequence['phase'] == 'running'

    def invalidate_continuation(self):
        self._sequence_owner = None

    def can_continue(self, sequence_id, owner, now):
        previous = self._sequence
        return bool(sequence_id is not None and self._sequence_owner == owner
                    and previous is not None and previous['id'] == sequence_id
                    and previous['phase'] == 'completed' and previous['zeroed_at'] is not None
                    and 0 <= now - previous['zeroed_at'] <= CONTINUATION_WINDOW)

    def advance_sequence(self):
        """Advance a segment or wait for the final zero writes."""
        if not self.sequence_running or not self.running:
            raise RuntimeError('No running dog action sequence')
        if self._sequence_index + 1 == len(self._sequence['actions']):
            self.sequence_finishing = True
            return None
        self.finish('completed', 'duration_elapsed')
        self._sequence_index += 1
        self._activate(self._sequence['actions'][self._sequence_index])
        return self._current

    def complete_sequence_zeroed(self):
        """Record completion after every final zero packet was written."""
        if not self.sequence_running or not self.running or not self.sequence_finishing:
            raise RuntimeError('Dog action sequence is not awaiting zero writes')
        self.finish('completed', 'duration_elapsed')
        self._sequence_index += 1
        self._sequence['phase'] = 'completed'
        self._sequence['zeroed_at'] = self._clock()
        self.sequence_finishing = False

    def mark_started(self):
        if self.running and self.duration_deadline is None:
            now = self._clock()
            self.duration_deadline = now + self._current['duration']
            self.timeout_deadline = now + self._current['timeout']

    def timeout_reason(self, now):
        if self.timeout_deadline is None or now < self.timeout_deadline:
            return None
        if self.duration_deadline is None:
            return 'preparation_timeout'
        if self.timeout_deadline < self.duration_deadline:
            return 'action_timeout'
        return None

    def note_missing_feedback(self):
        self._current['reason_code'] = 'feedback_unavailable'

    def finish(self, phase, reason, reason_code=None):
        if self.running:
            if reason_code is not None:
                self._current['reason_code'] = reason_code
            elif phase == 'completed' and self._current.get('reason_code') == 'feedback_unavailable':
                reason = 'Duration elapsed with missing dog feedback'
            self._current.update(phase=phase, reason=reason)
            self.duration_deadline = None
            self.timeout_deadline = None
            self._terminal[self._current['id']] = (self._clock(), self.status())
            if self.sequence_running and phase != 'completed':
                self._sequence['phase'] = phase
        self.prune()

    def stop(self, phase, reason, reason_code):
        self.finish(phase, reason, reason_code)
        self.invalidate_continuation()
        self.sequence_finishing = False

    def sequence_status(self):
        if self._sequence is None:
            return None
        actions = [self._action_status(item) for item in self._sequence['actions']]
        return dict(id=self._sequence['id'], phase=self._sequence['phase'], actions=actions,
                    zeroed_at=self._sequence['zeroed_at'])

    def prune(self):
        now = self._clock()
        while self._terminal:
            finished_at, _ = next(iter(self._terminal.values()))
            if (len(self._terminal) <= MAX_TERMINAL_ACTIONS
                    and now - finished_at < TERMINAL_RETENTION_SECONDS):
                break
            self._terminal.popitem(last=False)

    def lookup(self, action_id):
        """Return a copy without advancing motion or extending retention."""
        self.prune()
        if self.running and self._current['id'] == action_id:
            return self.status()
        return dict(self._terminal[action_id][1])

    def status(self):
        return self._action_status(self._current) if self._current else None

    def _action_status(self, action):
        result = {key: action[key] for key in ('id', 'name', 'speed', 'duration', 'phase', 'reason')}
        if 'reason_code' in action:
            result['reason_code'] = action['reason_code']
        if action['phase'] == 'running' and self.duration_deadline is not None:
            result['remaining_s'] = max(0.0, self.duration_deadline - self._clock())
        elif action['phase'] in ('running', 'queued'):
            result['remaining_s'] = action['duration']
        else:
            result['remaining_s'] = 0.0
        return result


def feedback_status(provider):
    if provider is not None:
        return provider.snapshot()
    return dict(observed=False, simulated=False, fresh=False, age_s=None,
                basic_state=None, gait_state=None, motion_state=None,
                standing=False, motion_ready=False, posture='unknown',
                sample_monotonic=None, reason='Dog state feedback is unavailable')
