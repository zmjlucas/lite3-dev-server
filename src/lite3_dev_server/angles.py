"""Explicit angular units for arm targets, speeds, and accelerations."""
from dataclasses import dataclass
import math
from typing import List, Sequence, Union
import warnings


def _check_value(value: float, unit: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError('{} value must be a finite number'.format(unit))
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError('{} value must be a finite number'.format(unit))
    suspicious = abs(value) < math.pi / 4 if unit == 'Deg' else abs(value) > 4 * math.pi
    if suspicious:
        warnings.warn('{}({}) has a suspicious magnitude; check the angle unit'.format(unit, value),
                      UserWarning, stacklevel=4)


@dataclass(frozen=True)
class Deg:
    """Degrees, degrees per second, or degrees per second squared."""

    value: float

    def __post_init__(self) -> None:
        _check_value(self.value, 'Deg')


@dataclass(frozen=True)
class Rad:
    """Radians, radians per second, or radians per second squared."""

    value: float

    def __post_init__(self) -> None:
        _check_value(self.value, 'Rad')


Angle = Union[Deg, Rad]


def _degrees(values: Sequence[Angle]) -> List[float]:
    """Validate one action's angular values and return protocol degrees."""
    unit = None
    result = []
    for value in values:
        if type(value) not in (Deg, Rad):
            raise TypeError('Arm angular values must be wrapped in Deg(...) or Rad(...)')
        if unit is not None and type(value) is not unit:
            raise ValueError('All angular values in one arm action must use the same unit')
        unit = type(value)
        converted = float(value.value) if isinstance(value, Deg) else math.degrees(value.value)
        if not math.isfinite(converted):
            raise ValueError('Arm angular value is outside the finite degree range')
        result.append(converted)
    return result
