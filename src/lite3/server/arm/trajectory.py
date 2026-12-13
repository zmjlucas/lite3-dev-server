"""Build smooth R5 trajectories from measured joint positions."""
import math
import sys

from lite3.server.arm.operations import _number


JOINTS = frozenset('bsewh')
MAX_PLANNED_SPEED_DEG_S = 359.0
PEAK_PROFILE_SPEED = 1.875
PEAK_PROFILE_ACCELERATION = 10.0 / math.sqrt(3.0)
MAX_FLOAT_LOG = math.log(sys.float_info.max)


def _largest_distance_log(start, goal):
    """Return the logarithm of the largest distance, including overflow-sized differences."""
    distances = []
    for joint in JOINTS:
        difference = abs(goal[joint] - start[joint])
        if difference == 0:
            continue
        if math.isfinite(difference):
            distances.append(math.log(difference))
        else:
            larger, smaller = sorted((abs(start[joint]), abs(goal[joint])), reverse=True)
            distances.append(math.log(larger) + math.log1p(smaller / larger))
    return max(distances) if distances else None


def _finite_exp(value, name):
    if value > MAX_FLOAT_LOG:
        raise ValueError('{} cannot be represented'.format(name))
    try:
        return _number(math.exp(value), name)
    except OverflowError:
        raise ValueError('{} cannot be represented'.format(name)) from None


def _motion_profile(start, goal, duration, speed, acceleration):
    distance_log = _largest_distance_log(start, goal)
    if distance_log is None:
        return duration, speed if speed is not None else 1.0
    acceleration_duration = _finite_exp(
        (math.log(PEAK_PROFILE_ACCELERATION) + distance_log - math.log(acceleration)) / 2.0,
        'planned duration')
    duration = max(duration, acceleration_duration)
    planning_speed = speed if speed is not None else MAX_PLANNED_SPEED_DEG_S
    speed_duration = _finite_exp(
        math.log(PEAK_PROFILE_SPEED) + distance_log - math.log(planning_speed), 'planned duration')
    duration = max(duration, speed_duration)
    if speed is None:
        speed = min(MAX_PLANNED_SPEED_DEG_S, _finite_exp(
            math.log(PEAK_PROFILE_SPEED) + distance_log - math.log(duration), 'speed'))
        if speed == 0:
            speed = 1.0
    return duration, speed


def _smooth_fraction(fraction):
    # The quintic has zero velocity and acceleration at both endpoints.
    if fraction > 0.5:
        return 1.0 - _smooth_fraction(1.0 - fraction)
    return fraction ** 3 * (10.0 + fraction * (-15.0 + 6.0 * fraction))


def _interpolate(start, goal, fraction):
    if start == goal:
        return start
    value = _number((1.0 - fraction) * start + fraction * goal, 'target')
    return min(max(start, goal), max(min(start, goal), value))
