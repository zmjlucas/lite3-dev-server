"""Range metadata for R5 command angles and angular speeds, in degrees."""
from dataclasses import dataclass
import sys
from typing import Dict

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from .angles import Angle


@dataclass(frozen=True)
class ValueRange:
    """Inclusive bounds in degrees, or degrees per second for speeds."""

    lo: float
    hi: float


BASE_RANGE = ValueRange(-180.0, 180.0)
JOINT_RANGE = ValueRange(-90.0, 90.0)
HAND_RANGE = ValueRange(-45.0, 45.0)
SPEED_RANGE = ValueRange(0.0, 360.0)

BaseAngle = Annotated[Angle, BASE_RANGE]
JointAngle = Annotated[Angle, JOINT_RANGE]
HandAngle = Annotated[Angle, HAND_RANGE]
ArmSpeed = Annotated[Angle, SPEED_RANGE]
ArmSpeedDegrees = Annotated[float, SPEED_RANGE]

JOINT_RANGES: Dict[str, ValueRange] = {
    'b': BASE_RANGE, 's': JOINT_RANGE, 'e': JOINT_RANGE, 'w': JOINT_RANGE, 'h': HAND_RANGE,
}


def check_range(value: float, bounds: ValueRange, name: str) -> None:
    if not bounds.lo <= value <= bounds.hi:
        raise ValueError('{} must be between {} and {}'.format(name, bounds.lo, bounds.hi))
