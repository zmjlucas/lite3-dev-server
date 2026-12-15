"""Range metadata for SDK command values."""
from dataclasses import dataclass
from typing import Dict

from lite3.protocol.dog import SPEED_UNITS, VELOCITY_LIMITS, VelocityAxis


@dataclass(frozen=True)
class ValueRange:
    """Range bounds in the units of the annotated parameter."""

    lo: float
    hi: float
    lo_inclusive: bool = True
    hi_inclusive: bool = True

    def contains(self, value: float) -> bool:
        return ((value > self.lo or (self.lo_inclusive and value == self.lo)) and
                (value < self.hi or (self.hi_inclusive and value == self.hi)))

    def __str__(self) -> str:
        return '{}{}, {}{}'.format('[' if self.lo_inclusive else '(', self.lo, self.hi,
                                   ']' if self.hi_inclusive else ')')


BASE_RANGE = ValueRange(-180.0, 180.0)
JOINT_RANGE = ValueRange(-90.0, 90.0)
HAND_RANGE = ValueRange(-45.0, 45.0)
SPEED_RANGE = ValueRange(0.0, 360.0, lo_inclusive=False, hi_inclusive=False)

DOG_SPEED_RANGES: Dict[VelocityAxis, ValueRange] = {
    axis: ValueRange(0.0, VELOCITY_LIMITS[axis]) for axis in SPEED_UNITS
}
DOG_SPEED_RANGE = ValueRange(0.0, max(bounds.hi for bounds in DOG_SPEED_RANGES.values()))
VELOCITY_RANGES: Dict[VelocityAxis, ValueRange] = {
    axis: ValueRange(-bounds.hi, bounds.hi) for axis, bounds in DOG_SPEED_RANGES.items()
}

JOINT_RANGES: Dict[str, ValueRange] = {
    'b': BASE_RANGE, 's': JOINT_RANGE, 'e': JOINT_RANGE, 'w': JOINT_RANGE, 'h': HAND_RANGE,
}


def check_range(value: float, bounds: ValueRange, name: str) -> None:
    if not bounds.contains(value):
        units = 'degrees per second' if name == 'speed' else 'degrees'
        raise ValueError('{} must be in range {} {}'.format(name, bounds, units))
