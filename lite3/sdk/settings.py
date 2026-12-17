"""Session settings and prerequisites for each reviewed command."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import math
from typing import Any, Dict, Iterator, Optional, Tuple

from . import _defaults
from .angles import Angle, Deg, _degrees

JOINTS = ('base', 'shoulder', 'elbow', 'wrist', 'hand')


@dataclass(frozen=True)
class ExecutionSettings:
    strict: bool = True
    tolerance: Angle = Deg(5)
    completion_frequency: float = 20.
    constraints: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if type(self.strict) is not bool or _degrees([self.tolerance])[0] < 0:
            raise ValueError('Expected a boolean strict mode and a nonnegative tolerance')
        hz = self.completion_frequency
        if type(hz) not in (int, float) or not math.isfinite(hz) or hz <= 0:
            raise ValueError('Expected a positive completion frequency')

    @contextmanager
    def scope(self) -> Iterator[None]:
        strict = _defaults._default_strict.set(self.strict)
        frequency = _defaults._default_completion_frequency.set(self.completion_frequency)
        tolerance = _defaults._default_tolerance.set(self.tolerance)
        try:
            yield
        finally:
            _defaults._default_tolerance.reset(tolerance)
            _defaults._default_completion_frequency.reset(frequency)
            _defaults._default_strict.reset(strict)


@dataclass(frozen=True)
class Readiness:
    ok: bool
    reason: Optional[str] = None
    measured: Any = None
    required: Any = None

    def require(self) -> None:
        if not self.ok:
            raise ValueError('{} (observed {}, required {})'.format(self.reason, self.measured, self.required))


def requirements(*sources: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for source in sources:
        for key, value in source.items():
            if key in ('max_speed', 'max_duration', 'tolerance_deg'):
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError('Invalid limit for ' + key)
                result[key] = min(result.get(key, value), value)
            elif key in ('stand_up', 'lie_down'):
                if not isinstance(value, dict):
                    raise ValueError('Expected a joint map for ' + key)
                target = result.setdefault(key, {})
                for joint, angle in value.items():
                    if joint not in JOINTS or type(angle) not in (int, float) or not math.isfinite(angle):
                        raise ValueError('Invalid joint prerequisite')
                    if joint in target and target[joint] != angle:
                        raise ValueError('Conflicting requirements for ' + joint)
                    target[joint] = angle
            elif key == 'cameras':
                if not isinstance(value, list) or any(k not in ('wide_angle', 'arm', 'depth') for k in value):
                    raise ValueError('Invalid required camera')
                result[key] = sorted(set(result.get(key, [])) | set(value))
            elif key == 'fresh_arm' and type(value) is bool:
                result[key] = value or result.get(key, False)
            else:
                raise ValueError('Unknown or invalid requirement: ' + key)
    return result


def readiness(engine: Any, name: str, args: Dict[str, Any], settings: ExecutionSettings) -> Readiness:
    limits = settings.constraints
    if name == 'dog.velocity' and 'max_duration' in limits:
        # Each refresh extends the input deadline. A short TTL cannot limit the whole movement.
        return Readiness(False, 'Use a timed movement when the profile limits duration',
                         'held input', 'at most {} s'.format(limits['max_duration']))
    for key in ('speed', 'duration'):
        value = args.get(key)
        if name == 'dog.velocity' and key == 'speed':
            value = max(abs(args[axis]) for axis in ('vx', 'vy', 'yaw'))
        if name.startswith('dog.') and value is not None and value > limits.get('max_' + key, math.inf):
            return Readiness(False, 'Exceeded ' + key, value, limits['max_' + key])
    positions = limits.get(name.split('.')[-1], {}) if name in ('dog.stand_up', 'dog.lie_down') else {}
    if positions or limits.get('fresh_arm'):
        feedback = engine._observe_sync(engine._observer.status)['arm'].get('cached_feedback')
        if not feedback or not feedback['fresh']:
            return Readiness(False, 'Arm feedback is missing or stale', None, 'fresh')
        tolerance = limits.get('tolerance_deg', _degrees([settings.tolerance])[0])
        for joint, target in positions.items():
            measured = feedback['position_deg'][joint[0]]
            if abs(measured - target) > tolerance:
                return Readiness(False, joint + ' outside tolerance', measured, target)
    for kind in limits.get('cameras', []):
        try:
            frame = engine.get_camera_frame(kind, timeout=.5)
        except Exception as error:
            return Readiness(False, 'Camera unavailable', str(error), kind)
        if frame.age_s >= frame.max_age_s:
            return Readiness(False, 'Stale ' + kind, frame.age_s, frame.max_age_s)
    return Readiness(True)
