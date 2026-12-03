"""Range metadata for R5 command angles and angular speeds, in degrees."""
from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class ValueRange:
    """Inclusive bounds in degrees, or degrees per second for speeds."""

    lo: float
    hi: float


BASE_RANGE = ValueRange(-180.0, 180.0)
JOINT_RANGE = ValueRange(-90.0, 90.0)
HAND_RANGE = ValueRange(-45.0, 45.0)
SPEED_RANGE = ValueRange(0.0, 360.0)

JOINT_RANGES: Dict[str, ValueRange] = {
    'b': BASE_RANGE, 's': JOINT_RANGE, 'e': JOINT_RANGE, 'w': JOINT_RANGE, 'h': HAND_RANGE,
}


def check_range(value: float, bounds: ValueRange, name: str) -> None:
    if not bounds.lo <= value <= bounds.hi:
        raise ValueError('{} must be between {} and {}'.format(name, bounds.lo, bounds.hi))
