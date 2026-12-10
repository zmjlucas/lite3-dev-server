"""Process-wide defaults for SDK completion checks and arm requests."""
import math

from .angles import Angle, Deg, _degrees


_default_tolerance: Angle = Deg(5)
_default_completion_frequency = 20.0


def get_default_completion_frequency() -> float:
    """Return the default completion-check frequency in hertz."""
    return _default_completion_frequency


def set_default_completion_frequency(hz: float) -> None:
    """Set the frequency for subsequent SDK executions and direct requests."""
    valid = isinstance(hz, (int, float)) and not isinstance(hz, bool)
    try:
        valid = valid and math.isfinite(hz)
    except OverflowError:
        valid = False
    if not valid or hz <= 0:
        raise ValueError('completion frequency must be a finite positive number')
    global _default_completion_frequency
    _default_completion_frequency = float(hz)


def get_default_tolerance() -> Angle:
    """Return the current SDK arm tolerance, initially ``Deg(5)``."""
    return _default_tolerance


def set_default_tolerance(tolerance: Angle) -> None:
    """Set the arm tolerance for subsequent SDK calls and new action objects.

    Use a finite, nonnegative ``Deg`` or ``Rad`` value. This setting applies
    to the current Python process, including sync and async clients.
    Existing action objects retain their tolerance. An explicit
    ``tolerance=`` argument takes precedence over this default.
    """
    degrees = _degrees([tolerance])[0]
    if degrees < 0:
        raise ValueError('tolerance must be nonnegative')
    global _default_tolerance
    _default_tolerance = tolerance
