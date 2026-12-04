"""Range metadata for R5 command angles and angular speeds, in degrees."""
from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class ValueRange:
    """Bounds in degrees, or degrees per second for speeds."""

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

JOINT_RANGES: Dict[str, ValueRange] = {
    'b': BASE_RANGE, 's': JOINT_RANGE, 'e': JOINT_RANGE, 'w': JOINT_RANGE, 'h': HAND_RANGE,
}


def check_range(value: float, bounds: ValueRange, name: str) -> None:
    if not bounds.contains(value):
        units = 'degrees per second' if name == 'speed' else 'degrees'
        raise ValueError('{} must be in range {} {}'.format(name, bounds, units))
