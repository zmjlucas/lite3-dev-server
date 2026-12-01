"""Bounded action parameters and progress, owned by the control writer's lock.

Native yaw sign follows DeepRoboticsLab/Lite3_ROS at e4ab5dc1c7f3ff46274162a1ef302253936578aa,
src/transfer/src/Jetson2Motion.cpp: CmdVelCallback negates ROS angular.z.
"""
from collections import OrderedDict
import math
import secrets


ACTION_AXES = {'forward': ('vx', 1), 'backward': ('vx', -1),
               'turn_left': ('yaw', -1), 'turn_right': ('yaw', 1)}
SPEED_LEVELS = {'low': 0.5, 'medium': 1.3, 'high': 2.5}
SPEED_GAITS = {'low': (0x21010300, 0), 'medium': (0x21010307, 4), 'high': (0x21010303, 5)}
MAX_DURATION = 10.0
MAX_SEQUENCE_ACTIONS = 128
MAX_TERMINAL_ACTIONS = 128
TERMINAL_RETENTION_SECONDS = 300.0


def action_capabilities(limits, level='low'):
    return {
        'actions': {
            name: dict(axis=axis, sign=sign, max_speed=SPEED_LEVELS[level] if axis == 'vx' else limits[axis],
                       speed_unit='m/s' if axis == 'vx' else 'rad/s')
            for name, (axis, sign) in ACTION_AXES.items()
        },
        'max_duration': MAX_DURATION,
        'max_sequence_actions': MAX_SEQUENCE_ACTIONS,
        'speed_levels': dict(SPEED_LEVELS),
    }


def action_velocity(name, speed, duration, limits, level='low'):
    if not isinstance(name, str) or name not in ACTION_AXES:
        raise ValueError('Unsupported dog action')
    axis, sign = ACTION_AXES[name]
    if axis == 'vx':
        if speed is not None:
            raise ValueError('Forward/backward use SetSpeed; numeric speed is not accepted')
        speed = SPEED_LEVELS[level]
    for field, value, maximum in (('speed', speed, SPEED_LEVELS[level] if axis == 'vx' else limits[axis]),
                                  ('duration', duration, MAX_DURATION)):
        if (isinstance(value, bool) or not isinstance(value, (float, int))
                or not 0 < value <= maximum or not math.isfinite(value)):
            raise ValueError('{} must be greater than zero and at most {}'.format(field, maximum))
    velocity = dict(vx=0.0, vy=0.0, yaw=0.0)
    velocity[axis] = sign * float(speed)
    return velocity


class DogActions:
    def __init__(self, clock):
        self._clock = clock
        self._current = None
        self._terminal = OrderedDict()
        self.deadline = None
        self._sequence = None
        self._sequence_index = -1

    @property
    def running(self):
        return self._current is not None and self._current['phase'] == 'running'

    def start(self, name, speed, duration, speed_level=None):
        self.prune()
        self._sequence = None
        self._sequence_index = -1
        self.deadline = None
        self._current = dict(id=secrets.token_urlsafe(12), name=name, speed=float(speed), speed_level=speed_level,
                             duration=float(duration), phase='running', reason=None)

    def start_sequence(self, actions):
        self.prune()
        records = [dict(id=secrets.token_urlsafe(12), name=action['name'],
                        speed=float(action['speed']), duration=float(action['duration']),
                        speed_level=action['speed_level'],
                        phase='queued', reason=None) for action in actions]
        self._sequence = dict(id=secrets.token_urlsafe(12), phase='running', actions=records, zeroed_at=None)
        self._sequence_index = 0
        self._current = records[0]
        self._current['phase'] = 'running'
        self.deadline = None

    @property
    def sequence_running(self):
        return self._sequence is not None and self._sequence['phase'] == 'running'

    @property
    def sequence_has_next(self):
        return self.sequence_running and self._sequence_index + 1 < len(self._sequence['actions'])

    def mark_sequence_zeroed(self, timestamp):
        if self._sequence is None or self._sequence['phase'] != 'completed':
            raise RuntimeError('Dog action sequence has not completed')
        self._sequence['zeroed_at'] = timestamp

    def advance_sequence(self):
        """Complete the active segment and activate its successor, if present."""
        if not self.sequence_running or not self.running:
            raise RuntimeError('No running dog action sequence')
        self.finish('completed', 'duration_elapsed')
        self._sequence_index += 1
        if self._sequence_index == len(self._sequence['actions']):
            self._sequence['phase'] = 'completed'
            return None
        self._current = self._sequence['actions'][self._sequence_index]
        self._current['phase'] = 'running'
        self.deadline = None
        return self._current

    def mark_started(self):
        if self.running and self.deadline is None:
            self.deadline = self._clock() + self._current['duration']

    def finish(self, phase, reason):
        if self.running:
            self._current.update(phase=phase, reason=reason)
            self.deadline = None
            self._terminal[self._current['id']] = (self._clock(), self.status())
            if self.sequence_running and phase != 'completed':
                self._sequence['phase'] = phase
        self.prune()

    def sequence_status(self):
        if self._sequence is None:
            return None
        actions = []
        for item in self._sequence['actions']:
            if item is self._current:
                actions.append(self.status())
            else:
                actions.append(dict(item, remaining_s=item['duration'] if item['phase'] == 'queued' else 0.0))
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
        if self._current is None:
            return None
        result = dict(self._current)
        result['remaining_s'] = (self._current['duration'] if self.deadline is None
                                 else max(0.0, self.deadline - self._clock())) if self.running else 0.0
        return result


def feedback_status(simulate, phase, provider, posture='lying', sample_monotonic=None, gait=0):
    if not simulate and provider is not None:
        return provider.snapshot()
    ready = simulate and posture == 'standing'
    return dict(observed=False, simulated=simulate, fresh=simulate,
                age_s=0.0 if simulate else None,
                basic_state=(6 if ready else 1 if posture == 'lying' else 5) if simulate else None,
                gait_state=gait if simulate else None,
                motion_state=(1 if phase == 'moving' else 0) if simulate else None,
                standing=ready and phase != 'moving', motion_ready=ready,
                posture=(posture if phase != 'moving' else 'unknown') if simulate else 'unknown',
                sample_monotonic=sample_monotonic if simulate else None,
                reason=(None if ready else 'Explicit dog preparation is required') if simulate
                else 'Dog state feedback is unavailable')
