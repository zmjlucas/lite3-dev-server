"""Explicit angular units for arm targets, speeds, and accelerations."""
from dataclasses import dataclass
import math
from typing import List, Optional, Sequence, Type, Union
import warnings

from ._logging import _color_diagnostic, _diagnostic_color_enabled


class _angleWarningText(str):
    def _lite3_diagnostic_color(self) -> bool:
        return _diagnostic_color_enabled()


def _install_warning_formatter() -> None:
    """Color our warnings while leaving warning filters and host hooks intact."""
    original = warnings.formatwarning
    if getattr(original, '_lite3_angle_formatter', False):
        return
    if original is not getattr(warnings, '_formatwarning_orig', original):
        return

    def formatwarning(message: Union[Warning, str], category: Type[Warning], filename: str, lineno: int,
                      line: Optional[str] = None) -> str:
        rendered = original(message, category, filename, lineno, line)
        arguments = message.args if isinstance(message, Warning) else ()
        text = arguments[0] if arguments else None
        color_enabled = getattr(text, '_lite3_diagnostic_color', None)
        if (callable(color_enabled) and
                warnings.showwarning is getattr(warnings, '_showwarning_orig', None) and
                color_enabled()):
            return _color_diagnostic(rendered)
        return rendered

    setattr(formatwarning, '_lite3_angle_formatter', True)
    warnings.formatwarning = formatwarning


_install_warning_formatter()


def _check_value(value: float, unit: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError('{} value must be a finite number'.format(unit))
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError('{} value must be a finite number'.format(unit))
    suspicious = abs(value) < math.pi / 4 if unit == 'deg' else abs(value) > 4 * math.pi
    if suspicious:
        other_unit = 'rad' if unit == 'deg' else 'deg'
        other_name = 'radians' if unit == 'deg' else 'degrees'
        message = _angleWarningText(
            '{}({}) has a suspicious magnitude.\n\n'
            'Possible Solution: check the angle unit; use {}(...) if the value is in {}.'
            .format(unit, value, other_unit, other_name))
        warnings.warn(message,
                      UserWarning, stacklevel=4)


@dataclass(frozen=True)
class deg:
    """Degrees, degrees per second, or degrees per second squared."""

    value: float

    def __post_init__(self) -> None:
        _check_value(self.value, 'deg')


@dataclass(frozen=True)
class rad:
    """Radians, radians per second, or radians per second squared."""

    value: float

    def __post_init__(self) -> None:
        _check_value(self.value, 'rad')


angle = Union[deg, rad]


def _degrees(values: Sequence[angle]) -> List[float]:
    """Validate one action's angular values and return protocol degrees."""
    unit = None
    result = []
    for value in values:
        if type(value) not in (deg, rad):
            raise TypeError('Arm angular values must be wrapped in deg(...) or rad(...)')
        if unit is not None and type(value) is not unit:
            raise ValueError('All angular values in one arm action must use the same unit')
        unit = type(value)
        converted = float(value.value) if isinstance(value, deg) else math.degrees(value.value)
        if not math.isfinite(converted):
            raise ValueError('Arm angular value is outside the finite degree range')
        result.append(converted)
    return result
