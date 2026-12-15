"""Process-wide defaults for SDK completion checks and arm requests."""
import math

from .angles import Angle, Deg, _degrees


_default_tolerance: Angle = Deg(5)
_default_completion_frequency = 20.0
_default_strict = True


def get_default_strict() -> bool:
    """Return the process-wide verification mode for new executions."""
    return _default_strict


def set_default_strict(strict: bool) -> None:
    """Set verification for subsequent managed executions and direct requests.

    The default is True. In strict mode a managed client raises VerificationError
    for a failed required check after delivery. It raises ExecutionError if it
    cannot complete the command. Both exceptions carry the result.

    With False the client logs a failed check and can continue after delivery.
    Missing inputs, loss of control, and confirmed loss of balance during dog
    movement still stop the execution. A cleanup failure raises CleanupError
    in either mode. A change applies to the whole Python process.
    """
    if type(strict) is not bool:
        raise TypeError('strict must be a boolean')
    global _default_strict
    _default_strict = strict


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
