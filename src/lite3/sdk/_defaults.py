"""Process-wide defaults for SDK arm requests."""
from .angles import Angle, Deg, _degrees


_default_tolerance: Angle = Deg(5)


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
